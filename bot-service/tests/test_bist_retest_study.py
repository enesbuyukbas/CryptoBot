import unittest
import pandas as pd
from bist_retest_study import retest_flags
from bist_daily_strategy_study import simulate


class RetestTests(unittest.TestCase):
    def frame(self,n=8):
        return pd.DataFrame([dict(session_ordinal=i,session_date=f'2026-11-{i+2:02d}',
            open=103.,high=105.,low=102.,close=104.,atr=2.,prior_high20=100.,
            ema50=99.,ema200=95.,volume=100.) for i in range(n)])

    def test_touch_and_recovery_not_on_breakout_day(self):
        f=self.frame(); f.loc[0,'low']=100
        f.loc[1,['open','low','close']]=[100.,99.8,101.]
        flags,counts,confirmed=retest_flags(f,[True]+[False]*7)
        self.assertFalse(flags[0]); self.assertTrue(flags[1])
        self.assertEqual(counts['confirmed'],1)
        self.assertEqual(confirmed[0]['waitSessions'],1)
        # Confirmation close is not an entry fill.
        f.loc[2,['open','high','low','close']]=[101.,102.,100.,101.]
        trades,counts=simulate(f,flags,0,0)
        self.assertEqual(counts['entered'],1)

    def test_touch_then_later_recovery(self):
        f=self.frame(); f.loc[1,['open','low','close']]=[101.,99.8,100.]
        flags,_,confirmed=retest_flags(f,[True]+[False]*7)
        self.assertFalse(flags[1]); self.assertTrue(flags[2])
        self.assertEqual(confirmed[0]['level'],100.)

    def test_close_below_invalidation_cancels_even_if_it_touches(self):
        f=self.frame(); f.loc[1,['low','close']]=[98.,98.5]
        f.loc[2,'low']=100
        flags,counts,_=retest_flags(f,[True]+[False]*7)
        self.assertFalse(any(flags)); self.assertEqual(counts['invalidated'],1)

    def test_five_session_boundary(self):
        for touch_day,allowed in ((5,True),(6,False)):
            f=self.frame(); f.loc[touch_day,['open','low','close']]=[100.,100.,101.]
            flags,counts,_=retest_flags(f,[True]+[False]*7)
            self.assertEqual(any(flags),allowed)

    def test_gap_cancels_pending_not_bridged_by_observations(self):
        f=self.frame(); f.loc[1:,'session_ordinal']+=1
        f.loc[1,['open','low','close']]=[100.,100.,101.]
        flags,counts,_=retest_flags(f,[True]+[False]*7)
        self.assertFalse(any(flags)); self.assertEqual(counts['missing_session'],1)

    def test_new_breakouts_do_not_move_frozen_level(self):
        f=self.frame(); f.loc[1:,'prior_high20']=110
        f.loc[2,['open','low','close']]=[100.,100.,101.]
        flags,counts,confirmed=retest_flags(f,[True,True]+[False]*6)
        self.assertEqual(counts['started'],1)
        self.assertEqual(confirmed[0]['level'],100.)
        self.assertTrue(flags[2])

    def test_future_changes_do_not_repaint_prior_confirmations(self):
        f=self.frame(); f.loc[2,['open','low','close']]=[100.,100.,101.]
        flags=[True]+[False]*7
        before=retest_flags(f,flags)[0]
        f.loc[4:,'close']=1.
        after=retest_flags(f,flags)[0]
        self.assertEqual(before[:4],after[:4])
        self.assertEqual(before[:4],retest_flags(f.iloc[:4],flags[:4])[0])

    def test_no_touch_or_lost_trend_does_not_confirm(self):
        f=self.frame()
        self.assertFalse(any(retest_flags(f,[True]+[False]*7)[0]))
        f.loc[1,['low','ema200']]=[100.,110.]
        self.assertFalse(retest_flags(f,[True]+[False]*7)[0][1])


if __name__=='__main__':unittest.main()
