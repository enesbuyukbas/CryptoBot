import copy
from datetime import date,datetime,timedelta,timezone
import unittest
import pandas as pd
from bist_reference import completed_sessions
from bist_market_filter_study import index_states
from bist_daily_strategy_study import filter_flags,simulate


class MarketFilterStudyTests(unittest.TestCase):
    now=datetime(2026,5,1,20,tzinfo=timezone.utc)

    def payload(self):
        days=list(completed_sessions(date(2026,1,1),date(2026,5,1),as_of=self.now,publication_delay=timedelta(minutes=15)))
        source={'meta':dict(symbol='XU100.IS',currency='TRY',instrumentType='INDEX',dataGranularity='1d',exchangeTimezoneName='Europe/Istanbul'),
            'timestamp':[int(datetime(d.year,d.month,d.day,7,tzinfo=timezone.utc).timestamp()) for d in days],
            'indicators':{'quote':[{'close':[100.+i for i in range(len(days))]}]}}
        return {'chart':{'result':[source]}},days

    def test_warmup_boundary_and_strict_equality(self):
        p,days=self.payload(); states,_=index_states(p,self.now)
        self.assertIsNone(states[str(days[48])])
        self.assertTrue(states[str(days[49])])
        p['chart']['result'][0]['indicators']['quote'][0]['close']=[100.]*len(days)
        states,_=index_states(p,self.now)
        self.assertFalse(states[str(days[49])])

    def test_future_changes_cannot_change_past_states(self):
        p,days=self.payload(); expected,_=index_states(p,self.now)
        p['chart']['result'][0]['indicators']['quote'][0]['close'][60:]=[99999.]*(len(days)-60)
        actual,_=index_states(p,self.now)
        self.assertEqual({str(d):expected[str(d)] for d in days[:60]},
                         {str(d):actual[str(d)] for d in days[:60]})

    def test_invalid_and_missing_sessions_never_forward_fill(self):
        p,days=self.payload(); source=p['chart']['result'][0]
        source['indicators']['quote'][0]['close'][55]=None
        source['timestamp'].pop(56); source['indicators']['quote'][0]['close'].pop(56)
        states,_=index_states(p,self.now)
        self.assertIsNone(states[str(days[55])]); self.assertIsNone(states[str(days[56])])
        self.assertTrue(states[str(days[57])])

    def test_unfinished_session_excluded(self):
        p,days=self.payload(); last=days[-1]
        states,_=index_states(p,datetime(last.year,last.month,last.day,12,tzinfo=timezone.utc))
        self.assertNotIn(str(last),states)

    def test_wrong_identity_rejected(self):
        p,_=self.payload(); p['chart']['result'][0]['meta']['symbol']='BIMAS.IS'
        with self.assertRaises(ValueError): index_states(p,self.now)

    def test_filter_is_exact_date_only_and_does_not_mutate_inputs(self):
        f=pd.DataFrame({'session_date':['2026-01-01','2026-01-02','2026-01-03']})
        flags=[True,True,True]; states={'2026-01-01':True,'2026-01-02':False}
        before=copy.deepcopy(states)
        actual,counts=filter_flags(f,flags,states)
        self.assertEqual(actual,[True,False,False])
        self.assertEqual(counts,dict(allowed=1,blocked=1,unknown=1))
        self.assertEqual(flags,[True]*3); self.assertEqual(states,before)

    def test_index_turning_negative_does_not_force_exit(self):
        frame=pd.DataFrame([dict(open=100.,high=101.,low=99.,close=100.,volume=100.,atr=2.,
            session_date=str(date(2026,1,1)+timedelta(days=i))) for i in range(4)])
        frame.loc[3,'high']=111
        flags,_=filter_flags(frame,[True]*4,{frame.loc[0,'session_date']:True})
        trades,_=simulate(frame,flags,0,0)
        self.assertEqual(len(trades),1)
        self.assertEqual(trades[0]['reason'],'target')
        self.assertEqual(trades[0]['exitDate'],frame.loc[3,'session_date'])


if __name__=='__main__': unittest.main()
