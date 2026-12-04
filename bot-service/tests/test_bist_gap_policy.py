from copy import deepcopy
import unittest
from unittest.mock import patch

from test_bist_gap_experiment import fixture, gap_index, WINDOW, GAP
from test_bist_coverage import AS_OF
from bist_gap_experiment import experiment
from bist_gap_policy import prepare_research_history, require_consensus
from bist_coverage import evaluate
from bist_daily_history import prepare_daily_history


class GapPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.variants = experiment(fixture(),'BIMAS',GAP,artificial=True,**WINDOW)['variants']

    def source_with_gap(self):
        source = fixture()
        source['chart']['result'][0]['indicators']['quote'][0]['close'][gap_index(source)] = None
        return source

    def test_estimate_is_marked_source_unchanged_and_default_still_strict(self):
        source = self.source_with_gap()
        original = deepcopy(source)
        frame = prepare_research_history(source,'BIMAS',**WINDOW)
        self.assertEqual(source,original)
        self.assertEqual(int(frame['synthetic'].sum()),1)
        self.assertTrue(frame.loc[frame['synthetic'],'source_close'].isna().all())
        self.assertFalse(frame.attrs['gap_policy']['outcome_evidence_allowed'])
        self.assertFalse(frame.attrs['production_ready'])
        with self.assertRaises(ValueError):
            prepare_daily_history(source,'BIMAS',**WINDOW)

    def test_clean_history_does_not_run_estimates(self):
        with patch('bist_gap_policy.experiment') as trial:
            frame = prepare_research_history(fixture(),'BIMAS',**WINDOW)
        trial.assert_not_called()
        self.assertFalse(frame['synthetic'].any())

    def test_direction_strength_and_signal_presence_must_agree(self):
        for signal in ({'direction':'BUY','strength':70}, {'direction':'SELL','strength':70}):
            values = deepcopy(self.variants)
            values['previous']['signal'] = signal
            with self.assertRaises(ValueError):
                require_consensus(values)
        values = deepcopy(self.variants)
        for value in values.values():
            value['signal'] = {'direction':'BUY','strength':70}
        values['next']['signal']['strength'] = 71
        with self.assertRaises(ValueError):
            require_consensus(values)

    def test_all_pairs_checked_not_just_midpoint(self):
        values = deepcopy(self.variants)
        price = values['midpoint']['price']
        centre = values['midpoint']['indicators']['ema200']
        values['previous']['indicators']['ema200'] = centre-price*.000075
        values['next']['indicators']['ema200'] = centre+price*.000075
        with self.assertRaisesRegex(ValueError,'indicator tolerance'):
            require_consensus(values)

    def test_nonfinite_missing_methods_and_levels_rejected(self):
        values = deepcopy(self.variants)
        values['previous']['indicators']['rsi'] = float('nan')
        with self.assertRaises(ValueError):
            require_consensus(values)
        with self.assertRaises(ValueError):
            require_consensus({'midpoint':self.variants['midpoint']})
        values = deepcopy(self.variants)
        values['previous']['hypothetical_levels']['BUY']['target_price'] *= 1.001
        with self.assertRaisesRegex(ValueError,'level tolerance'):
            require_consensus(values)

    def test_policy_requires_explicit_coverage_opt_in(self):
        source = self.source_with_gap()
        self.assertEqual(evaluate(source,'BIMAS',as_of=AS_OF)['status'],'blocked')
        result = evaluate(source,'BIMAS',as_of=AS_OF,allow_old_single_gap=True)
        self.assertEqual(result['status'],'indicators_ready_estimated')
        self.assertEqual(result['invalid_sessions'],[GAP.isoformat()])

    def test_rejection_preserves_blocked_status(self):
        with patch('bist_gap_policy.require_consensus',side_effect=ValueError('disagreement')):
            result = evaluate(self.source_with_gap(),'BIMAS',as_of=AS_OF,allow_old_single_gap=True)
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(result['policy_rejection'],'disagreement')
