"""Offline reproducible stress comparison; synthetic, not production timing.

Run with the bot venv. Simulates 150 ms per HTTP response, 12,000 fills per
minute, 100 symbols x 4 timeframes per market, a two-day-old unchecked
prefix, and the real 60s/5s work budgets. This measures the next verification
window, not completion of every signal lifetime.
"""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from history_provider import BinanceHistoryProvider, millis, timestamp
from futures_evidence import FuturesEvidence
from minute_history import MinuteHistoryProvider
from outcome_evaluator import evaluate, EVALUATION_VERSION
from signal_contract import utc, observation_id
from work_budget import WorkBudget, DeadlineExceeded, checkpoint

EXAMPLES = json.loads((Path(__file__).resolve().parents[2]/'contracts/fixtures/signals.json').read_text())


def compare(market, modern, count=400):
    template=deepcopy(EXAMPLES['open']);start=millis(template['entry']['observedAt'])
    end=start+60000;now=end+2*86400000;clock=[0.];calls=Counter()
    price=template['entry']['price'];tp=template['entry']['levels']['targetPrice'];sl=template['entry']['levels']['stopLoss']
    def advance(t):clock[0]+=t
    def price_at(i,profile):
        if i==5 and (profile<14 or profile>=18):return tp
        if i==6 and 10<=profile<14:return sl
        return price
    def get(path,params):
        calls[path.rsplit('/',1)[-1]]+=1
        advance(.15);checkpoint()
        profile=int(params['symbol'][5:7])%20
        if path.endswith('klines'):
            low=sl if 10<=profile<14 else price
            high=tp if profile<14 or profile>=18 else price
            return [[t,price,high if t==start else price,low if t==start else price,price,
                     1,t+59999,1,12000 if t==start else 0]
                    for t in range(params['startTime'],params['endTime']+1,60000)]
        if path.endswith('aggTrades'):
            if market=='usdt_perpetual':
                return [dict(a=0,f=0,l=0,T=start,p=str(price))]
            offset=params.get('fromId',max(0,(params.get('startTime',start)-start+3)//4))
            return [dict(a=i,f=i,l=i,T=start+i*4,p=str(price_at(i,profile)))
                    for i in range(offset,min(12000,offset+params['limit']))]
        offset=params['fromId']
        return [dict(id=i,time=start+i*4 if i<12000 else end,price=str(price_at(i,profile)))
                for i in range(offset,min(12001,offset+500))]
    if modern:
        provider=MinuteHistoryProvider(get,market=market,clock=lambda:utc(timestamp(now)),
            monotonic=lambda:clock[0],sleep=advance)
    elif market=='spot':
        provider=BinanceHistoryProvider(get,clock=lambda:utc(timestamp(now)))
    else:
        provider=FuturesEvidence(get,market=market,clock=lambda:utc(timestamp(now)))
        provider.weight_clock=lambda:clock[0]
        provider.reserve_tracking_weight(False)
    states=Counter();outcomes={};checked=0
    budget=WorkBudget(60,clock=lambda:clock[0],sleep=advance)
    cpu=time.perf_counter()
    with budget.activate():
        for index in range(count):
            if budget.remaining()<=1:break
            c=deepcopy(template);symbol_index=index//4;profile=symbol_index%20
            c.update(market=market,symbol=f'DENSE{symbol_index:02}USDT',signalId=f'{index+1:024x}',
                     timeframe=('15m','1h','4h','1d')[index%4],evaluationVersion=EVALUATION_VERSION)
            duration={'15m':14400,'1h':86400,'4h':345600,'1d':1209600}[c['timeframe']]
            c['validUntil']=timestamp(start+duration*1000)
            c['entry']['source']='binance_spot_ticker' if market=='spot' else 'binance_usdt_perpetual_ticker'
            if profile>=18:
                c['entry']['observedAt']=timestamp(start+30000)
                c['coverage']['from']=c['entry']['observedAt']
                c['validUntil']=timestamp(millis(c['validUntil'])+30000)
            for obs in (c['entry']['analysis'],c['latestObservation']):obs['observationId']=observation_id(c,obs)
            try:
                with budget.child(5).activate():
                    if not modern and market!='spot':
                        h,_=provider.load_resumable(c,through=timestamp(end))
                    else:h=provider.load(c,through=timestamp(end),allow_partial_on_deadline=True)
                result=evaluate(c,h,through=timestamp(end),evaluated_at=timestamp(now))
            except DeadlineExceeded:break
            checked+=1
            outcome=result['status'] if result['status']!='open' else result['coverage']['status']
            states[outcome]+=1;outcomes[index]=outcome
    return dict(records=count,checked=checked,unattempted=count-checked,
                requests=dict(calls),request_total=sum(calls.values()),
                modeled_seconds=round(clock[0],3),cpu_seconds=round(time.perf_counter()-cpu,3),
                outcomes=dict(states)),outcomes


def run():
    report={}
    for market in ('spot','usdt_perpetual'):
        old,old_out=compare(market,False);new,new_out=compare(market,True)
        assert new['checked']==400 and new['unattempted']==0
        assert new['request_total'] < old['request_total']
        assert new['outcomes'].get('gap',0)==0
        assert new['outcomes']['ambiguous']==120  # 80 double-touch, 40 partial-entry
        assert not any(new['requests'].get(k) for k in ('aggTrades','historicalTrades'))
        report[market]={'old':old,'new':new,'changed':dict(Counter(
            old_out.get(i,'unattempted')+' -> '+new_out[i] for i in new_out if old_out.get(i)!=new_out[i]))}
    return report


if __name__=='__main__':
    print(json.dumps(run(),indent=2))
