import sys
from pathlib import Path
import unittest
from unittest.mock import patch
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bist_daily_strategy_study import candidates, exit_trigger, simulate, metrics, features


class DailyStrategyStudyTests(unittest.TestCase):
    def frame(self, n=5):
        return pd.DataFrame([dict(open=100.,high=101.,low=99.,close=100.,volume=100.,atr=2.,
            session_date=pd.Timestamp('2026-10-01')+pd.Timedelta(days=i)) for i in range(n)])

    def test_next_session_entry_and_open_tail_not_counted_as_win(self):
        frame=self.frame()
        frame.loc[0,'high']=200
        trades,counts=simulate(frame,[True,False,False,False,True],0,0)
        self.assertEqual(trades,[])
        self.assertEqual(counts['entered'],1)
        self.assertEqual(counts['open_at_end'],1)

    def test_gap_stop_and_ambiguous_bar_are_conservative(self):
        row=dict(open=90,high=115,low=85,close=100,volume=100)
        self.assertEqual(exit_trigger(row,95,110,1),(90.,'gap_stop'))
        row['open']=100
        self.assertEqual(exit_trigger(row,95,110,1),(95,'ambiguous_stop_first'))
        row['volume']=0
        self.assertIsNone(exit_trigger(row,95,110,25))

    def test_entry_gap_is_cancelled_and_not_filled_later(self):
        frame=self.frame(); frame.loc[1,'open']=105
        trades,counts=simulate(frame,[True,False,False,False,False],0,0)
        self.assertEqual(trades,[])
        self.assertEqual(counts['cancelled_entry'],1)
        self.assertNotIn('entered',counts)

    def test_costs_and_nonoverlapping_positions(self):
        frame=self.frame(); frame.loc[2,'high']=112
        flags=[True,True,False,False,False]
        cheap,counts=simulate(frame,flags,0,5)
        expensive,_=simulate(frame,flags,0,30)
        self.assertEqual(counts['entered'],1)
        self.assertEqual(len(cheap),1)
        self.assertLess(expensive[0]['netPercent'],cheap[0]['netPercent'])
        self.assertEqual(cheap[0]['entryDate'],str(frame.loc[1,'session_date']))

    def test_twenty_session_exit(self):
        frame=self.frame(22)
        trades,counts=simulate(frame,[True]+[False]*21,0,0)
        self.assertEqual(trades[0]['heldSessions'],20)
        self.assertEqual(trades[0]['reason'],'time')
        self.assertLess(trades[0]['netPercent'],0)

    def test_prior_windows_exclude_current_and_future_bar(self):
        frame=self.frame(30)
        frame.loc[20,'high']=999
        frame.loc[20,'volume']=999
        with patch('bist_daily_strategy_study.observed_indicators',side_effect=lambda f:f.copy()):
            full=features(frame)
            prefix=features(frame.iloc[:21])
        self.assertEqual(full.loc[20,'prior_high20'],101)
        self.assertEqual(full.loc[20,'prior_volume20'],100)
        pd.testing.assert_frame_equal(full.iloc[:21],prefix)

    def test_strategy_rules_and_baseline_short_exclusion(self):
        frame=self.frame(2)
        for key,value in dict(ema20=100,ema50=98,ema200=90,rsi=55,adx=25,
                              prior_high20=101,prior_volume20=100).items(): frame[key]=value
        frame.loc[1,['close','high','volume']]=[102,103,150]
        with patch('bist_daily_strategy_study.generate_signal',return_value={'direction':'SELL'}):
            flags,diagnostic=candidates(frame,1,'TEST')
        self.assertEqual(flags,dict(baseline=False,pullback=True,breakout=True))
        self.assertTrue(diagnostic['baselineSell'])
        frame.loc[1,'close']=101
        with patch('bist_daily_strategy_study.generate_signal',return_value=None):
            flags,_=candidates(frame,1,'TEST')
        self.assertFalse(flags['breakout'])
        self.assertFalse(flags['pullback'])

    def test_empty_metrics_are_unknown_not_zero_success(self):
        self.assertEqual(metrics([])['closedTrades'],0)
        self.assertIsNone(metrics([])['positivePercent'])


if __name__=='__main__': unittest.main()
