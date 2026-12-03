import copy
from datetime import date, datetime, timedelta, timezone
import math
import unittest

from test_bist_intraday_history import payload
from bist_intraday_history import _grid, prepare_intraday_history
from bist_hourly_experiment import history_variants, experiment, summarize


WINDOW = dict(start=date(2025, 1, 1), end=date(2026, 12, 2),
              as_of=datetime(2026, 12, 3, tzinfo=timezone.utc), publication_delay=timedelta(minutes=15))


def fixture(later=1080):
    slots = []
    day = WINDOW['start']
    while day <= WINDOW['end']:
        slots.extend(_grid(day, '1h'))
        day += timedelta(days=1)
    slots = slots[-2000:]
    p = payload('1h'); source = p['chart']['result'][0]
    source['timestamp'] = [int(t.timestamp()) for t in slots]
    prices = [100 + i * .01 + math.sin(i / 9) for i in range(2000)]
    quote = {'open': prices.copy(), 'high': [x+1 for x in prices],
             'low': [x-1 for x in prices], 'close': prices.copy(), 'volume': [1000.]*2000}
    for values in quote.values(): values[-later-1] = None
    source['indicators']['quote'] = [quote]
    return p


class HourlyExperimentTests(unittest.TestCase):
    def test_separate_real_suffix_and_estimates_without_mutating_source(self):
        p = fixture(); before = copy.deepcopy(p)
        frames, details = history_variants(p, 'THYAO', **WINDOW)
        self.assertEqual(details['observed_suffix_bars'], 1080)
        self.assertFalse(details['missing_candle_truth_known'])
        self.assertEqual(len(frames['observed_1000']), 1000)
        self.assertFalse(frames['observed_suffix']['synthetic'].any())
        for method in ('previous', 'next', 'midpoint'):
            frame = frames['estimated_long_'+method]
            self.assertEqual(len(frame), 2000)
            self.assertEqual(frame['synthetic'].sum(), 1)
            self.assertTrue(frame.index.is_unique)
            self.assertTrue(frame.index.is_monotonic_increasing)
            self.assertEqual(frame.iloc[-1]['close'], frames['observed_suffix'].iloc[-1]['close'])
            self.assertFalse(frame.attrs['outcome_evidence_allowed'])
        self.assertEqual(p, before)
        with self.assertRaises(ValueError):
            prepare_intraday_history(p, 'THYAO', '1h', **WINDOW)

    def test_minimum_is_not_relaxed_for_recent_gap(self):
        with self.assertRaises(ValueError):
            history_variants(fixture(later=999), 'THYAO', **WINDOW)
        frames, _ = history_variants(fixture(later=1000), 'THYAO', **WINDOW)
        self.assertEqual(len(frames['observed_suffix']), 1000)

    def test_multiple_gaps_rejected(self):
        p = fixture()
        p['chart']['result'][0]['indicators']['quote'][0]['close'][-4] = None
        with self.assertRaises(ValueError):
            history_variants(p, 'THYAO', **WINDOW)

    def test_less_than_2000_available_bars_are_not_invented(self):
        p = fixture(); s = p['chart']['result'][0]
        s['timestamp'] = s['timestamp'][-1500:]
        s['indicators']['quote'][0] = {k: v[-1500:] for k, v in s['indicators']['quote'][0].items()}
        frames, details = history_variants(p, 'THYAO', **WINDOW)
        self.assertEqual(details['long_history_bars'], 1500)
        self.assertEqual(len(frames['observed_suffix']), 1080)
        self.assertEqual(len(frames['estimated_long_midpoint']), 1500)

    def test_missing_row_can_be_experimented_but_not_claimed_observed(self):
        p = fixture(); source = p['chart']['result'][0]
        source['timestamp'].pop(-1081)
        for values in source['indicators']['quote'][0].values(): values.pop(-1081)
        frames, _ = history_variants(p, 'THYAO', **WINDOW)
        self.assertEqual(frames['estimated_long_previous']['synthetic'].sum(), 1)
        self.assertEqual(len(frames['observed_suffix']), 1080)

    def test_real_calculation_reports_all_variants_and_no_volume_evidence(self):
        p = fixture()
        small = payload(); s = small['chart']['result'][0]
        s['timestamp'] = []
        for k in s['indicators']['quote'][0]: s['indicators']['quote'][0][k] = []
        result = experiment(p, small, 'THYAO', **WINDOW)
        self.assertEqual(result['interior_hours_cross_checked'], 0)
        self.assertEqual(len(result['comparisons']['source_volume']), 4)
        self.assertNotIn('observed_15m_volume', result['groups'])
        self.assertFalse(result['production_ready'])
        self.assertEqual(summarize([result, {'error_type': 'ValueError'}])['errors'], 1)

    def test_volume_correction_is_separate_and_requires_matching_prices(self):
        p = fixture(); source = p['chart']['result'][0]
        small = payload(); s = small['chart']['result'][0]
        s['timestamp'] = [source['timestamp'][-1]+900*i for i in range(4)]
        q = source['indicators']['quote'][0]
        s['indicators']['quote'][0] = {k: [500. if k == 'volume' else q[k][-1]]*4 for k in q}
        original = copy.deepcopy((p, small))
        result = experiment(p, small, 'THYAO', **WINDOW)
        self.assertEqual(len(result['volume_mismatches']), 1)
        self.assertEqual(len(result['volume_effect']), 5)
        self.assertEqual((p, small), original)
        s['indicators']['quote'][0]['high'][0] += 1
        with self.assertRaises(ValueError):
            experiment(p, small, 'THYAO', **WINDOW)
