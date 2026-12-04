import unittest
from datetime import datetime, timedelta
import pandas as pd

from bist_reference import ISTANBUL
from bist_intraday_trade_study import simulate_intraday, retest_flags


def bars(day=3):
    start = datetime(2026, 12, day, 10, tzinfo=ISTANBUL)
    return pd.DataFrame([
        dict(source_start=start+timedelta(minutes=15*i),
             close_time=start+timedelta(minutes=15*(i+1)),
             open=100., high=100.5, low=99.5, close=100., volume=100.,
             atr=1., ema50=99., ema200=98., priorHigh=100.)
        for i in range(32)])


class IntradayTradesTest(unittest.TestCase):
    def test_delay_skips_unavailable_bar_range_and_exits_same_day(self):
        frame=bars(); frame.loc[1, 'high']=110
        flags=[True]+[False]*31
        trades, counts=simulate_intraday(frame, flags, 0)
        self.assertEqual(counts['entered'], 1)
        self.assertEqual(trades[0]['entryAt'], frame.iloc[2].source_start.isoformat())
        self.assertEqual(trades[0]['reason'], 'session_exit')
        self.assertEqual(trades[0]['exitBarStart'], frame.iloc[31].source_start.isoformat())
        self.assertAlmostEqual(trades[0]['netPercent'], 100*(.999/1.001-1))

    def test_deadline_open_precedes_final_bar_stop_and_target(self):
        frame=bars(); frame.loc[31, ['high','low']]=[110,90]
        trades,_=simulate_intraday(frame, [True]+[False]*31, 0)
        self.assertEqual(trades[0]['reason'], 'session_exit')
        self.assertEqual(trades[0]['exitPrice'], 100)

    def test_ambiguous_entry_bar_uses_stop_first(self):
        frame=bars(); frame.loc[2, ['high','low']]=[110,90]
        trades,_=simulate_intraday(frame, [True]+[False]*31, 0)
        self.assertEqual(trades[0]['reason'], 'ambiguous_stop_first')
        self.assertEqual(trades[0]['exitPrice'], 98.5)

    def test_missing_interior_bar_is_unresolved_not_return(self):
        frame=bars().drop(index=3).reset_index(drop=True)
        trades,counts=simulate_intraday(frame, [True]+[False]*30, 0)
        self.assertEqual(trades, [])
        self.assertEqual(counts['unresolved_gap'], 1)

    def test_late_signal_cannot_carry_into_tomorrow(self):
        frame=bars(); flags=[False]*32; flags[29]=True
        trades,counts=simulate_intraday(frame, flags, 0)
        self.assertEqual(trades, [])
        self.assertEqual(counts['too_late'], 1)

    def test_gap_entry_cancel_and_one_position(self):
        frame=bars(); frame.loc[2, 'open']=102
        _,counts=simulate_intraday(frame, [True]+[False]*31, 0)
        self.assertEqual(counts['entry_cancelled'], 1)
        _,counts=simulate_intraday(bars(), [True,True]+[False]*30, 0)
        self.assertEqual(counts['entered'], 1)
        self.assertEqual(counts['already_open'], 1)

    def test_slippage_reduces_flat_trade_result(self):
        flags=[True]+[False]*31
        low,_=simulate_intraday(bars(), flags, 5)
        high,_=simulate_intraday(bars(), flags, 30)
        self.assertLess(high[0]['netPercent'], low[0]['netPercent'])

    def test_entry_bar_liquidity_is_unresolved_not_known_at_entry(self):
        frame=bars(); frame.loc[2, 'volume']=0
        trades,counts=simulate_intraday(frame, [True]+[False]*31, 0)
        self.assertEqual(trades, [])
        self.assertEqual(counts['entered'], 1)
        self.assertEqual(counts['unresolved_liquidity'], 1)
        self.assertEqual(counts.get('entry_cancelled', 0), 0)

    def test_retest_requires_later_recovery_and_no_future_changes(self):
        frame=bars(); frame.loc[1, ['open','close']]=[99.8,100.2]
        flags,counts=retest_flags(frame, [True]+[False]*31, [True]*32)
        self.assertFalse(flags[0]); self.assertTrue(flags[1])
        prefix,_=retest_flags(frame.iloc[:2], [True,False], [True]*2)
        self.assertEqual(flags[:2], prefix)
        self.assertEqual(counts['confirmed'], 1)

    def test_retest_expires_after_five_bars(self):
        frame=bars(); frame.loc[6, ['open','close']]=[99.8,100.2]
        flags,counts=retest_flags(frame, [True]+[False]*31, [True]*32)
        self.assertFalse(any(flags)); self.assertEqual(counts['expired'], 1)

    def test_retest_never_crosses_session(self):
        frame=pd.concat([bars(2).tail(1),bars(3).head(1)],ignore_index=True)
        frame.loc[1, ['open','close']]=[99.8,100.2]
        flags,counts=retest_flags(frame, [True,False], [True,True])
        self.assertFalse(any(flags))
        self.assertEqual(counts['session_or_gap_cancel'], 1)


if __name__=='__main__':
    unittest.main()
