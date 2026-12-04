import sys
import unittest
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bist_coverage import evaluate, aggregate
from bist_reference import completed_sessions

AS_OF = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)


def fixture():
    days = completed_sessions(date(2023, 1, 1), date(2026, 12, 3),
                              as_of=AS_OF, publication_delay=timedelta(minutes=15))
    prices = [100+i*.03+(i % 7)*.1 for i in range(len(days))]
    return {'chart': {'result': [{'meta': {'symbol': 'BIMAS.IS', 'currency': 'TRY',
        'exchangeTimezoneName': 'Europe/Istanbul', 'dataGranularity': '1d'},
        'timestamp': [int(datetime(day.year, day.month, day.day, 7, tzinfo=timezone.utc).timestamp()) for day in days],
        'indicators': {'quote': [{'open': prices[:], 'high': [p+1 for p in prices],
            'low': [p-1 for p in prices], 'close': prices[:], 'volume': [1000]*len(prices)}],
            'adjclose': [{'adjclose': prices[:]}]}}]}}


class CoverageTests(unittest.TestCase):
    def test_complete_fixture_uses_real_indicator_engine(self):
        result = evaluate(fixture(), 'BIMAS', as_of=AS_OF)
        self.assertEqual(result['status'], 'indicators_ready')
        self.assertGreater(result['indicator_rows'], 750)
        self.assertEqual(result['anchor_session'], '2026-12-02')
        self.assertFalse(result['production_ready'])

    def test_invalid_history_never_reaches_indicator_engine(self):
        payload = fixture()
        payload['chart']['result'][0]['indicators']['quote'][0]['close'][10] = None
        with patch('bist_coverage.add_indicators') as engine:
            result = evaluate(payload, 'BIMAS', as_of=AS_OF)
        engine.assert_not_called()
        self.assertIn('invalid_sessions', result['reasons'])

    def test_short_source_history_is_not_claimed_to_be_an_ipo_date(self):
        payload = fixture()
        source = payload['chart']['result'][0]
        source['timestamp'] = source['timestamp'][-100:]
        source['indicators']['quote'][0] = {k:v[-100:] for k,v in source['indicators']['quote'][0].items()}
        source['indicators']['adjclose'][0]['adjclose'] = source['indicators']['adjclose'][0]['adjclose'][-100:]
        result = evaluate(payload, 'BIMAS', as_of=AS_OF)
        self.assertGreater(result['missing_before_first_source_row'], 0)
        self.assertIn('insufficient_history', result['reasons'])
        self.assertEqual(result['status'], 'blocked')

    def test_incomplete_scan_and_overlapping_reasons_are_explicit(self):
        summary = aggregate([{'status':'blocked', 'reasons':['invalid_sessions','insufficient_history'],
                              'invalid_sessions':['2024-04-09']}, {'status':'request_error'}], 100)
        self.assertEqual(summary['attempted'], 2)
        self.assertEqual(summary['unattempted'], 98)
        self.assertEqual(summary['invalid_session_frequency'], {'2024-04-09':1})

    def test_indicator_failure_is_not_readiness(self):
        with patch('bist_coverage.add_indicators', return_value=None):
            result = evaluate(fixture(), 'BIMAS', as_of=AS_OF)
        self.assertEqual(result['reasons'], ['indicator_failure'])
        self.assertEqual(result['status'], 'blocked')

    def late_source(self):
        payload = fixture()
        source = payload['chart']['result'][0]
        source['timestamp'] = source['timestamp'][-800:]
        source['indicators']['quote'][0] = {k:v[-800:] for k,v in source['indicators']['quote'][0].items()}
        source['indicators']['adjclose'][0]['adjclose'] = source['indicators']['adjclose'][0]['adjclose'][-800:]
        return payload

    def test_late_start_with_sufficient_real_history_is_analyzed(self):
        result = evaluate(self.late_source(), 'BIMAS', as_of=AS_OF)
        self.assertEqual(result['status'], 'indicators_ready')
        self.assertEqual(result['indicator_rows'], 800)
        self.assertGreater(result['missing_before_first_source_row'], 0)
        self.assertEqual(result['missing_sessions'], [])
        self.assertEqual(result['analysis_start'], result['first_source_date'])
        self.assertFalse(result['source_start_is_listing_date'])

    def test_leading_invalid_row_is_not_trimmed(self):
        payload = self.late_source()
        payload['chart']['result'][0]['indicators']['quote'][0]['close'][0] = None
        result = evaluate(payload, 'BIMAS', as_of=AS_OF, allow_old_single_gap=True)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['invalid_sessions'], [result['first_source_date']])

    def test_internal_missing_session_still_blocks_late_source(self):
        payload = self.late_source()
        source = payload['chart']['result'][0]
        source['timestamp'].pop(50)
        for values in source['indicators']['quote'][0].values():
            values.pop(50)
        source['indicators']['adjclose'][0]['adjclose'].pop(50)
        result = evaluate(payload, 'BIMAS', as_of=AS_OF, allow_old_single_gap=True)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(len(result['missing_sessions']), 1)

    def test_trailing_missing_session_still_blocks(self):
        payload = self.late_source()
        source = payload['chart']['result'][0]
        source['timestamp'].pop()
        for values in source['indicators']['quote'][0].values():
            values.pop()
        source['indicators']['adjclose'][0]['adjclose'].pop()
        result = evaluate(payload, 'BIMAS', as_of=AS_OF)
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('2026-12-02', result['missing_sessions'])
