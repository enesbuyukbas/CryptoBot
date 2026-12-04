from datetime import date, timedelta
import unittest
import pandas as pd

from bist_intraday_history import _grid
from bist_pullback import evaluate_pullback
from signals import calculate_atr_based_levels


def fixture():
    grid={}; day=date(2026,10,1)
    while day<=date(2026,12,3):
        grid.update(_grid(day,'1h')); day+=timedelta(days=1)
    frame=pd.DataFrame([dict(source_start=start,close_time=end,open=101.8,high=102.5,
        low=101.,close=102.,volume=100.,ema20=100.,ema50=98.,ema200=95.,atr=2.,adx=25.,rsi=50.)
        for start,end in list(grid.items())[-220:]])
    frame.loc[len(frame)-2,['open','high','low','close']]=[101.,101.,99.5,100.]
    frame.loc[len(frame)-1,['open','low','ema20']]=[100.5,100.,100.5]
    return frame


class PullbackTests(unittest.TestCase):
    def evaluate(self,frame,**changes):
        return evaluate_pullback(frame,'THYAO',as_of=frame.iloc[-1]['close_time']+timedelta(minutes=15),**changes)

    def test_recovery_produces_candidate_with_exact_shared_hourly_risk(self):
        frame=fixture(); result=self.evaluate(frame)
        self.assertEqual(result['decision'],'signal')
        self.assertEqual(result['candidate']['direction'],'BUY')
        self.assertIsNone(result['candidate']['strength'])
        self.assertFalse(result['publishable'])
        levels=calculate_atr_based_levels(102.,2.,'BUY','1h')
        self.assertEqual(result['candidate']['levels']['stopLoss'],levels['stop_loss'])
        self.assertEqual(result['candidate']['levels']['targetPrice'],levels['target_price'])
        self.assertEqual(result['candidate']['levels']['riskReward'],levels['risk_reward'])

    def test_each_condition_is_a_real_gate(self):
        for check,offset,key,value in [('trend',1,'ema50',103.),('pullback',2,'ema20',90.),
            ('recovery',2,'high',103.),('adx',1,'adx',19.),('rsi',1,'rsi',66.),('volume',1,'volume',99.)]:
            with self.subTest(check=check):
                frame=fixture(); frame.loc[len(frame)-offset,key]=value
                result=self.evaluate(frame)
                self.assertEqual(result['decision'],'no_signal')
                self.assertFalse(result['checks'][check])
                self.assertIsNone(result['candidate'])

    def test_touching_ema_without_a_prior_decline_is_not_pullback(self):
        frame=fixture(); frame.loc[len(frame)-3,['low','close']]=[98.,99.]
        self.assertFalse(self.evaluate(frame)['checks']['pullback'])

    def test_rsi_boundaries_and_volume_mean_excludes_signal_bar(self):
        for rsi in (40.,65.):
            frame=fixture(); frame.loc[len(frame)-1,['rsi','volume']]=[rsi,1000.]
            result=self.evaluate(frame)
            self.assertEqual(result['decision'],'signal')
            self.assertEqual(result['evidence']['priorVolumeMean20'],100.)
            self.assertEqual(result['evidence']['volumeRatio'],10.)

    def test_unpublished_future_bar_is_not_an_entry(self):
        frame=fixture(); ready=frame.iloc[-1]['close_time']+timedelta(minutes=15)
        result=evaluate_pullback(frame,'THYAO',as_of=ready-timedelta(seconds=1))
        self.assertEqual(result['decision'],'unavailable')
        self.assertEqual(result['unavailableReason'],'awaiting_publication')
        self.assertIsNone(result['candidate'])

    def test_missing_hour_cannot_be_disguised_as_adjacent_recovery(self):
        frame=fixture().drop(index=218).reset_index(drop=True)
        result=self.evaluate(frame)
        self.assertEqual(result['unavailableReason'],'missing_recent_hourly_bar')
        self.assertIsNone(result['candidate'])

    def test_short_history_or_nan_indicators_are_unavailable_not_no_signal(self):
        frame=fixture()
        self.assertEqual(self.evaluate(frame.tail(199))['unavailableReason'],'indicator_history_insufficient')
        frame.loc[len(frame)-1,'ema200']=float('nan')
        result=self.evaluate(frame)
        self.assertEqual(result['decision'],'unavailable')
        self.assertEqual(result['unavailableReason'],'indicator_unavailable')

    def test_zero_volume_and_invalid_risk_are_not_candidates(self):
        frame=fixture();frame['volume']=0.
        self.assertEqual(self.evaluate(frame)['decision'],'no_signal')
        frame=fixture();frame.loc[len(frame)-1,'atr']=1000.
        self.assertEqual(self.evaluate(frame)['unavailableReason'],'invalid_risk_levels')

    def test_snapshot_does_not_mutate_input_or_follow_future_edits(self):
        frame=fixture(); original=frame.copy(deep=True)
        result=self.evaluate(frame)
        pd.testing.assert_frame_equal(frame,original)
        frame.loc[len(frame)-1,'close']=200.
        self.assertEqual(result['evidence']['referencePrice'],102.)


if __name__=='__main__':unittest.main()
