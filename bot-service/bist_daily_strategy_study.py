"""Offline, long-only BIST daily hypothesis comparison. Never a live strategy.

Fixed hypotheses, observed-data coverage, next-session entries, no synthetic
bars. Missing-session outcomes are unresolved. Adjusted Yahoo candles support
exploratory simulations, NOT verified fills.
No network, broker, database, production registration, or parameter optimization.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
import json
import logging
from pathlib import Path
import statistics

from bist_reference import ISTANBUL, completed_sessions
from bist_analysis import require_member
from signals import generate_signal
from bist_daily_observed import prepare_observed_history, observed_indicators, SIGNAL_HISTORY

SPEC = {
    'version': 'bist-daily-hypotheses-observed-v2', 'direction': 'long-only',
    'evaluation_sessions': 120, 'warmup_bars': SIGNAL_HISTORY,
    'pullback': 'close > EMA50 > EMA200; prior close within 0.5 prior ATR of prior EMA20; close > prior high and EMA20; RSI 40..65; ADX >=20; volume >= prior 20-bar mean',
    'breakout': 'close > prior 20-bar high and EMA50 > EMA200; ADX >=20; volume >=1.2 times prior 20-bar mean',
    'entry': 'next session open; cancel if more than 1 signal ATR away from signal close or zero volume / flat bar',
    'exit': '2.5 signal ATR stop, 2R target, 20 sessions maximum; stop first if both touched; gaps exit at open',
    'commission_bps_each_side': 10,
    'slippage_bps_each_side': [5, 15, 30],
    'portfolio': 'one position per symbol/strategy; no shared-capital portfolio modeled',
    'short_signals': 'counted for baseline diagnostics, never simulated as executable shorts',
}


def features(frame):
    result = observed_indicators(frame)
    if result is None:
        raise ValueError('Indicators unavailable')
    result['prior_high20'] = result['high'].shift(1).rolling(20).max()
    result['prior_volume20'] = result['volume'].shift(1).rolling(20).mean()
    return result


def candidates(frame, i, symbol):
    row, previous = frame.iloc[i], frame.iloc[i-1]
    baseline = generate_signal(frame.iloc[max(0, i-19):i+1], symbol, '1d', strict=True)
    trend = row['close'] > row['ema50'] > row['ema200']
    pullback = dict(trend=trend,
        pullback=abs(previous['close']-previous['ema20']) <= .5*previous['atr'],
        recovery=row['close'] > previous['high'] and row['close'] > row['ema20'],
        rsi=40 <= row['rsi'] <= 65, adx=row['adx'] >= 20,
        volume=row['prior_volume20'] > 0 and row['volume'] >= row['prior_volume20'])
    breakout = dict(trend=trend, breakout=row['close'] > row['prior_high20'],
        adx=row['adx'] >= 20,
        volume=row['prior_volume20'] > 0 and row['volume'] >= 1.2*row['prior_volume20'])
    return {'baseline': bool(baseline and baseline['direction']=='BUY'),
            'pullback': bool(all(pullback.values())), 'breakout': bool(all(breakout.values()))}, {
        'pullback': [k for k,v in pullback.items() if not v],
        'breakout': [k for k,v in breakout.items() if not v],
        'baselineSell': bool(baseline and baseline['direction']=='SELL')}


def executable_proxy(row):
    # A daily candle cannot establish actual order-book liquidity.
    return row['volume'] > 0 and row['high'] > row['low']


def exit_trigger(row, stop, target, held):
    if not executable_proxy(row):
        return None
    if row['open'] <= stop:
        return float(row['open']), 'gap_stop'
    if row['open'] >= target:
        return float(row['open']), 'gap_target'
    if row['low'] <= stop:
        return stop, 'ambiguous_stop_first' if row['high'] >= target else 'stop'
    if row['high'] >= target:
        return target, 'target'
    if held >= 20:
        return float(row['close']), 'time'
    return None


def simulate(frame, flags, start, slip_bps):
    """One position; candidate after today's close can enter only tomorrow."""
    trades, counts = [], Counter()
    slip, fee = slip_bps/10000, SPEC['commission_bps_each_side']/10000
    position = None
    for i in range(start+1, len(frame)):
        row = frame.iloc[i]
        if 'session_ordinal' in frame and row['session_ordinal'] != frame.iloc[i-1]['session_ordinal']+1:
            if position is not None:
                counts['unresolved_gap_positions'] += 1
                position = None
            if flags[i-1]: counts['gap_entry_skipped'] += 1
            # Never infer an entry, stop or target through missing evidence.
            continue
        if position is None and flags[i-1]:
            signal = frame.iloc[i-1]
            if (not executable_proxy(row) or
                    abs(row['open']-signal['close']) > signal['atr']):
                counts['cancelled_entry'] += 1
                continue
            fill = float(row['open'])*(1+slip)
            stop, target = fill-2.5*signal['atr'], fill+5*signal['atr']
            if stop <= 0:
                counts['invalid_risk'] += 1
                continue
            position = dict(entry=fill, stop=float(stop), target=float(target), index=i,
                            signalDate=str(signal['session_date']), entryDate=str(row['session_date']))
            counts['entered'] += 1
        if position is not None:
            trigger = exit_trigger(row, position['stop'], position['target'], i-position['index']+1)
            if trigger is None:
                if not executable_proxy(row): counts['unverifiable_exit_bars'] += 1
                continue
            raw, reason = trigger
            fill = raw*(1-slip)
            net = fill*(1-fee)/(position['entry']*(1+fee))-1
            trades.append(dict(signalDate=position['signalDate'], entryDate=position['entryDate'],
                exitDate=str(row['session_date']), heldSessions=i-position['index']+1,
                entryPrice=position['entry'], exitPrice=fill, stop=position['stop'], target=position['target'],
                netPercent=net*100, reason=reason))
            position = None
    counts['open_at_end'] = int(position is not None)
    counts['last_bar_candidate_unentered'] = int(flags[-1] and position is None)
    return trades, dict(counts)


