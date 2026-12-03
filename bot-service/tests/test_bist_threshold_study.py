import unittest
from datetime import datetime, timedelta, timezone
import pandas as pd

from bist_threshold_study import decision, policies, forward_proxy
from signals import generate_signal, TIMEFRAME_ROC_THRESHOLDS


class ThresholdStudyTests(unittest.TestCase):
    def test_diagnostic_matches_engine_at_boundaries(self):
        for direction in (1, -1):
            for adx in (29, 30, 30.01, 40, 50, 51):
                for roc in (1.5, 1.51, 2, 2.01, 3.01, 5.01):
                    for rsi in (24.9, 25, 30, 40, 60, 70, 75, 75.1):
                        row = dict(close=100., ema20=100-direction, ema50=100-2*direction,
                                   ema200=100-3*direction, adx=adx, roc=direction*roc,
                                   rsi=rsi, plus_di=25+direction, minus_di=25-direction,
                                   volume=100., atr=1., macd=direction, macd_signal=0.,
                                   close_time=datetime(2026, 12, 1, tzinfo=timezone.utc))
                        previous = row | {'macd': -direction}
                        frame = pd.DataFrame([previous]*19+[row])
                        actual = generate_signal(frame, 'TEST', '15m', strict=True)
                        result = decision(row, previous, 100., policies('15m')['baseline'], '15m')
                        self.assertEqual(bool(actual), result['passed'])
                        if actual:
                            self.assertEqual(actual['strength'], result['strength'])

    def test_variants_do_not_mutate_production_thresholds(self):
        original = dict(TIMEFRAME_ROC_THRESHOLDS)
        candidates = policies('15m')
        candidates['roc_half']['roc'] = 0
        self.assertEqual(candidates['baseline']['roc'], 1.5)
        self.assertEqual(TIMEFRAME_ROC_THRESHOLDS, original)

    def test_forward_proxy_waits_one_bar_and_rejects_overnight(self):
        start = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
        frame = pd.DataFrame({'close_time':[start+timedelta(minutes=15*i) for i in range(6)],
                              'close':[100., 200., 210., 220., 230., 240.]})
        self.assertAlmostEqual(forward_proxy(frame, 0, 1, 4)['change'], 20.)
        self.assertAlmostEqual(forward_proxy(frame, 0, -1, 4)['change'], -20.)
        self.assertIsNone(forward_proxy(frame, 1, 1, 4))
        frame.loc[5, 'close_time'] += timedelta(days=1)
        self.assertIsNone(forward_proxy(frame, 0, 1, 4))


if __name__ == '__main__':
    unittest.main()
