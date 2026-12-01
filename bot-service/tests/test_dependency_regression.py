"""Numerical upgrade gate, captured on TA-Lib 0.4.28 / NumPy 1.24.2.

Synthetic A06 series only; no market data or database access. Keep this fixture
unchanged when upgrading dependencies. Compare all twelve indicators, not EMA alone.
"""
import json
from pathlib import Path
import unittest
import numpy as np
from test_indicator_history import series, frame, add_indicators


class DependencyRegressionTests(unittest.TestCase):
    def test_indicators_match_pre_upgrade_reference(self):
        baseline = json.loads((Path(__file__).parent / 'fixtures' / 'indicator_baseline.json').read_text())
        for name, prices in series().items():
            with self.subTest(series=name):
                actual = add_indicators(frame(prices))
                self.assertIsNotNone(actual)
                for column, expected in baseline[name].items():
                    np.testing.assert_allclose(actual[column].iloc[-3:].to_numpy(), expected,
                                               rtol=1e-10, atol=1e-12, err_msg=f'{name}/{column}')
