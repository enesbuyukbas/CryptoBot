import copy
import unittest
from datetime import timedelta

from bist_dashboard import build_snapshot
from bist_tracking_fixtures import observation, local


class BistDashboardTests(unittest.TestCase):
    def test_analysis_survives_without_outcome_evidence(self):
        source = observation()
        original = copy.deepcopy(source)
        result = build_snapshot([{'status': 'signal', 'observation': source}], generated_at=local()+timedelta(hours=1))
        row = result['rows'][0]
        self.assertEqual(row['decision'], 'signal')
        self.assertEqual(row['outcome'], 'unverified')
        self.assertEqual(row['referencePrice'], source['referencePrice']['value'])
        self.assertFalse(result['live'])
        self.assertEqual(source, original)

    def test_blocked_and_no_signal_are_distinct_counts(self):
        result = build_snapshot([
            {'status':'no_signal', 'observation':observation(has_signal=False)},
            {'status':'blocked', 'venue':'bist', 'market':'equity', 'symbol':'BIMAS', 'timeframe':'15m'}
        ], generated_at=local())
        self.assertEqual(result['summary']['15m'], dict(signal=0, no_signal=1, blocked=1, attempted=2))
        self.assertEqual(result['summary']['1d']['attempted'], 0)

    def test_foreign_market_tampering_duplicates_and_future_analysis_rejected(self):
        source = observation()
        cases = [
            [{'status':'blocked','venue':'binance','market':'spot','symbol':'BTCUSDT','timeframe':'15m'}],
            [{'status':'no_signal','observation':source}],
            [{'status':'signal','observation':source}]*2,
            [{'status':'signal','observation':source | {'market':'spot'}}]
        ]
        for records in cases:
            with self.assertRaises(ValueError): build_snapshot(records, generated_at=local())
        with self.assertRaises(ValueError):
            build_snapshot([{'status':'signal','observation':source}], generated_at=local()-timedelta(minutes=1))
