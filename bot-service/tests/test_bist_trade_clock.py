import unittest
from datetime import datetime,date,timedelta
from bist_reference import ISTANBUL, HALF
from bist_trade_clock import plan_trade,context_as_of,execution_coverage,liquidation_time


class TradeClockTests(unittest.TestCase):
    def stamp(self,day=3,hour=10,minute=15):
        return datetime(2026,12,day,hour,minute,tzinfo=ISTANBUL)

    def test_delay_prevents_retroactive_close_entry(self):
        p=plan_trade(self.stamp(),'intraday')
        self.assertEqual(p['entryNotBefore'],self.stamp(minute=30))
        self.assertEqual(p['exitAt'],self.stamp(hour=17,minute=45))
        self.assertFalse(p['executablePriceVerified'])

    def test_fractional_delay_rounds_up_not_back(self):
        p=plan_trade(self.stamp(),'intraday',timedelta(minutes=16))
        self.assertEqual(p['entryNotBefore'],self.stamp(minute=45))

    def test_late_signal_does_not_roll_to_next_day(self):
        for profile in ('intraday','short_swing'):
            self.assertEqual(plan_trade(self.stamp(hour=17,minute=30),profile)['status'],'too_late')

    def test_three_sessions_include_entry_day_skip_weekend(self):
        p=plan_trade(self.stamp(day=4),'short_swing')
        self.assertEqual(p['holdingSessions'],[date(2026,12,4),date(2026,12,7),date(2026,12,8)])
        self.assertEqual(p['exitAt'],self.stamp(day=8,hour=17,minute=45))

    def test_half_day_has_earlier_exit(self):
        day=next(d for d in HALF if d.year==2026)
        self.assertEqual(liquidation_time(day).hour,12)
        self.assertEqual(liquidation_time(day).minute,15)

    def test_context_must_be_closed_and_available(self):
        rows=[{'close_time':self.stamp(hour=9,minute=30),'id':'old'},
              {'close_time':self.stamp(hour=10,minute=30),'id':'new'}]
        self.assertEqual(context_as_of(rows,self.stamp(hour=10,minute=30))['id'],'old')
        self.assertEqual(context_as_of(rows,self.stamp(hour=10,minute=45))['id'],'new')

    def test_missing_bar_and_overnight_not_claimed_verified(self):
        for profile in ('intraday','short_swing'):
            p=plan_trade(self.stamp(),profile)
            starts=[]
            for day in p['holdingSessions']:
                cursor=datetime.combine(day,datetime.min.time(),ISTANBUL).replace(hour=10)
                while cursor<=liquidation_time(day):
                    starts.append(cursor); cursor+=timedelta(minutes=15)
            audit=execution_coverage(p,starts)
            self.assertEqual(audit['status'],'interior_model_ready' if profile=='intraday' else 'auction_evidence_required')
            self.assertFalse(audit['verifiedOutcome'])
            starts.remove(p['entryNotBefore'])
            self.assertEqual(execution_coverage(p,starts)['status'],'missing_interior_bars')

    def test_invalid_clock_and_profile(self):
        with self.assertRaises(ValueError):plan_trade(datetime(2026,12,3),'intraday')
        with self.assertRaises(ValueError):plan_trade(self.stamp(),'monthly')
        with self.assertRaises(ValueError):plan_trade(self.stamp(),'intraday',timedelta(minutes=-1))


if __name__=='__main__':unittest.main()
