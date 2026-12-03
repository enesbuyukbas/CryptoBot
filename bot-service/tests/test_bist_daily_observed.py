import copy
import unittest
from datetime import date, timedelta
from unittest.mock import patch
import pandas as pd
from test_bist_coverage import fixture, AS_OF
from test_bist_analysis import SETTINGS
from bist_analysis import analyze_bist
from bist_daily_observed import prepare_observed_history, observed_indicators
from bist_daily_strategy_study import simulate
from indicator_policy import MIN_HISTORY_BARS
from indicators import add_indicators
from bist_dashboard import build_snapshot


class ObservedDailyTests(unittest.TestCase):
    def prepare(self,p):
        return prepare_observed_history(p,'BIMAS',start=date(2023,1,1),end=date(2026,12,3),
            as_of=AS_OF,publication_delay=timedelta(minutes=15))

    def shortened(self,n):
        p=fixture(); s=p['chart']['result'][0]
        s['timestamp']=s['timestamp'][-n:]
        s['indicators']['quote'][0]={k:v[-n:] for k,v in s['indicators']['quote'][0].items()}
        s['indicators']['adjclose'][0]['adjclose']=s['indicators']['adjclose'][0]['adjclose'][-n:]
        return p

    def test_short_history_retains_available_analysis(self):
        for n,available in ((50,False),(199,False),(200,True),(260,True)):
            p=self.shortened(n)
            result=analyze_bist(p,'BIMAS','1d',**SETTINGS)
            self.assertEqual(result['history']['bars'],n)
            self.assertEqual(result['history']['signalEvaluationAvailable'],available)
            self.assertIsNotNone(result['indicators']['ema20'])
            self.assertEqual(result['indicators']['ema200'] is not None,available)
            if not available: self.assertEqual(result['decision'],'partial')
        self.assertEqual(MIN_HISTORY_BARS['1d'],750)

    def test_multiple_missing_or_invalid_rows_do_not_reject_stock(self):
        p=fixture(); s=p['chart']['result'][0]; q=s['indicators']['quote'][0]
        q['close'][20]=None; q['low'][30]=-1
        missing=s['timestamp'].pop(40)
        for values in q.values(): values.pop(40)
        s['indicators']['adjclose'][0]['adjclose'].pop(40)
        original=copy.deepcopy(p)
        frame=self.prepare(p)
        self.assertEqual(len(frame),len(s['timestamp'])-2)
        self.assertEqual(len(frame.attrs['missing_sessions']),3)
        self.assertFalse(frame['synthetic'].any())
        self.assertEqual(p,original)
        self.assertNotIn(missing,[int(t.timestamp()) for t in frame['close_time']])

    def test_missing_latest_session_never_publishes_old_signal(self):
        p=fixture(); p['chart']['result'][0]['indicators']['quote'][0]['close'][-1]=None
        with patch('bist_analysis.generate_signal') as generate:
            result=analyze_bist(p,'BIMAS','1d',**SETTINGS)
        generate.assert_not_called()
        self.assertEqual(result['decision'],'partial')
        self.assertFalse(result['history']['latestSessionObserved'])

    def test_partial_analysis_is_not_exported_as_no_signal(self):
        result=analyze_bist(self.shortened(50),'BIMAS','1d',**SETTINGS)
        snapshot=build_snapshot([dict(status='partial',observation=result)],generated_at=SETTINGS['as_of'])
        row=snapshot['rows'][0]
        self.assertEqual(row['analysisStatus'],'partial')
        self.assertEqual(snapshot['summary']['1d']['no_signal'],0)
        self.assertIn('ema20',row['availableIndicators'])
        self.assertNotIn('ema200',row['availableIndicators'])

    def test_indicator_prefix_is_causal(self):
        frame=self.prepare(fixture())
        full=observed_indicators(frame)
        prefix=observed_indicators(frame.iloc[:250])
        pd.testing.assert_frame_equal(full.iloc[:250],prefix)

    def test_full_clean_history_matches_existing_indicator_math(self):
        frame=self.prepare(fixture())
        observed=observed_indicators(frame)
        existing=add_indicators(frame,'1d')
        columns=['ema20','ema50','ema200','rsi','roc','atr','adx','plus_di','minus_di','macd','macd_signal','macd_hist']
        pd.testing.assert_frame_equal(observed[columns],existing[columns])

    def test_no_outcome_inference_across_missing_session(self):
        frame=pd.DataFrame([dict(open=100.,high=101.,low=99.,close=100.,volume=100.,atr=2.,
            session_date=date(2026,11,2)+timedelta(days=i),session_ordinal=ordinal)
            for i,ordinal in enumerate((0,1,3,4))])
        frame.loc[2,'low']=80
        trades,counts=simulate(frame,[True,False,False,False],0,5)
        self.assertEqual(trades,[])
        self.assertEqual(counts['unresolved_gap_positions'],1)


if __name__=='__main__': unittest.main()
