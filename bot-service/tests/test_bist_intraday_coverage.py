import sys
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bist_intraday_coverage import inspect_intraday,aggregate

NOW=datetime(2026,12,3,5,tzinfo=timezone.utc)


def fixture(interval='15m'):
    # UTC 07:00 is local 10:00; a full continuous-trading session, no auctions.
    starts=[datetime(2026,12,2,7,tzinfo=timezone.utc)+timedelta(minutes=15*i) for i in range(32)]
    return {'chart':{'result':[{'meta':{'symbol':'THYAO.IS','currency':'TRY',
        'exchangeTimezoneName':'Europe/Istanbul','dataGranularity':interval},
        'timestamp':[int(t.timestamp()) for t in starts],
        'indicators':{'quote':[{'open':[100]*32,'high':[102]*32,'low':[99]*32,
            'close':[101]*32,'volume':[1000]*32}]}}]}}


class IntradayCoverageTests(unittest.TestCase):
    def test_full_grids_are_only_candidates(self):
        result=inspect_intraday(fixture(),'THYAO','15m',as_of=NOW)
        self.assertEqual(result['four_hour_complete_grid_candidates'],2)
        self.assertEqual(result['missing_or_invalid_15m_grid_slots'],0)
        self.assertFalse(result['four_hour_ready'])
        self.assertFalse(result['session_continuity_verified'])

    def test_invalid_slot_prevents_complete_four_hour_candidate(self):
        payload=fixture()
        payload['chart']['result'][0]['indicators']['quote'][0]['close'][3]=None
        result=inspect_intraday(payload,'THYAO','15m',as_of=NOW)
        self.assertEqual(result['four_hour_complete_grid_candidates'],1)
        self.assertEqual(result['missing_or_invalid_15m_grid_slots'],1)

    def test_unpublished_and_open_interval_not_counted(self):
        result=inspect_intraday(fixture(),'THYAO','15m',as_of=datetime(2026,12,2,7,29,tzinfo=timezone.utc))
        self.assertEqual(result['nominally_closed_valid_rows'],0)
        self.assertEqual(result['four_hour_complete_grid_candidates'],0)

    def test_hourly_grid_not_relabelled_as_four_hour(self):
        payload=fixture('1h')
        source=payload['chart']['result'][0]
        source['timestamp']=[int((datetime(2026,12,2,6,30,tzinfo=timezone.utc)+timedelta(hours=i)).timestamp()) for i in range(9)]
        source['indicators']['quote'][0]={k:v[:9] for k,v in source['indicators']['quote'][0].items()}
        result=inspect_intraday(payload,'THYAO','1h',as_of=NOW)
        self.assertIn('09:30',result['valid_local_start_times'])
        self.assertIsNone(result['four_hour_complete_grid_candidates'])

    def test_wrong_interval_and_naive_clock_rejected(self):
        for interval,clock in [('4h',NOW),('15m',NOW.replace(tzinfo=None)),('1h',NOW)]:
            with self.assertRaises(ValueError):
                inspect_intraday(fixture(),'THYAO',interval,as_of=clock)

    def test_half_day_not_padded_into_full_four_hour_blocks(self):
        payload=fixture()
        source=payload['chart']['result'][0]
        source['timestamp']=[int((datetime(2026,10,28,7,tzinfo=timezone.utc)+timedelta(minutes=15*i)).timestamp()) for i in range(32)]
        result=inspect_intraday(payload,'THYAO','15m',as_of=datetime(2026,10,29,tzinfo=timezone.utc))
        self.assertEqual(result['four_hour_complete_grid_candidates'],0)

    def test_request_errors_not_counted_as_valid_sources(self):
        result=inspect_intraday(fixture(),'THYAO','15m',as_of=NOW)
        summary=aggregate([result,{'symbol':'THYAO','interval':'1h','error_type':'HTTPError'}],100)
        self.assertEqual(summary['1h']['source_success'],0)
        self.assertEqual(summary['15m']['source_success'],1)
        self.assertEqual(summary['4h']['meets_750_candidate_count'],0)