def metrics(trades):
    values = [t['netPercent'] for t in trades]
    gains, losses = sum(v for v in values if v>0), -sum(v for v in values if v<0)
    return dict(closedTrades=len(values), meanNetPercent=statistics.mean(values) if values else None,
        medianNetPercent=statistics.median(values) if values else None,
        positivePercent=100*sum(v>0 for v in values)/len(values) if values else None,
        profitFactor=gains/losses if losses else None,
        meanHoldingSessions=statistics.mean(t['heldSessions'] for t in trades) if trades else None)


def filter_flags(frame, flags, market_states):
    """Exact-session context only. Unknown data never becomes a bearish state."""
    result=list(flags); counts=Counter()
    for i,selected in enumerate(flags):
        if not selected: continue
        state=market_states.get(str(frame.iloc[i]['session_date']))
        counts['unknown' if state is None else 'allowed' if state else 'blocked'] += 1
        result[i] = state is True
    return result,dict(counts)


def run(scan, cache, *, market_states=None):
    as_of = datetime.fromisoformat(scan['as_of'])
    end = as_of.astimezone(ISTANBUL).date()
    sessions = sorted(completed_sessions(date(2026,1,1), end, as_of=as_of, publication_delay=timedelta(minutes=15)))
    days = sessions[-SPEC['evaluation_sessions']:]
    if len(days)!=SPEC['evaluation_sessions']: raise ValueError('Too few evaluation sessions')
    excluded, accepted, results = [], [], []
    for symbol in scan['universe']['symbols']:
        require_member(scan['universe'], symbol)
        path = cache/f'{symbol}-1d.json'
        data = path.read_bytes()
        payload = json.loads(data)['payload']
        try:
            first = datetime.fromtimestamp(payload['chart']['result'][0]['timestamp'][0], ISTANBUL).date()
            frame = prepare_observed_history(payload,symbol,start=max(date(2023,1,1), first),end=end,
                as_of=as_of,publication_delay=timedelta(minutes=15))
            indices = [i for i,d in enumerate(frame['session_date']) if d in days]
            indices = [i for i in indices if i >= SPEC['warmup_bars']-1]
            if not indices:
                raise ValueError('Daily strategy EMA200 unavailable; partial indicator analysis remains possible')
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            excluded.append(dict(symbol=symbol,reason=str(exc)))
            continue
        calculated = features(frame)
        flags = {name:[False]*len(frame) for name in ('baseline','pullback','breakout')}
        failures = {'pullback':Counter(), 'breakout':Counter()}; sells=0
        for i in indices:
            choices, diagnostic = candidates(calculated,i,symbol)
            for name, selected in choices.items(): flags[name][i]=selected
            for name in failures: failures[name].update(diagnostic[name])
            sells += diagnostic['baselineSell']
        accepted.append(dict(symbol=symbol,bars=len(frame),evaluatedBars=len(indices),
            missingSessions=frame.attrs['missing_sessions'],
            sha256=hashlib.sha256(data).hexdigest(),baselineSellEvents=sells))
        for name, selected in flags.items():
            original_count=sum(selected)
            market_counts={}
            if market_states is not None:
                selected,market_counts=filter_flags(calculated,selected,market_states)
            for cost in SPEC['slippage_bps_each_side']:
                trades, counts = simulate(calculated,selected,indices[0],cost)
                results.append(dict(symbol=symbol,strategy=name,slippageBps=cost,
                    candidateBars=sum(selected),unfilteredCandidateBars=original_count,
                    marketFilterCounts=market_counts,failures=dict(failures.get(name,{})),trades=trades,counts=counts))
        print(symbol,flush=True)
    aggregates=[]
    midpoint=str(days[len(days)//2])
    for name in ('baseline','pullback','breakout'):
        for cost in SPEC['slippage_bps_each_side']:
            rows=[r for r in results if r['strategy']==name and r['slippageBps']==cost]
            trades=[t for r in rows for t in r['trades']]
            counts=Counter()
            for r in rows: counts.update(r['counts'])
            aggregates.append(dict(strategy=name,slippageBps=cost,**metrics(trades),counts=dict(counts),
                candidateBars=sum(r['candidateBars'] for r in rows),
                earlier=metrics([t for t in trades if t['entryDate']<midpoint]),
                later=metrics([t for t in trades if t['entryDate']>=midpoint]),
                symbolsWithTrades=sum(bool(r['trades']) for r in rows)))
    return dict(spec=SPEC,asOf=scan['as_of'],period=[str(days[0]),str(days[-1])],
        periodSplit=midpoint,accepted=accepted,excluded=excluded,aggregates=aggregates,details=results,
        limitations=['Exploratory adjusted-price OHLC simulation; NOT verified trading performance',
          'Current XU100 membership and vendor snapshot: survivorship and revision bias',
          'Variable per-symbol coverage; indicators count observed bars; no synthetic history',
          'Positions crossing missing sessions are unresolved, not wins or losses',
          'No real spread, historical price-band/tick-size, auction, suspension or queue evidence',
          'Daily-bar intrabar sequence unknown: stop-first convention, no inferred exact touch time',
          'Signal available after daily publication; next-session open is a modeled fill, not observed execution',
          'No portfolio equity/drawdown inference: overlapping symbols have no shared capital model',
          'Chronological halves descriptive, not untouched validation; open trades excluded from closed metrics',
          'Optional market context restricts new entries only; baseline SELL events are not simulated'],
        productionChanged=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan',type=Path,required=True)
    parser.add_argument('--cache-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); logging.disable(logging.CRITICAL)
    result=run(json.loads(args.scan.read_text(encoding='utf-8-sig')),args.cache_dir)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')


if __name__=='__main__': main()
