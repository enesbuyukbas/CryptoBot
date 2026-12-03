import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import requests
from bist_source_cache import fetch_cached, merge_payload, closed_at
from test_bist_coverage import fixture

NOW = datetime(2026, 12, 4, tzinfo=timezone.utc)


def tail(payload, count=5):
    p=copy.deepcopy(payload); s=p['chart']['result'][0]
    s['timestamp']=s['timestamp'][-count:]
    for q in (s['indicators']['quote'][0], s['indicators']['adjclose'][0]):
        for k in q: q[k]=q[k][-count:]
    return p


class BistSourceCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.directory=Path(self.temp.name)
        self.original=fixture()

    def tearDown(self): self.temp.cleanup()

    def fetch(self, p, now=NOW):
        request=Mock(return_value=p)
        result=fetch_cached(self.directory,'BIMAS','1d',now=now,request=request)
        return result,request

    def test_initial_full_then_overlap_preserves_old_rows(self):
        self.fetch(self.original)
        result,request=self.fetch(tail(self.original),NOW+timedelta(hours=1))
        self.assertIn('period1',request.call_args.args[2])
        self.assertEqual(result['chart']['result'][0]['timestamp'],self.original['chart']['result'][0]['timestamp'])

    def test_five_year_source_can_precede_reviewed_analysis_calendar(self):
        self.assertIsNone(closed_at(int(datetime(2022,12,2,tzinfo=timezone.utc).timestamp()),'1d'))
        with self.assertRaises(ValueError):
            closed_at(int(datetime(2027,1,4,tzinfo=timezone.utc).timestamp()),'1d')

    def test_null_response_preserves_observed_whole_closed_row(self):
        self.fetch(self.original)
        latest=tail(self.original); s=latest['chart']['result'][0]
        s['indicators']['quote'][0]['close'][-1]=None
        s['indicators']['adjclose'][0]['adjclose'][-1]=None
        result,_=self.fetch(latest,NOW+timedelta(hours=1))
        self.assertEqual(result['chart']['result'][0]['indicators'],self.original['chart']['result'][0]['indicators'])
        saved=json.loads((self.directory/'BIMAS-1d.json').read_text())
        self.assertEqual(saved['cache']['retainedObservedRows'],1)

    def test_incomplete_row_is_retried_and_replaced_with_real_values(self):
        broken=copy.deepcopy(self.original)
        broken['chart']['result'][0]['indicators']['quote'][0]['close'][-1]=None
        self.fetch(broken)
        result,_=self.fetch(tail(self.original),NOW+timedelta(hours=1))
        self.assertEqual(result['chart']['result'][0]['indicators'],self.original['chart']['result'][0]['indicators'])

    def test_still_missing_row_is_never_invented(self):
        broken=copy.deepcopy(self.original)
        broken['chart']['result'][0]['indicators']['quote'][0]['close'][-1]=None
        self.fetch(broken)
        result,_=self.fetch(tail(broken),NOW+timedelta(hours=1))
        self.assertIsNone(result['chart']['result'][0]['indicators']['quote'][0]['close'][-1])

    def test_revision_forces_full_fetch_without_mixing_price_bases(self):
        self.fetch(self.original)
        revised=copy.deepcopy(self.original); s=revised['chart']['result'][0]
        for key in ('open','high','low','close'):
            s['indicators']['quote'][0][key]=[v/2 for v in s['indicators']['quote'][0][key]]
        s['indicators']['adjclose'][0]['adjclose']=[v/2 for v in s['indicators']['adjclose'][0]['adjclose']]
        request=Mock(side_effect=[tail(revised),revised])
        result=fetch_cached(self.directory,'BIMAS','1d',now=NOW+timedelta(hours=1),request=request)
        self.assertEqual(request.call_count,2)
        self.assertEqual(request.call_args.args[2],{'range':'5y'})
        self.assertEqual(result,revised)

    def test_new_corporate_action_requires_full_read(self):
        self.fetch(self.original)
        p=tail(self.original); p['chart']['result'][0]['events']={'splits':{'new':{'date':123,'numerator':2,'denominator':1}}}
        request=Mock(side_effect=[p,self.original])
        fetch_cached(self.directory,'BIMAS','1d',now=NOW+timedelta(hours=1),request=request)
        self.assertEqual(request.call_count,2)

    def test_daily_full_refresh_and_old_defect_retry(self):
        self.fetch(self.original)
        _,request=self.fetch(self.original,NOW+timedelta(days=1))
        self.assertEqual(request.call_args.args[2],{'range':'5y'})
        broken=copy.deepcopy(self.original)
        broken['chart']['result'][0]['indicators']['quote'][0]['close'][10]=None
        self.fetch(broken,NOW+timedelta(days=2))
        _,request=self.fetch(self.original,NOW+timedelta(days=2,hours=1))
        # The full read retains an already known valid row; this is not a defect.
        self.assertIn('period1',request.call_args.args[2])
        (self.directory/'BIMAS-1d.json').unlink()
        self.fetch(broken)
        _,request=self.fetch(self.original,NOW+timedelta(hours=1))
        self.assertIn('period1',request.call_args.args[2])
        _,request=self.fetch(self.original,NOW+timedelta(days=1))
        self.assertEqual(request.call_args.args[2],{'range':'5y'})

    def test_network_failure_never_succeeds_with_stale_cache(self):
        self.fetch(self.original)
        path=self.directory/'BIMAS-1d.json'; before=path.read_bytes()
        with self.assertRaises(requests.ConnectionError):
            fetch_cached(self.directory,'BIMAS','1d',now=NOW+timedelta(hours=1),request=Mock(side_effect=requests.ConnectionError()))
        self.assertEqual(before,path.read_bytes())

    def test_empty_success_response_cannot_refresh_stale_history(self):
        self.fetch(self.original)
        empty=tail(self.original,0); s=empty['chart']['result'][0]
        s['timestamp']=[]
        for q in (s['indicators']['quote'][0],s['indicators']['adjclose'][0]):
            for k in q: q[k]=[]
        path=self.directory/'BIMAS-1d.json'; before=path.read_bytes()
        with self.assertRaisesRegex(ValueError,'Empty fresh'):
            self.fetch(empty,NOW+timedelta(hours=1))
        self.assertEqual(before,path.read_bytes())

    def test_wrong_instrument_does_not_overwrite_cache(self):
        self.fetch(self.original); path=self.directory/'BIMAS-1d.json'; before=path.read_bytes()
        wrong=tail(self.original); wrong['chart']['result'][0]['meta']['symbol']='THYAO.IS'
        with self.assertRaises(ValueError): self.fetch(wrong,NOW+timedelta(hours=1))
        self.assertEqual(before,path.read_bytes())

    def test_unfinished_candle_is_not_preserved_when_response_becomes_null(self):
        p=tail(self.original); stamp=p['chart']['result'][0]['timestamp'][-1]
        before_close=datetime.fromtimestamp(stamp,timezone.utc)+timedelta(hours=1)
        bad=copy.deepcopy(p); bad['chart']['result'][0]['indicators']['quote'][0]['close'][-1]=None
        result,_=merge_payload(p,bad,'BIMAS','1d',before_close)
        self.assertIsNone(result['chart']['result'][0]['indicators']['quote'][0]['close'][-1])


if __name__=='__main__': unittest.main()
