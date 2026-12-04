"""Fixed close>SMA50 index entry filter; offline exploratory study, never live.

Yahoo XU100 is a price-index snapshot, not a point-in-time archive. A state uses
only completed same-day/past closes; no forward fill, no parameter search.
"""
import argparse
from collections import Counter
from datetime import date,datetime,timedelta
import hashlib
import json
import logging
import math
from pathlib import Path
import statistics

from bist_daily_strategy_study import run
from bist_reference import ISTANBUL, completed_sessions

POLICY={'id':'bist-index-close-above-sma50-v1','symbol':'XU100.IS',
    'rule':'signal-session index close > mean of latest 50 valid closed daily index closes including signal session',
    'unknown':'do not forward fill; skip new entry, report separately',
    'exit':'unchanged; index never forces an existing position exit',
    'clock':'same-day closed index known before modeled next-session entry',
    'optimization':False}


def index_states(payload, as_of):
    chart=payload.get('chart',{})
    if chart.get('error') or len(chart.get('result') or [])!=1: raise ValueError('Invalid index response')
    source=chart['result'][0]; meta=source['meta']
    required={'symbol':'XU100.IS','currency':'TRY','instrumentType':'INDEX',
              'dataGranularity':'1d','exchangeTimezoneName':'Europe/Istanbul'}
    if any(meta.get(k)!=v for k,v in required.items()): raise ValueError('Wrong index identity')
    timestamps=source['timestamp']; closes=source['indicators']['quote'][0]['close']
    if len(timestamps)!=len(closes) or timestamps!=sorted(set(timestamps)):
        raise ValueError('Invalid index ordering/shape')
    sessions=completed_sessions(date(2023,1,1),as_of.astimezone(ISTANBUL).date(),
        as_of=as_of,publication_delay=timedelta(minutes=15))
    seen=set(); valid=[]; states={}; details=[]
    for timestamp,close in zip(timestamps,closes):
        day=datetime.fromtimestamp(timestamp,ISTANBUL).date()
        if day not in sessions: continue
        if day in seen: raise ValueError('Duplicate index session')
        seen.add(day)
        if isinstance(close,bool) or not isinstance(close,(int,float)) or not math.isfinite(close) or close<=0:
            states[str(day)]=None
            continue
        valid.append(float(close))
        average=statistics.mean(valid[-50:]) if len(valid)>=50 else None
        state=bool(close>average) if average is not None else None
        states[str(day)]=state
        details.append(dict(session=str(day),close=close,sma50=average,allowed=state))
    for day in sessions: states.setdefault(str(day),None)
    return states,details


def compare(scan,cache,index_path,baseline_path):
    raw=index_path.read_bytes(); envelope=json.loads(raw)
    states,index_rows=index_states(envelope['payload'],datetime.fromisoformat(scan['as_of']))
    baseline=json.loads(baseline_path.read_text())
    if baseline['asOf']!=scan['as_of']: raise ValueError('Baseline clock mismatch')
    # Verify immutable stock snapshots before reusing the existing control run.
    for item in baseline['accepted']:
        if hashlib.sha256((cache/f"{item['symbol']}-1d.json").read_bytes()).hexdigest()!=item['sha256']:
            raise ValueError('Stock snapshot changed')
    filtered=run(scan,cache,market_states=states)
    if filtered['accepted']!=baseline['accepted'] or filtered['spec']!=baseline['spec']:
        raise ValueError('Baseline universe or rules changed')
    period=filtered['period']; counts=Counter('unknown' if v is None else 'allowed' if v else 'blocked'
        for day,v in states.items() if period[0]<=day<=period[1])
    return dict(policy=POLICY,indexSha256=hashlib.sha256(raw).hexdigest(),indexFetchedAt=envelope['fetched_at'],
        baselineSha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
        period=period,indexSessionCounts=dict(counts),indexRows=index_rows,
        baseline=baseline['aggregates'],filtered=filtered,
        limitations=['Same exploratory period already inspected; not an independent validation set',
            'Index and stock snapshots fetched at different times; vendor revisions are possible',
            'Index close publication timing assumed before next-session open, not historically verified'],
        productionChanged=False)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('scan','cache-dir','index','baseline','output'): p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args(); logging.disable(logging.CRITICAL)
    result=compare(json.loads(a.scan.read_text(encoding='utf-8-sig')),a.cache_dir,a.index,a.baseline)
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__': main()
