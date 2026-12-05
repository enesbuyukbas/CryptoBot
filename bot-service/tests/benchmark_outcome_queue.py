"""Offline queue comparison. No credentials/network; synthetic time is not Lambda timing.

Optional --baseline-directory contains minute_history.py/outcome_queue.py from the
previous release. Model: 150 ms HTTP, 5 ms amortized concurrent write cost,
110-second discovery, 235s baseline / 285s new work budget. 600 symbols,
2,400 queued contracts
and four new contracts inserted by discovery, per market.
"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from copy import deepcopy
from collections import Counter
from datetime import timedelta
from threading import Lock
from unittest.mock import MagicMock
import argparse, importlib.util, json
from signal_contract import utc, observation_id, validate_contract, VALIDITY
from outcome_evaluator import stamp, EVALUATION_VERSION
from history_provider import millis, timestamp
from minute_history import MinuteHistoryProvider
from outcome_queue import check_minute_outcomes
from v1_pipeline import V1Pipeline
from work_budget import WorkBudget

FIXTURE=json.loads((Path(__file__).resolve().parents[2]/'contracts/fixtures/signals.json').read_text())['open']


def value(doc,key):
    for part in key.split('.'):
        if not isinstance(doc,dict): return None
        doc=doc.get(part)
    return doc


def matches(doc,query):
    for key,want in query.items():
        if key=='$nor':
            if any(matches(doc,q) for q in want):return False
            continue
        got=value(doc,key)
        if isinstance(want,dict):
            for op,limit in want.items():
                if op=='$size' and (got is None or len(got)!=limit):return False
                if op=='$in' and got not in limit:return False
                if op=='$nin' and got in limit:return False
                if op=='$gt' and (got is None or not got>limit):return False
                if op=='$gte' and (got is None or not got>=limit):return False
                if op=='$lte' and (got is None or not got<=limit):return False
        elif got!=want:return False
    return True


class Cursor:
    def __init__(self,rows):self.rows=rows
    def sort(self,order):
        self.rows.sort(key=lambda d:(d.get('lastEvaluationAttemptAt',-1),d['_id']))
        return self
    def limit(self,n):return self.rows[:n]


def contract(index,symbol,tf,entry,market):
    c=deepcopy(FIXTURE);offset=entry-utc(c['entry']['observedAt'])
    c.update(signalId=f'{index:024x}',symbol=symbol,timeframe=tf,market=market,evaluationVersion=EVALUATION_VERSION)
    c['entry']['observedAt']=stamp(entry)
    if market!='spot':c['entry']['source']='binance_usdt_perpetual_ticker'
    c['publishedAt']=stamp(utc(c['publishedAt'])+offset)
    c['validUntil']=stamp(entry+timedelta(seconds=VALIDITY[tf]))
    c['coverage']['from']=stamp(entry)
    for obs in [c['entry']['analysis'],c['latestObservation']]:
        for k in ['candleClosedAt','analyzedAt']:obs[k]=stamp(utc(obs[k])+offset)
        obs['observationId']=observation_id(c,obs)
    validate_contract(c)
    return {'_id':c['signalId'],'revision':1,'contract':c}


def run(market,provider_type=MinuteHistoryProvider,queue=check_minute_outcomes,modern=True, symbols=600):
    seconds=[0.];lock=Lock()
    def advance(n):
        with lock:seconds[0]+=n
    width=499*60000
    start=utc(timestamp(millis(FIXTURE['entry']['observedAt'])//width*width+480*60000))
    wall=[start];rows={};http=[];writes=[]
    def add(d):rows[d['_id']]=d
    for i in range(symbols):
        for j,tf in enumerate(['15m','1h','4h','1d']):
            d=contract(i*4+j+1,f'LOAD{i}USDT',tf,start-timedelta(hours=5 if j==0 else .5),market)
            c=d['contract'];c['coverage'].update(status='complete',checkedThrough=stamp(start-timedelta(minutes=65 if j==0 else 10)))
            validate_contract(c);add(d)
    old_ids=set(rows)
    old_coverage={k:d["contract"]["coverage"]["checkedThrough"] for k,d in rows.items()}
    def get(path,params):
        assert path.endswith('/klines')
        advance(.15);http.append((path,dict(params)))
        return [[t,101,101,101,101,1,t+59999,1,12000] for t in range(params['startTime'],params['endTime']+1,60000)]
    p=V1Pipeline(MagicMock(),get,'a'*40,market=market,clock=lambda:wall[0])
    p.history=provider_type(get,market=market,clock=lambda:wall[0],monotonic=lambda:seconds[0],sleep=advance)
    p.repo.signals.find=lambda query:Cursor([deepcopy(d) for d in rows.values() if matches(d,query)])
    def commit(identity,revision,c,**kwargs):
        validate_contract(c)
        assert rows[identity]['revision']==revision
        rows[identity].update(contract=deepcopy(c),revision=revision+1,lastEvaluationAttemptAt=seconds[0])
        writes.append(identity);advance(.005)
    p.repo.commit_evaluation=commit
    p.count_delayed_outcomes=lambda:0
    budget=WorkBudget(285 if modern else 235,clock=lambda:seconds[0],sleep=advance)
    with budget.activate():
        with budget.child(60).activate():first=queue(p)
        advance(110);wall[0]+=timedelta(minutes=3)
        new_ids=[]
        for i in range(4):
            d=contract(5000+i,f'FRESH{i}USDT','15m',wall[0]-timedelta(minutes=2),market)
            add(d);new_ids.append(d['_id'])
        with budget.child(budget.remaining()-2 if modern else min(60,budget.remaining()-1)).activate():
            second=queue(p,followup=True) if modern else queue(p)
    done=[d for k,d in rows.items() if k in old_ids and d['contract']['status']!='open']
    new_progress=sum(rows[k]['contract']['coverage']['checkedThrough'] is not None and rows[k]['contract']['coverage']['checkedThrough']>rows[k]['contract']['entry']['observedAt'] for k in new_ids)
    result={'model_seconds':round(seconds[0],3),'requests':len(http),'writes':len(writes),'old_terminal':len(done),
            'old_advanced':sum(d['contract']['coverage']['checkedThrough']>old_coverage[k] for k,d in rows.items() if k in old_ids),
            'new_advanced':new_progress,'new_count':4,'terminal_statuses':dict(Counter(d['contract']['status'] for d in done)),
            'first':first,'second':second}
    if modern:
        assert new_progress==4,result
        assert len(done)==symbols,result
        assert result['old_advanced']==symbols*4,result
        assert seconds[0]<285,result
        assert not first['waiting_reasons'].get('request_budget') and not second['waiting_reasons'].get('request_budget'),result
    return result


def load(directory,name):
    spec=importlib.util.spec_from_file_location('baseline_'+name,Path(directory)/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--baseline-directory');args=parser.parse_args()
    results={}
    for market in ['spot','usdt_perpetual']:
        results[market]={'after':run(market)}
        if args.baseline_directory:
            results[market]['before']=run(market,load(args.baseline_directory,'minute_history').MinuteHistoryProvider,
                                         load(args.baseline_directory,'outcome_queue').check_minute_outcomes,False)
    print(json.dumps(results,indent=2))
