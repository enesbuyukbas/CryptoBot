import copy
import unittest
from datetime import date, datetime, timedelta, timezone

from test_bist_coverage import fixture, AS_OF
from bist_gap_experiment import estimate_one_day, experiment, summarize_experiments
from bist_daily_history import prepare_daily_history
from bist_reference import ISTANBUL

WINDOW = dict(start=date(2023,1,1), end=date(2026,12,3), as_of=AS_OF, publication_delay=timedelta(minutes=15))
GAP = date(2024,4,9)


def gap_index(payload, gap=GAP):
    return next(i for i,t in enumerate(payload['chart']['result'][0]['timestamp'])
                if datetime.fromtimestamp(t, ISTANBUL).date() == gap)


class GapExperimentTests(unittest.TestCase):
    def test_all_methods_preserve_source_and_latest_real_prices(self):
        source = fixture()
        original = copy.deepcopy(source)
        index = gap_index(source)
        for method in ('previous','next','midpoint'):
            estimate = estimate_one_day(source,'BIMAS',GAP,method,artificial=True,**WINDOW)
            self.assertEqual(source,original)
            quote = estimate['chart']['result'][0]['indicators']['quote'][0]
            self.assertEqual(quote['close'][-1],original['chart']['result'][0]['indicators']['quote'][0]['close'][-1])
            self.assertLessEqual(quote['low'][index],quote['close'][index])
            self.assertGreaterEqual(quote['high'][index],quote['open'][index])

    def test_unfilled_gap_remains_rejected_by_normal_preparation(self):
        source = fixture()
        source['chart']['result'][0]['indicators']['quote'][0]['close'][gap_index(source)] = None
        result = experiment(source,'BIMAS',GAP,**WINDOW)
        self.assertIsNone(result['baseline'])
        self.assertFalse(result['production_ready'])
        with self.assertRaises(ValueError):
            prepare_daily_history(source,'BIMAS',**WINDOW)

    def test_recent_gap_multiple_gaps_and_unknown_method_rejected(self):
        source = fixture()
        with self.assertRaises(ValueError):
            estimate_one_day(source,'BIMAS',date(2026,12,1),'midpoint',artificial=True,**WINDOW)
        with self.assertRaises(ValueError):
            estimate_one_day(source,'BIMAS',GAP,'unknown',artificial=True,**WINDOW)
        quote = source['chart']['result'][0]['indicators']['quote'][0]
        index = gap_index(source)
        quote['close'][index] = quote['close'][index+1] = None
        with self.assertRaises(ValueError):
            estimate_one_day(source,'BIMAS',GAP,'midpoint',**WINDOW)

    def test_known_truth_compared_and_no_signal_is_explicit(self):
        result = experiment(fixture(),'BIMAS',GAP,artificial=True,**WINDOW)
        self.assertIsNotNone(result['baseline'])
        self.assertEqual(set(result['comparisons']),{'previous','next','midpoint'})
        self.assertTrue(all(value['max_level_relative_delta'] >= 0 for value in result['comparisons'].values()))

    def test_hidden_truth_does_not_leak_into_estimate(self):
        source = fixture()
        altered = copy.deepcopy(source)
        i = gap_index(source)
        q = altered['chart']['result'][0]['indicators']['quote'][0]
        for key in ('open','high','low','close'):
            q[key][i] *= 5
        altered['chart']['result'][0]['indicators']['adjclose'][0]['adjclose'][i] *= 5
        a = estimate_one_day(source,'BIMAS',GAP,'midpoint',artificial=True,**WINDOW)
        b = estimate_one_day(altered,'BIMAS',GAP,'midpoint',artificial=True,**WINDOW)
        self.assertEqual(a,b)

    def test_200_session_age_boundary_is_measured_in_trading_sessions(self):
        source = fixture()
        stamps = source['chart']['result'][0]['timestamp']
        old = datetime.fromtimestamp(stamps[-201],ISTANBUL).date()
        recent = datetime.fromtimestamp(stamps[-200],ISTANBUL).date()
        estimate_one_day(source,'BIMAS',old,'midpoint',artificial=True,**WINDOW)
        with self.assertRaises(ValueError):
            estimate_one_day(source,'BIMAS',recent,'midpoint',artificial=True,**WINDOW)

    def test_summary_keeps_failures_and_unknown_truth_separate(self):
        control = experiment(fixture(),'BIMAS',GAP,artificial=True,**WINDOW)
        summary = summarize_experiments([control, {'symbol':'FAIL','error_type':'ValueError'}])
        self.assertEqual(summary['errors'],1)
        self.assertEqual(summary['known_truth_controls']['symbols'],1)
        self.assertEqual(summary['missing_day_sensitivity']['symbols'],0)
        self.assertIsNone(summary['missing_day_sensitivity']['max_level_relative_delta'])
        self.assertFalse(summary['production_ready'])
