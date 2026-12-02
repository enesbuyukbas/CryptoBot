"""Offline A01 regressions: real signal code, no repository or DB imports."""
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# config requires a URI at import time. Never inherit the local/live URI.
with patch.dict(os.environ, {"MONGODB_URI": "mongodb://127.0.0.1:1/a01_no_database"}):
    from signals import calculate_atr_based_levels, generate_signal


class SignalLevelTests(unittest.TestCase):
    def test_valid_levels_keep_existing_timeframe_parameters(self):
        expected = {
            "15m": (97.0, 104.5, 103.0, 95.5, 1.5),
            "1h": (96.4, 106.48, 103.6, 93.52, 1.8),
            "4h": (96.0, 108.0, 104.0, 92.0, 2.0),
            "1d": (95.0, 110.0, 105.0, 90.0, 2.0),
        }
        for timeframe, (buy_sl, buy_tp, sell_sl, sell_tp, rr) in expected.items():
            for direction, sl, tp in (("BUY", buy_sl, buy_tp), ("SELL", sell_sl, sell_tp)):
                with self.subTest(timeframe=timeframe, direction=direction):
                    levels = calculate_atr_based_levels(100.0, 2.0, direction, timeframe)
                    self.assertEqual(levels["stop_loss"], sl)
                    self.assertEqual(levels["target_price"], tp)
                    self.assertEqual(levels["risk_reward"], rr)
                    self.assertAlmostEqual(levels["risk_amount"], abs(100.0 - sl))
                    self.assertAlmostEqual(levels["reward_amount"], abs(tp - 100.0))

    def test_rejects_nonpositive_nonfinite_or_nonnumeric_inputs(self):
        for bad in (0, -1, math.nan, math.inf, -math.inf, None, "1", True):
            for field in ("entry", "atr"):
                with self.subTest(field=field, value=bad):
                    entry, atr = (bad, 2.0) if field == "entry" else (100.0, bad)
                    with self.assertRaises(ValueError):
                        calculate_atr_based_levels(entry, atr, "BUY", "1h")

    def test_rejects_unknown_direction_and_timeframe(self):
        for direction, timeframe in (("HOLD", "1h"), ("BUY", "5m")):
            with self.subTest(direction=direction, timeframe=timeframe):
                with self.assertRaises(ValueError):
                    calculate_atr_based_levels(100, 2, direction, timeframe)

    def test_rejects_negative_or_zero_levels(self):
        for direction, atr in (("SELL", 0.3), ("SELL", 0.2), ("BUY", 0.5), ("BUY", 0.4)):
            with self.subTest(direction=direction, atr=atr):
                with self.assertRaises(ValueError):
                    calculate_atr_based_levels(1.0, atr, direction, "1d")

    def test_rejects_overflow(self):
        for direction in ("BUY", "SELL"):
            with self.subTest(direction=direction):
                with self.assertRaises(ValueError):
                    calculate_atr_based_levels(1e308, 1e308, direction, "1d")

    def test_rejects_levels_collapsed_by_eight_decimal_rounding(self):
        for direction in ("BUY", "SELL"):
            for entry, atr in ((1.0, 1e-10), (1e-10, 1e-11), (1.000000004, 1e-10)):
                with self.subTest(direction=direction, entry=entry):
                    with self.assertRaises(ValueError):
                        calculate_atr_based_levels(entry, atr, direction, "1h")

    def test_rejects_zero_rounded_risk_even_when_price_levels_are_distinct(self):
        for direction, entry in (("BUY", 1.000000004), ("SELL", 0.999999996)):
            with self.subTest(direction=direction):
                with self.assertRaisesRegex(ValueError, "Rounded risk and reward"):
                    calculate_atr_based_levels(entry, 4e-9, direction, "1h")

    def test_small_valid_prices_remain_distinct(self):
        for direction in ("BUY", "SELL"):
            with self.subTest(direction=direction):
                levels = calculate_atr_based_levels(0.000012, 0.000001, direction, "1h")
                self.assertEqual(len({levels["stop_loss"], 0.000012, levels["target_price"]}), 3)
                self.assertTrue(all(math.isfinite(value) and value > 0 for value in levels.values()))

    def test_risk_and_reward_match_published_rounded_levels(self):
        levels = calculate_atr_based_levels(1.000000004, 0.000000011, "BUY", "15m")
        self.assertEqual(levels["risk_amount"], round(abs(1.000000004 - levels["stop_loss"]), 8))
        self.assertEqual(levels["reward_amount"], round(abs(levels["target_price"] - 1.000000004), 8))
        self.assertEqual(levels["risk_reward"], round(levels["reward_amount"] / levels["risk_amount"], 2))


class SignalGenerationTests(unittest.TestCase):
    @staticmethod
    def frame(direction="BUY", atr=0.01):
        buy = direction == "BUY"
        row = dict(close=1.0, adx=55.0, plus_di=30.0 if buy else 10.0,
                   minus_di=10.0 if buy else 30.0, roc=6.0 if buy else -6.0,
                   ema20=0.9 if buy else 1.1, ema50=0.8 if buy else 1.2,
                   ema200=0.7 if buy else 1.3, rsi=50.0, volume=100.0,
                   atr=atr, close_time=pd.Timestamp("2026-11-30", tz="UTC"),
                   macd=2.0 if buy else -2.0, macd_signal=1.0 if buy else -1.0)
        frame = pd.DataFrame([row.copy() for _ in range(20)])
        frame.loc[19, "volume"] = 200.0
        return frame

    def test_valid_buy_and_sell_still_generate(self):
        for direction in ("BUY", "SELL"):
            with self.subTest(direction=direction):
                signal = generate_signal(self.frame(direction), "TESTUSDT", "1d")
                self.assertIsNotNone(signal)
                self.assertEqual(signal["direction"], direction)
                self.assertEqual(signal["strength"], 95)

    def test_invalid_levels_never_become_signals(self):
        for direction in ("BUY", "SELL"):
            for atr in (0, -0.1, math.inf, math.nan, 1e-10, 1.0):
                with self.subTest(direction=direction, atr=atr):
                    self.assertIsNone(generate_signal(self.frame(direction, atr), "TESTUSDT", "1d"))

    def test_negative_sell_target_is_not_published(self):
        self.assertIsNone(generate_signal(self.frame("SELL", 0.3), "TESTUSDT", "1d"))

    def test_invalid_entry_price_is_not_published(self):
        for direction, entry in (("BUY", math.inf), ("BUY", math.nan),
                                 ("SELL", -math.inf), ("SELL", -1.0), ("SELL", 0.0)):
            with self.subTest(direction=direction, entry=entry):
                frame = self.frame(direction)
                frame.loc[19, "close"] = entry
                self.assertIsNone(generate_signal(frame, "TESTUSDT", "1d"))


if __name__ == "__main__":
    unittest.main()
