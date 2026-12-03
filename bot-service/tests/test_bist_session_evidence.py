import copy
from datetime import datetime, timedelta, timezone
import unittest

from test_bist_intraday_history import payload
from bist_reference import ISTANBUL
from bist_data_probe import summarize
from bist_session_evidence import audit_session_source, prepare_session_evidence
from bist_research_tracking import evaluate_research
from bist_tracking_fixtures import observation


def at(hour, minute=0, day=2, month=12):
    return datetime(2026, month, day, hour, minute, tzinfo=ISTANBUL)


def source(interval='1m', start=None, count=15):
    p = payload(); s = p['chart']['result'][0]
    duration = 1 if interval == '1m' else 15
    start = start or at(10)
    s['meta']['dataGranularity'] = interval
    s['timestamp'] = [int((start+timedelta(minutes=duration*i)).timestamp()) for i in range(count)]
    s['indicators']['quote'][0] = {'open':[100.]*count,'high':[101.]*count,
                                  'low':[99.]*count,'close':[100.]*count,'volume':[100.]*count}
    return p


WINDOW = dict(start=at(10),through=at(10,15),as_of=at(11),publication_delay=timedelta(minutes=15))


class SessionEvidenceTests(unittest.TestCase):
    def test_complete_interval_requires_separate_price_verification(self):
        p = source(); original = copy.deepcopy(p)
        ranges, report = audit_session_source(p,'THYAO','1m',**WINDOW)
        self.assertEqual(len(ranges),15)
        self.assertTrue(report['rangeCoverageComplete'])
        self.assertFalse(report['outcomeEvidenceReady'])
        with self.assertRaises(ValueError):prepare_session_evidence(p,'THYAO','1m',**WINDOW)
        evidence, report = prepare_session_evidence(p,'THYAO','1m',price_basis_verified=True,**WINDOW)
        result = evaluate_research(observation(at(10)),evidence,through=at(10,15),evaluated_at=at(11))
        self.assertEqual(result['phase'],'no_touch')
        self.assertFalse(result['performanceEligible'])
        self.assertFalse(report['productionReady'])
        self.assertEqual(p,original)

    def test_late_source_start_does_not_hide_requested_prefix(self):
        _, report = audit_session_source(source(start=at(10,5),count=10),'THYAO','1m',**WINDOW)
        self.assertEqual(report['gaps'],[{'from':at(10).astimezone(timezone.utc).isoformat(),
                                        'to':at(10,5).astimezone(timezone.utc).isoformat()}])

    def test_missing_middle_and_tail_are_both_reported(self):
        p = source();s=p['chart']['result'][0]
        for index in (-1,5):
            s['timestamp'].pop(index)
            for values in s['indicators']['quote'][0].values():values.pop(index)
        _, report = audit_session_source(p,'THYAO','1m',**WINDOW)
        self.assertEqual(len(report['gaps']),2)
        with self.assertRaises(ValueError):prepare_session_evidence(p,'THYAO','1m',price_basis_verified=True,**WINDOW)

    def test_zero_volume_placeholder_does_not_prove_no_trades(self):
        p = source();p['chart']['result'][0]['indicators']['quote'][0]['volume'][5]=0
        _, report = audit_session_source(p,'THYAO','1m',**WINDOW)
        self.assertEqual(len(report['excluded']['zero_volume_unverified']),1)
        self.assertFalse(report['rangeCoverageComplete'])

    def test_published_close_boundary_is_inclusive(self):
        p = source(count=1)
        args=WINDOW | {'through':at(10,1),'as_of':at(10,15)}
        ranges, report = audit_session_source(p,'THYAO','1m',**args)
        self.assertEqual(len(ranges),0)
        self.assertEqual(len(report['excluded']['unfinished']),1)
        ranges, _ = audit_session_source(p,'THYAO','1m',**(args | {'as_of':at(10,16)}))
        self.assertEqual(len(ranges),1)

    def test_off_grid_snapshot_is_not_a_candle(self):
        p=source();p['chart']['result'][0]['timestamp'][5]+=1
        _, report=audit_session_source(p,'THYAO','1m',**WINDOW)
        self.assertEqual(len(report['excluded']['off_grid']),1)
        self.assertFalse(report['rangeCoverageComplete'])

    def test_half_day_does_not_require_afternoon(self):
        start=at(12,30,28,10)
        p=source(start=start,count=15)
        ranges, report=audit_session_source(p,'THYAO','1m',start=start,through=at(13,0,28,10),
                                            as_of=at(14,0,28,10),publication_delay=timedelta(minutes=15))
        self.assertEqual(len(ranges),10)
        self.assertTrue(report['rangeCoverageComplete'])
        self.assertEqual(len(report['excluded']['boundary']),5)

    def test_fifteen_minute_bar_crossing_close_is_not_clipped(self):
        _, report=audit_session_source(source('15m',at(18),1),'THYAO','15m',
            start=at(18),through=at(18,10),as_of=at(19),publication_delay=timedelta(minutes=15))
        self.assertEqual(len(report['gaps']),1)
        self.assertEqual(report['acceptedRanges'],0)

    def test_weekend_has_no_expected_price_ranges(self):
        _, report=audit_session_source(source(),'THYAO','1m',start=at(10,day=5),through=at(18,day=6),
            as_of=at(19,day=6),publication_delay=timedelta(minutes=15))
        self.assertEqual(report['requiredSessionSegments'],[])
        self.assertEqual(report['gaps'],[])

    def test_one_minute_evidence_does_not_enable_one_minute_analysis(self):
        with self.assertRaises(ValueError):summarize(source(),'THYAO','1m')

    def test_wrong_instrument_and_daily_evidence_rejected(self):
        for symbol,interval in (('BIMAS','1m'),('THYAO','1d'),('THYAO','15m')):
            with self.assertRaises(ValueError):audit_session_source(source(),symbol,interval,**WINDOW)

    def test_nonfinite_ohlc_never_becomes_evidence(self):
        p=source();p['chart']['result'][0]['indicators']['quote'][0]['low'][2]=float('nan')
        _, report=audit_session_source(p,'THYAO','1m',**WINDOW)
        self.assertEqual(len(report['excluded']['invalid']),1)
        self.assertFalse(report['rangeCoverageComplete'])
