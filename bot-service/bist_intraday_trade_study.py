"""Exploratory long-only 15m BIST trades with delayed entries and same-day exit.

Offline cached data only. No production registration, network, or DB writes.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from datetime import date,datetime,timedelta
import hashlib
import json
import logging
from pathlib import Path

from bist_intraday_history import prepare_intraday_history
from bist_hourly_policy import prepare_hourly_research_history
from bist_daily_observed import observed_indicators
from bist_daily_strategy_study import metrics
from bist_analysis import require_member
from bist_reference import ISTANBUL
from bist_trade_clock import plan_trade,available_at
from signals import generate_signal

SPEC=dict(version='bist-intraday-trade-v1',sessions=20,minimumIndicatorBars=200,
    context='last published 1h close > its EMA50; same gate for all entries',
    breakout='15m close > previous 20 highs and EMA50 > EMA200; ADX>=20; volume>=1.2 prior 20-bar mean',
    retest='within next 5 same-session bars: touch frozen level +/-0.25 breakout ATR, then close above level and open; close below level-0.5 ATR cancels; one pending setup',
    delayMinutes=15,entry='first 15m open at/after publication; cancel deviation>1 signal ATR; no overnight entries',
    stopAtr=1.5,rewardRisk=1.5,exit='stop/target or last continuous-session quarter-hour open (17:45; half day 12:15)',
    commissionBpsEachSide=10,slippageBpsEachSide=[5,15,30],marketIndexFilter=False,
    intrabar='stop first when both levels touched; deadline open precedes final bar range',optimization=False)


def retest_flags(frame,breakouts,context):
    result=[False]*len(frame); pending=None; counts=Counter()
    for i,row in frame.iterrows():
        day=row['source_start'].astimezone(ISTANBUL).date()
        if pending and (day!=pending['day'] or row['source_start']!=frame.iloc[i-1]['source_start']+timedelta(minutes=15)):
            counts['session_or_gap_cancel']+=1; pending=None
        if pending:
            if i-pending['i']>5:
                counts['expired']+=1; pending=None
            elif row['close']<pending['level']-.5*pending['atr']:
                counts['invalidated']+=1; pending=None
                continue
            else:
                pending['touched'] |= row['low']<=pending['level']+.25*pending['atr'] and row['high']>=pending['level']-.25*pending['atr']
                if pending['touched'] and row['close']>pending['level'] and row['close']>row['open'] and context[i] and row['close']>row['ema50']>row['ema200']:
                    result[i]=True; counts['confirmed']+=1; pending=None
                continue
        if breakouts[i]:
            pending=dict(day=day,i=i,level=row['priorHigh'],atr=row['atr'],touched=False)
            counts['started']+=1
    counts['pending_at_end']=int(pending is not None)
    return result,dict(counts)


def simulate_intraday(frame,flags,slip_bps):
    rows=frame.to_dict('records'); lookup={r['source_start']:i for i,r in enumerate(rows)}
    entries={}; counts=Counter(); trades=[]; position=None; slip=slip_bps/10000; fee=.001
    for i,selected in enumerate(flags):
        if not selected:continue
        plan=plan_trade(rows[i]['close_time'],'intraday')
        if plan['status']!='planned': counts['too_late']+=1; continue
        index=lookup.get(plan['entryNotBefore'])
        if index is None or plan['exitAt'] not in lookup:
            counts['missing_execution_window']+=1; continue
        entries[index]=(i,plan)
    for i,row in enumerate(rows):
        if position and (row['source_start'].astimezone(ISTANBUL).date()!=position['day'] or
                row['source_start']!=rows[i-1]['source_start']+timedelta(minutes=15)):
            counts['unresolved_gap']+=1; position=None
        if i in entries:
            if position: counts['already_open']+=1
            else:
                signal_i,plan=entries[i]; signal=rows[signal_i]
                if abs(row['open']-signal['close'])>signal['atr']:
                    counts['entry_cancelled']+=1
                else:
                    entry=float(row['open'])*(1+slip); risk=1.5*signal['atr']
                    if risk<=0 or entry-risk<=0: counts['invalid_risk']+=1
                    else:
                        position=dict(entry=entry,stop=entry-risk,target=entry+1.5*risk,
                            day=row['source_start'].astimezone(ISTANBUL).date(),exitAt=plan['exitAt'],
                            signalAt=signal['close_time'],availableAt=plan['availableAt'],entryAt=row['source_start'])
                        counts['entered']+=1
        if not position:continue
        if row['volume']<=0 or row['high']<=row['low']:
            counts['unresolved_liquidity']+=1; position=None; continue
        raw=None; reason=None
        if row['source_start']>=position['exitAt']:raw=row['open']; reason='session_exit'
        elif row['open']<=position['stop']:raw=row['open']; reason='gap_stop'
        elif row['open']>=position['target']:raw=row['open']; reason='gap_target'
        elif row['low']<=position['stop']:
            raw=position['stop']; reason='ambiguous_stop_first' if row['high']>=position['target'] else 'stop'
        elif row['high']>=position['target']:raw=position['target']; reason='target'
        if raw is not None:
            exit_price=float(raw)*(1-slip)
            trades.append(dict(signalAt=position['signalAt'].isoformat(),availableAt=position['availableAt'].isoformat(),
                entryAt=position['entryAt'].isoformat(),exitBarStart=row['source_start'].isoformat(),
                session=str(position['day']),heldSessions=1,entryPrice=position['entry'],exitPrice=exit_price,
                netPercent=100*(exit_price*(1-fee)/(position['entry']*(1+fee))-1),reason=reason))
            position=None
    counts['unresolved_tail']=int(position is not None)
    return trades,dict(counts)


def run(scan,cache):
    now=datetime.fromisoformat(scan['as_of']); details=[]; coverage=[]; days=None
    for symbol in scan['universe']['symbols']:
        require_member(scan['universe'],symbol)
        raw={tf:(cache/f'{symbol}-{tf}.json').read_bytes() for tf in ('15m','1h')}
        payload={tf:json.loads(v)['payload'] for tf,v in raw.items()}
        frames={}
        for tf in payload:
            first=datetime.fromtimestamp(payload[tf]['chart']['result'][0]['timestamp'][0],ISTANBUL).date()
            window=dict(start=max(date(2023,1,1),first),end=now.astimezone(ISTANBUL).date(),as_of=now,publication_delay=timedelta(minutes=15))
            frame,_=(prepare_intraday_history(payload[tf],symbol,tf,**window) if tf=='15m' else
                prepare_hourly_research_history(payload[tf],payload['15m'],symbol,**window))
            frames[tf]=observed_indicators(frame).reset_index(drop=True)
        frame=frames['15m']; hourly=frames['1h'].to_dict('records')
        published=[available_at(r['close_time']) for r in hourly]
        frame['priorHigh']=frame['high'].shift(1).rolling(20).max()
        frame['priorVolume']=frame['volume'].shift(1).rolling(20).mean()
        if days is None:
            counts=Counter(t.astimezone(ISTANBUL).date() for t in frame.iloc[199:]['close_time'])
            days=sorted(d for d,n in counts.items() if n==32)[-20:]
        indices=[i for i,t in enumerate(frame['close_time']) if t.astimezone(ISTANBUL).date() in days and i>=199]
        if len(indices)!=len(days)*32: raise ValueError('Unequal intraday study coverage')
        context=[False]*len(frame); flags={k:[False]*len(frame) for k in ('baseline','breakout')}; counts=Counter()
        for i in indices:
            r=frame.iloc[i]; j=bisect_right(published,available_at(r['close_time']))-1
            if j<199:counts['context_unavailable']+=1;continue
            context[i]=bool(hourly[j]['close']>hourly[j]['ema50'])
            if not context[i]:counts['context_negative']+=1;continue
            signal=generate_signal(frame.iloc[i-19:i+1],symbol,'15m',strict=True)
            flags['baseline'][i]=bool(signal and signal['direction']=='BUY')
            flags['breakout'][i]=bool(r['close']>r['priorHigh'] and r['close']>r['ema50']>r['ema200'] and r['adx']>=20 and r['volume']>=1.2*r['priorVolume'])
        flags['retest'],setup_counts=retest_flags(frame,flags['breakout'],context)
        coverage.append(dict(symbol=symbol,evaluatedBars=len(indices),contextCounts=dict(counts),
            retestCounts=setup_counts,sourceHashes={tf:hashlib.sha256(v).hexdigest() for tf,v in raw.items()}))
        for name,selected in flags.items():
            for slip in SPEC['slippageBpsEachSide']:
                trades,counters=simulate_intraday(frame,selected,slip)
                details.append(dict(symbol=symbol,strategy=name,slippageBps=slip,candidateBars=sum(selected),trades=trades,counts=counters))
        print(symbol,flush=True)
    aggregates=[]; split=str(days[len(days)//2])
    for name in ('baseline','breakout','retest'):
        for slip in SPEC['slippageBpsEachSide']:
            selected=[r for r in details if r['strategy']==name and r['slippageBps']==slip]
            trades=[t for r in selected for t in r['trades']]; counts=Counter()
            for r in selected:counts.update(r['counts'])
            aggregates.append(dict(strategy=name,slippageBps=slip,**metrics(trades),counts=dict(counts),
                candidateBars=sum(r['candidateBars'] for r in selected),symbolsWithTrades=sum(bool(r['trades']) for r in selected),
                earlier=metrics([t for t in trades if t['session']<split]),later=metrics([t for t in trades if t['session']>=split])))
    return dict(spec=SPEC,asOf=scan['as_of'],days=[str(d) for d in days],split=split,coverage=coverage,details=details,aggregates=aggregates,
        limitations=['Exploratory OHLC simulation; not verified executions or profitability',
            '15-minute publication delay assumed, not historically measured; cached current-universe/vendor revision bias',
            'No auction exposure; no historical order-book, tick-size, price-limit or executable price-basis verification',
            'Stop-first ambiguity convention; exact intrabar exit timestamps unknown',
            'No shared-capital portfolio model; equal-weight per-trade summaries only',
            'Same previously inspected period, not independent validation'],productionChanged=False)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('scan','cache-dir','output'):p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args();logging.disable(logging.CRITICAL)
    result=run(json.loads(a.scan.read_text(encoding='utf-8-sig')),a.cache_dir)
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__':main()
