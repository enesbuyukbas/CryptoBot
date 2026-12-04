import copy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bist_intraday_history import audit_intraday, prepare_intraday_history, _grid
from bist_reference import ISTANBUL


def payload(interval='15m', day=date(2026, 12, 2)):
    times = list(_grid(day, interval))
    return {'chart': {'result': [{'meta': {'symbol': 'THYAO.IS', 'currency': 'TRY',
        'exchangeTimezoneName': 'Europe/Istanbul', 'dataGranularity': interval},
        'timestamp': [int(t.timestamp()) for t in times], 'indicators': {'quote': [{
        'open': [100]*len(times), 'high': [102]*len(times), 'low': [99]*len(times),
        'close': [101]*len(times), 'volume': [0]*len(times)}]}}]}}


def window(day=date(2026, 12, 2)):
    return dict(start=day, end=day, as_of=datetime(2026, 12, 3, tzinfo=timezone.utc),
                publication_delay=timedelta(minutes=15))


class IntradayHistoryTests(unittest.TestCase):
    def test_full_day_and_half_day_expected_counts(self):
        self.assertEqual(len(_grid(date(2026, 12, 2), '15m')), 32)
        self.assertEqual(len(_grid(date(2026, 10, 28), '15m')), 10)
        self.assertEqual(len(_grid(date(2026, 12, 2), '1h')), 7)
        self.assertEqual(len(_grid(date(2026, 10, 28), '1h')), 2)
        self.assertEqual(_grid(date(2026, 10, 29), '15m'), {})
        self.assertEqual(_grid(date(2026, 11, 29), '1h'), {})

    def test_valid_zero_volume_preserved_and_source_immutable(self):
        p = payload(); original = copy.deepcopy(p)
        frame, report = prepare_intraday_history(p, 'THYAO', '15m', minimum=1, **window())
        self.assertEqual(len(frame), 32)
        self.assertTrue(report['interior_grid_complete'])
        self.assertFalse(frame.attrs['outcome_evidence_allowed'])
        self.assertEqual(frame.iloc[0]['volume'], 0)
        self.assertEqual(p, original)

    def test_hourly_is_not_relabelled_or_extended(self):
        frame, report = prepare_intraday_history(payload('1h'), 'THYAO', '1h', minimum=1, **window())
        self.assertEqual(frame.iloc[0]['source_start'].hour, 10)
        self.assertEqual(frame.iloc[0]['source_start'].minute, 30)
        self.assertEqual(frame.index[-1].astimezone(ISTANBUL).hour, 17)
        self.assertFalse(report['complete_session_history'])

    def test_missing_middle_and_last_bar_are_detected(self):
        for index in (5, -1):
            p = payload(); s = p['chart']['result'][0]
            s['timestamp'].pop(index)
            for values in s['indicators']['quote'][0].values(): values.pop(index)
            report, _ = audit_intraday(p, 'THYAO', '15m', **window())
            self.assertEqual(len(report['missing']), 1)
            with self.assertRaises(ValueError):
                prepare_intraday_history(p, 'THYAO', '15m', minimum=1, **window())

    def test_hourly_appended_closing_quote_is_excluded_not_an_hour(self):
        p = payload('1h'); source = p['chart']['result'][0]
        stamp = datetime(2026, 12, 2, 18, tzinfo=ISTANBUL)
        source['timestamp'].append(int(stamp.timestamp()))
        for values in source['indicators']['quote'][0].values():
            values.append(None)
        original = copy.deepcopy(p)
        frame, report = prepare_intraday_history(p, 'THYAO', '1h', minimum=1, **window())
        self.assertEqual(len(frame), 7)
        self.assertEqual(report['excluded_boundary'], [stamp.isoformat()])
        self.assertTrue(report['interior_grid_complete'])
        self.assertEqual(p, original)
        # An arbitrary post-session time must still fail the audit.
        source['timestamp'][-1] += 60
        report, _ = audit_intraday(p, 'THYAO', '1h', **window())
        self.assertEqual(len(report['unexpected']), 1)

    def test_invalid_in_session_is_not_silently_dropped(self):
        p = payload(); p['chart']['result'][0]['indicators']['quote'][0]['close'][4] = None
        report, _ = audit_intraday(p, 'THYAO', '15m', **window())
        self.assertEqual(len(report['invalid']), 1)
        self.assertFalse(report['interior_grid_complete'])

    def test_publication_boundary(self):
        args = window(); args['as_of'] = datetime(2026, 12, 2, 7, 29, tzinfo=timezone.utc)
        report, frame = audit_intraday(payload(), 'THYAO', '15m', **args)
        self.assertEqual(len(frame), 0)
        self.assertEqual(len(report['pending']), 32)
        self.assertEqual(report['missing'], [])
        args['as_of'] += timedelta(minutes=1)
        report, frame = audit_intraday(payload(), 'THYAO', '15m', **args)
        self.assertEqual(len(frame), 1)

    def test_half_day_afternoon_is_explicitly_excluded(self):
        p = payload(day=date(2026, 10, 28)); s = p['chart']['result'][0]
        s['timestamp'].append(int(datetime(2026, 10, 28, 13, tzinfo=ISTANBUL).timestamp()))
        for values in s['indicators']['quote'][0].values(): values.append(None)
        report, frame = audit_intraday(p, 'THYAO', '15m', **window(date(2026, 10, 28)))
        self.assertEqual(len(frame), 10)
        self.assertEqual(len(report['excluded_boundary']), 1)
        self.assertTrue(report['interior_grid_complete'])

    def test_historical_off_grid_is_rejected(self):
        p = payload(); p['chart']['result'][0]['timestamp'][4] += 1
        report, _ = audit_intraday(p, 'THYAO', '15m', **window())
        self.assertEqual(len(report['unexpected']), 1)
        self.assertEqual(len(report['missing']), 1)

    def test_holidays_do_not_create_missing_slots(self):
        args = window(date(2026, 10, 28)); args['end'] = date(2026, 10, 29)
        report, _ = audit_intraday(payload(day=date(2026, 10, 28)), 'THYAO', '15m', **args)
        self.assertEqual(report['missing'], [])

    def test_empty_source_and_insufficient_history_rejected(self):
        for p in (payload(), payload(day=date(2026, 10, 29))):
            with self.assertRaises(ValueError):
                prepare_intraday_history(p, 'THYAO', '15m', **window())

    def test_bad_input_rejected(self):
        for changes in ({'as_of': datetime(2026, 12, 3)},
                        {'publication_delay': timedelta(seconds=-1)},
                        {'end': date(2027, 1, 1)}):
            with self.assertRaises(ValueError):
                audit_intraday(payload(), 'THYAO', '15m', **(window() | changes))
        with self.assertRaises(ValueError):
            audit_intraday(payload(), 'THYAO', '4h', **window())
