"""Fixed breakout/retest hypothesis. Offline only; no production registration."""
import argparse
from collections import Counter
from datetime import date,datetime,timedelta
import hashlib
import json
import logging
from pathlib import Path

from bist_daily_strategy_study import features,candidates,simulate,metrics,SPEC
from bist_daily_observed import prepare_observed_history
from bist_reference import ISTANBUL

POLICY=dict(version='bist-breakout-retest-v1',windowSessions=5,touchAtr=.25,invalidationAtr=.5,
    description='Freeze prior_high20 and ATR on initial breakout. Within next five sessions touch level +/-0.25 ATR; then close above level and open with close>EMA50>EMA200. Touch and confirmation may share a bar; never initial breakout bar.',
    invalidation='Close below level-0.5 initial ATR, missing session, or timeout cancels pending setup',
    overlapping='One pending setup per symbol; later breakout bars ignored until consumed or expired',
    risk='Unchanged simulator; entry/stop/target use confirmation bar ATR, not initial breakout ATR',
    marketFilter=False,optimization=False)


def retest_flags(frame, breakout_flags):
    flags=[False]*len(frame); counts=Counter(); confirmations=[]; pending=None
    for i,row in frame.iterrows():
        ordinal=int(row['session_ordinal'])
        if pending is not None:
            age=ordinal-pending['ordinal']
            if i and ordinal!=int(frame.iloc[i-1]['session_ordinal'])+1:
                counts['missing_session']+=1; pending=None
                continue
            if age>POLICY['windowSessions']:
                counts['expired']+=1; pending=None
            elif row['close']<pending['level']-POLICY['invalidationAtr']*pending['atr']:
                counts['invalidated']+=1; pending=None
                continue
            else:
                band=POLICY['touchAtr']*pending['atr']
                touched=row['low']<=pending['level']+band and row['high']>=pending['level']-band
                if touched and not pending['touched']: counts['touched']+=1
                pending['touched'] |= touched
                if (pending['touched'] and row['close']>pending['level'] and row['close']>row['open']
                        and row['close']>row['ema50']>row['ema200']):
                    flags[i]=True; counts['confirmed']+=1
                    confirmations.append(dict(breakoutDate=pending['day'],confirmationDate=str(row['session_date']),
                                              level=float(pending['level']),waitSessions=age))
                    pending=None
                continue
        if pending is None and breakout_flags[i]:
            pending=dict(ordinal=ordinal,level=float(row['prior_high20']),atr=float(row['atr']),
                         day=str(row['session_date']),touched=False)
            counts['started']+=1
    counts['pending_at_end']=int(pending is not None)
    return flags,dict(counts),confirmations


def run(scan,cache,control):
    if control['asOf']!=scan['as_of'] or control['spec']!=SPEC:
        raise ValueError('Control clock or rules mismatch')
    as_of=datetime.fromisoformat(scan['as_of']); rows=[]; setups=[]
    controls={(r['symbol'],r['slippageBps']):r for r in control['details'] if r['strategy']=='breakout'}
    for item in control['accepted']:
        symbol=item['symbol']; raw=(cache/f'{symbol}-1d.json').read_bytes()
        if hashlib.sha256(raw).hexdigest()!=item['sha256']: raise ValueError('Stock snapshot changed')
        payload=json.loads(raw)['payload']
        first=datetime.fromtimestamp(payload['chart']['result'][0]['timestamp'][0],ISTANBUL).date()
        frame=prepare_observed_history(payload,symbol,start=max(date(2023,1,1),first),
            end=as_of.astimezone(ISTANBUL).date(),as_of=as_of,publication_delay=timedelta(minutes=15))
        calculated=features(frame).reset_index(drop=True)
        indices=[i for i,d in enumerate(calculated['session_date']) if
                 control['period'][0]<=str(d)<=control['period'][1] and i>=SPEC['warmup_bars']-1]
        flags=[False]*len(frame)
        for i in indices: flags[i]=candidates(calculated,i,symbol)[0]['breakout']
        retests,counts,confirmed=retest_flags(calculated,flags)
        setups.append(dict(symbol=symbol,counts=counts,confirmations=confirmed))
        for cost in SPEC['slippage_bps_each_side']:
            original,original_counts=simulate(calculated,flags,indices[0],cost)
            expected=controls[symbol,cost]
            if original!=expected['trades'] or original_counts!=expected['counts'] or sum(flags)!=expected['candidateBars']:
                raise AssertionError('Original breakout control changed')
            trades,trade_counts=simulate(calculated,retests,indices[0],cost)
            rows.append(dict(symbol=symbol,slippageBps=cost,trades=trades,counts=trade_counts,candidateBars=sum(retests)))
        print(symbol,flush=True)
    aggregates=[]
    for cost in SPEC['slippage_bps_each_side']:
        selected=[r for r in rows if r['slippageBps']==cost]
        trades=[t for r in selected for t in r['trades']]; counts=Counter()
        for r in selected: counts.update(r['counts'])
        aggregates.append(dict(slippageBps=cost,**metrics(trades),counts=dict(counts),
            symbolsWithTrades=sum(bool(r['trades']) for r in selected),
            earlier=metrics([t for t in trades if t['entryDate']<control['periodSplit']]),
            later=metrics([t for t in trades if t['entryDate']>=control['periodSplit']])))
    counts=Counter()
    for row in setups: counts.update(row['counts'])
    return dict(policy=POLICY,simulatorSpec=SPEC,period=control['period'],asOf=control['asOf'],
        symbols=len(setups),setupCounts=dict(counts),setups=setups,details=rows,aggregates=aggregates,
        original=[a for a in control['aggregates'] if a['strategy']=='breakout'],
        limitations=control['limitations']+['Same previously inspected period; exploratory, not independent validation',
            'Pending setups start within evaluation period; no pre-period setup carry-in'],
        originalControlVerified=True,productionChanged=False)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('scan','cache-dir','control','output'):p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args(); logging.disable(logging.CRITICAL)
    control=a.control.read_bytes()
    result=run(json.loads(a.scan.read_text(encoding='utf-8-sig')),a.cache_dir,json.loads(control))
    result['controlSha256']=hashlib.sha256(control).hexdigest()
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__':main()
