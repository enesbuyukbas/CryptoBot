from datetime import datetime, timedelta
import unittest
import pandas as pd

from bist_reference import ISTANBUL
from bist_method_outcomes import simulate_candidates


def bars(day=2):
    start=datetime(2026,12,day,10,tzinfo=ISTANBUL)
    return pd.DataFrame([dict(source_start=start+timedelta(minutes=15*i),
        close_time=start+timedelta(minutes=15*(i+1)),open=100.,high=100.5,low=99.5,
        close=100.,volume=100.) for i in range(32)])


def candidate(day=2,hour=11,**changes):
    return dict(signalAt=datetime(2026,12,day,hour,30,tzinfo=ISTANBUL).isoformat(),
        referencePrice=100.,atr=2.,stopLoss=98.,targetPrice=103.) | changes


class MethodOutcomeTests(unittest.TestCase):
    def test_delayed_entry_ignores_prepublication_target(self):
        frame=bars();frame.loc[6,'high']=110.
        records,counts=simulate_candidates(frame,[candidate()],'intraday',0)
        self.assertEqual(counts['closed'],1)
        self.assertEqual(records[0]['entryAt'],frame.iloc[7]['source_start'].isoformat())
        self.assertEqual(records[0]['reason'],'time_exit')

    def test_levels_stay_at_signal_values_when_entry_price_moves(self):
        frame=bars();frame.loc[7,['open','high','low']]=[101.,103.2,100.]
        record=simulate_candidates(frame,[candidate()],'intraday',0)[0][0]
        self.assertEqual(record['entryPrice'],101.)
        self.assertEqual(record['exitPrice'],103.)
        self.assertEqual(record['reason'],'target')
        self.assertEqual(record['stopLoss'],98.)

    def test_stop_first_and_open_gap_execution(self):
        frame=bars();frame.loc[7,['high','low']]=[104.,97.]
        record=simulate_candidates(frame,[candidate()],'intraday',0)[0][0]
        self.assertEqual(record['reason'],'ambiguous_stop_first')
        self.assertEqual(record['exitPrice'],98.)
        frame=bars();frame.loc[8,['open','low']]=[97.,96.]
        record=simulate_candidates(frame,[candidate()],'intraday',0)[0][0]
        self.assertEqual(record['reason'],'gap_stop')
        self.assertEqual(record['exitPrice'],97.)

    def test_deadline_open_precedes_final_bar_range(self):
        frame=bars();frame.loc[31,['high','low']]=[110.,90.]
        record=simulate_candidates(frame,[candidate()],'intraday',0)[0][0]
        self.assertEqual(record['reason'],'time_exit')
        self.assertEqual(record['exitPrice'],100.)

    def test_three_session_position_is_censored_at_first_missing_auction(self):
        records,counts=simulate_candidates(bars(),[candidate()],'short_swing',0)
        self.assertEqual(counts['unresolved_auction'],1)
        self.assertEqual(records[0]['status'],'unresolved')
        self.assertIsNone(records[0]['netPercent'])
        self.assertNotIn('closed',counts)

    def test_unresolved_holding_blocks_following_candidate_until_deadline(self):
        frame=pd.concat([bars(),bars(3)],ignore_index=True)
        records,counts=simulate_candidates(frame,[candidate(),candidate(day=3)],'short_swing',0)
        self.assertEqual(len(records),1)
        self.assertEqual(counts['overlap_skipped'],1)

    def test_missing_and_zero_volume_are_not_fabricated_outcomes(self):
        frame=bars().drop(index=8)
        records,counts=simulate_candidates(frame,[candidate()],'intraday',0)
        self.assertEqual(counts['unresolved_missing_bar'],1)
        self.assertIsNone(records[0]['netPercent'])
        frame=bars();frame.loc[7,'volume']=0.
        records,counts=simulate_candidates(frame,[candidate()],'intraday',0)
        self.assertEqual(counts['entered'],1)
        self.assertEqual(counts['unresolved_liquidity'],1)

    def test_unobserved_entry_reserves_slot_and_late_signal_is_not_shifted(self):
        frame=bars().drop(index=7)
        records,counts=simulate_candidates(frame,[candidate(),candidate(hour=12)],'intraday',0)
        self.assertEqual(counts['unresolved_entry'],1)
        self.assertEqual(counts['overlap_skipped'],1)
        self.assertIsNone(records[0]['entryPrice'])
        records,counts=simulate_candidates(bars(),[candidate(hour=17)],'short_swing',0)
        self.assertEqual(counts['too_late'],1)
        self.assertEqual(records,[])

    def test_commission_and_both_sides_of_slippage_are_charged(self):
        record=simulate_candidates(bars(),[candidate()],'intraday',5)[0][0]
        expected=100*((100*.9995*.999)/(100*1.0005*1.001)-1)
        self.assertAlmostEqual(record['netPercent'],expected)

    def test_entry_gap_is_cancelled_without_moving_stop_or_target(self):
        frame=bars();frame.loc[7,'open']=102.5
        records,counts=simulate_candidates(frame,[candidate()],'intraday',0)
        self.assertEqual(counts['entry_cancelled'],1)
        self.assertEqual(records,[])


if __name__=='__main__': unittest.main()
