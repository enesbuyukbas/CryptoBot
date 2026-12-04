import copy
from datetime import datetime, timedelta, timezone
import unittest

from test_bist_intraday_history import payload, window
from bist_intraday_compare import compare_intervals


def matching():
    small, large = payload(), payload('1h')
    # Constant-price fixture has matching OHLC across each aggregate.
    small['chart']['result'][0]['indicators']['quote'][0]['volume'] = [10]*32
    large['chart']['result'][0]['indicators']['quote'][0]['volume'] = [40]*7
    return small, large


def compare(small, large, **kwargs):
    args = window()
    return compare_intervals(small, large, 'THYAO', as_of=kwargs.get('as_of', args['as_of']),
                             publication_delay=timedelta(minutes=15))


class IntradayComparisonTests(unittest.TestCase):
    def test_matches_seven_complete_hours_without_mutation(self):
        small, large = matching(); original = copy.deepcopy((small, large))
        result = compare(small, large)
        self.assertEqual(result['interior_compared'], 7)
        self.assertEqual(result['interior_mismatches'], 0)
        self.assertEqual((small, large), original)
        self.assertFalse(result['production_ready'])

    def test_price_match_does_not_hide_volume_mismatch(self):
        small, large = matching()
        large['chart']['result'][0]['indicators']['quote'][0]['volume'][0] = 0
        result = compare(small, large)
        self.assertEqual(result['interior_mismatches'], 1)
        self.assertEqual(result['comparisons'][0]['fields'], ['volume'])

    def test_invalid_underlying_bar_is_not_zero_filled(self):
        small, large = matching()
        small['chart']['result'][0]['indicators']['quote'][0]['close'][2] = None
        result = compare(small, large)
        self.assertEqual(result['interior_compared'], 6)
        self.assertEqual(result['comparisons'][0]['status'], 'insufficient_evidence')

    def test_no_incomplete_hour_compared(self):
        small, large = matching()
        result = compare(small, large, as_of=datetime(2026, 12, 2, 8, 44, tzinfo=timezone.utc))
        self.assertEqual(result['interior_compared'], 0)

    def test_boundary_match_is_not_complete_session_evidence(self):
        small, large = matching(); source = large['chart']['result'][0]
        source['timestamp'].append(source['timestamp'][-1]+3600)
        for k, values in source['indicators']['quote'][0].items():
            values.append(20 if k == 'volume' else values[-1])
        result = compare(small, large)
        self.assertEqual(result['comparisons'][-1]['scope'], 'boundary_continuous_slice')
        self.assertEqual(result['comparisons'][-1]['status'], 'match')
        self.assertEqual(result['interior_compared'], 7)
