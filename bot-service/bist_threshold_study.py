"""Offline threshold sensitivity study, not a trading-performance backtest.

Uses cached current-universe histories and causal indicator prefixes. Never
changes production settings, publishes candidates, or accesses network/DB.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, date, timedelta
import json
import logging
from pathlib import Path
import statistics

from bist_intraday_history import prepare_intraday_history
from bist_hourly_policy import prepare_hourly_research_history
from bist_reference import ISTANBUL
from indicators import add_indicators
from signals import generate_signal, calculate_atr_based_levels, TIMEFRAME_ROC_THRESHOLDS


def policies(timeframe):
    base = dict(adx=30, roc=TIMEFRAME_ROC_THRESHOLDS[timeframe], volume=1., rsi_low=25, rsi_high=75)
    return {
        'baseline': base,
        'roc_moderate': base | {'roc':1. if timeframe=='15m' else 1.5},
        'roc_half': base | {'roc':base['roc']/2},
        'adx_25': base | {'adx':25},
        'volume_0_8': base | {'volume':.8},
        'rsi_20_80': base | {'rsi_low':20, 'rsi_high':80},
        'same_slot_volume': base | {'same_slot':True},
    }


def decision(row, previous, average_volume, policy, timeframe):
    """Diagnostic mirror; every baseline decision is checked against the motor."""
    up = row['close'] > row['ema20'] > row['ema50'] > row['ema200']
    down = row['close'] < row['ema20'] < row['ema50'] < row['ema200']
    direction = 1 if up else -1 if down else 0
    momentum = direction * row['roc']
    ratio = row['volume']/average_volume if average_volume > 0 else 0
    strength = 0
    if direction:
        strength = 30 + (25 if momentum>5 else 20 if momentum>3 else 15 if momentum>2 else 0)
        strength += 20 if row['adx']>50 else 15 if row['adx']>40 else 10 if row['adx']>30 else 0
        strength += 10 if 40<=row['rsi']<=60 else 5 if 30<row['rsi']<70 else 0
        difference = direction*(row['macd']-row['macd_signal'])
        prior = direction*(previous['macd']-previous['macd_signal'])
        strength += (10 if prior<=0 else 5) if difference>0 else 0
        strength += 5 if ratio>1.5 else 3 if ratio>1.2 else 0
    checks = dict(adx=row['adx']>=policy['adx'], volume=average_volume>0 and ratio>=policy['volume'],
                  rsi=policy['rsi_low']<=row['rsi']<=policy['rsi_high'], ema=bool(direction),
                  roc=bool(direction) and momentum>policy['roc'],
                  dmi=bool(direction) and direction*(row['plus_di']-row['minus_di'])>0,
                  strength=strength>=60)
    passed = all(checks.values())
    if passed:
        calculate_atr_based_levels(float(row['close']), float(row['atr']), 'BUY' if direction==1 else 'SELL', timeframe)
    return dict(passed=passed, direction=direction, strength=strength, checks=checks, volumeRatio=ratio)


def forward_proxy(frame, index, direction, horizon):
    """Wait one full source bar; observe next N closes within the same session.

    Not a fill, TP/SL, realized return or auction-inclusive outcome. Rejects
    overnight windows and incomplete tails. Caller removes overlapping samples.
    """
    entry, end = index+1, index+1+horizon
    if end >= len(frame):
        return None
    days = [t.astimezone(ISTANBUL).date() for t in frame['close_time'].iloc[index:end+1]]
    if len(set(days)) != 1:
        return None
    return dict(end=end, change=direction*(float(frame.iloc[end]['close'])/float(frame.iloc[entry]['close'])-1)*100)


def summary_stats(values):
    return dict(n=len(values), mean=statistics.mean(values) if values else None,
                median=statistics.median(values) if values else None,
                positivePercent=100*sum(v>0 for v in values)/len(values) if values else None)


def study_symbol(frame, symbol, timeframe, selected_days):
    calculated = add_indicators(frame, timeframe)
    if calculated is None:
        raise ValueError('Indicator calculation unavailable')
    averages = calculated['volume'].rolling(20).mean()
    slots = calculated['source_start'].map(lambda t:t.astimezone(ISTANBUL).strftime('%H:%M'))
    seasonal = calculated['volume'].groupby(slots).transform(lambda s:s.shift(1).rolling(5,min_periods=5).mean())
    dates = sorted(selected_days)
    split = set(dates[len(dates)//2:])
    variants = policies(timeframe)
    records = calculated.to_dict('records')
    stats = {name:dict(events=0, episodes=0, directions=Counter(), byDay=Counter(), byPhase=Counter(),
                       firstFailure=Counter(), independentFailure=Counter(), soleFailure=Counter(),
                       periodEvents=Counter(), proxy=[], earlyProxy=[], lateProxy=[],
                       crossSessionRocEvents=0, scoreBlockedAfterOtherGates=0)
             for name in variants}
    last = {}; last_exit = {}; parity = 0
    phase_volume = defaultdict(list)
    phase_pass = Counter(); phase_total = Counter()
    evaluated = 0
    for index, row in enumerate(records):
        day = row['close_time'].astimezone(ISTANBUL).date()
        if day not in selected_days or index < 999:
            continue
        evaluated += 1
        hour = row['source_start'].astimezone(ISTANBUL).hour
        phase = 'morning' if hour<12 else 'midday' if hour<15 else 'late'
        period = 'later' if day in split else 'earlier'
        phase_total[phase] += 1
        avg = float(averages.iloc[index])
        if avg>0:
            phase_volume[phase].append(float(row['volume']/avg))
            phase_pass[phase] += row['volume']>=avg
        for name, policy in variants.items():
            baseline_volume = float(seasonal.iloc[index]) if policy.get('same_slot') else avg
            result = decision(row, records[index-1], baseline_volume, policy, timeframe)
            if name == 'baseline':
                actual = generate_signal(calculated.iloc[max(0,index-19):index+1], symbol, timeframe, strict=True)
                if bool(actual) != result['passed'] or (actual and
                        (actual['strength'] != result['strength'] or actual['direction'] != ('BUY' if result['direction']==1 else 'SELL'))):
                    raise AssertionError(f'Baseline parity failed {symbol} {timeframe} {row["close_time"]}')
                parity += 1
            stat = stats[name]
            failed = [key for key, value in result['checks'].items() if not value]
            stat['firstFailure'][failed[0] if failed else 'passed'] += 1
            stat['independentFailure'].update(failed)
            if len(failed)==1:
                stat['soleFailure'][failed[0]] += 1
            if failed==['strength']:
                stat['scoreBlockedAfterOtherGates'] += 1
            if not result['passed']:
                continue
            stat['events'] += 1
            stat['directions']['BUY' if result['direction']==1 else 'SELL'] += 1
            stat['byDay'][day.isoformat()] += 1
            stat['byPhase'][phase] += 1
            stat['periodEvents'][period] += 1
            stat['crossSessionRocEvents'] += records[index-10]['close_time'].astimezone(ISTANBUL).date()!=day
            prior = last.get(name)
            last[name] = (index, result['direction'], day)
            if prior == (index-1, result['direction'], day):
                continue
            stat['episodes'] += 1
            proxy = forward_proxy(calculated,index,result['direction'],4 if timeframe=='15m' else 2)
            if proxy is not None and index+1>last_exit.get(name,-1):
                last_exit[name] = proxy['end']
                stat['proxy'].append(proxy['change'])
                stat['lateProxy' if period=='later' else 'earlyProxy'].append(proxy['change'])
    return dict(symbol=symbol, timeframe=timeframe, evaluated=evaluated, parityChecks=parity,
                stats=stats, phaseVolume=phase_volume, phaseVolumePass=phase_pass, phaseTotal=phase_total)


def merge(parts, timeframe, days):
    combined = dict(timeframe=timeframe, days=[d.isoformat() for d in sorted(days)],
                    symbols=len(parts), evaluated=sum(p['evaluated'] for p in parts),
                    parityChecks=sum(p['parityChecks'] for p in parts), policies=policies(timeframe), variants={})
    for name in policies(timeframe):
        rows = [p['stats'][name] for p in parts]
        output = {key:sum(r[key] for r in rows) for key in ('events','episodes','crossSessionRocEvents','scoreBlockedAfterOtherGates')}
        for key in ('directions','byDay','byPhase','firstFailure','independentFailure','soleFailure','periodEvents'):
            total = Counter()
            for r in rows: total.update(r[key])
            output[key] = dict(total)
        for key in ('proxy','earlyProxy','lateProxy'):
            output[key] = summary_stats([v for r in rows for v in r[key]])
        combined['variants'][name] = output
    combined['volumeByPhase'] = {}
    for phase in ('morning','midday','late'):
        values = [v for p in parts for v in p['phaseVolume'][phase]]
        total = sum(p['phaseTotal'][phase] for p in parts)
        combined['volumeByPhase'][phase] = dict(n=total, medianRatio=statistics.median(values),
            passPercent=100*sum(p['phaseVolumePass'][phase] for p in parts)/total)
    return combined


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan',type=Path,required=True)
    parser.add_argument('--cache-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); logging.disable(logging.CRITICAL)
    scan=json.loads(args.scan.read_text(encoding='utf-8-sig'))
    now=datetime.fromisoformat(scan['as_of']); parts=defaultdict(list); days_by_tf={}
    for count,symbol in enumerate(scan['universe']['symbols'],1):
        payloads={tf:json.loads((args.cache_dir/f'{symbol}-{tf}.json').read_text())['payload'] for tf in ('15m','1h')}
        for timeframe in ('15m','1h'):
            payload=payloads[timeframe]
            first=datetime.fromtimestamp(payload['chart']['result'][0]['timestamp'][0],ISTANBUL).date()
            window=dict(start=max(date(2023,1,1),first),end=now.astimezone(ISTANBUL).date(),as_of=now,publication_delay=timedelta(minutes=15))
            frame,_=(prepare_intraday_history(payload,symbol,timeframe,**window) if timeframe=='15m' else
                     prepare_hourly_research_history(payload,payloads['15m'],symbol,**window))
            if timeframe not in days_by_tf:
                counts=Counter(t.astimezone(ISTANBUL).date() for t in frame.iloc[999:]['close_time'])
                eligible=sorted(day for day,n in counts.items() if n==(32 if timeframe=='15m' else 7))
                days_by_tf[timeframe]=set(eligible[-(20 if timeframe=='15m' else 10):])
            part=study_symbol(frame,symbol,timeframe,days_by_tf[timeframe])
            expected=len(days_by_tf[timeframe])*(32 if timeframe=='15m' else 7)
            if part['evaluated']!=expected: raise AssertionError('Unequal study coverage')
            parts[timeframe].append(part)
        print(count,symbol,flush=True)
    result=dict(sourceScan=str(args.scan),asOf=scan['as_of'],productionChanged=False,
        limitations=['current XU100 membership; survivorship bias', 'current vendor snapshot, not point-in-time archive',
                     'interior sessions only; no auctions', 'correlated repeated observations, not independent trades',
                     'forward proxy excludes overnight, fees, spread, slippage and actual fills',
                     'chronological halves are descriptive, not an untouched validation dataset'],
        results={tf:merge(parts[tf],tf,days_by_tf[tf]) for tf in parts})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('Saved',str(args.output),flush=True)


if __name__=='__main__': main()
