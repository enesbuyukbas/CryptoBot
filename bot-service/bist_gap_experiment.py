"""Offline sensitivity experiment; never enables gap filling in production.

Neighbour-based estimates use later historical observations, so they must not
be used as point-in-time backtest evidence or TP/SL outcome evidence.
"""
from copy import deepcopy
from datetime import datetime
import math

from bist_daily_audit import audit_daily
from bist_daily_history import prepare_daily_history
from bist_reference import ISTANBUL, completed_sessions
from indicators import add_indicators
from signals import generate_signal, calculate_atr_based_levels

METHODS = ('previous', 'next', 'midpoint')
FIELDS = ('open', 'high', 'low', 'close', 'volume')
INDICATORS = ('ema20', 'ema50', 'ema200', 'rsi', 'atr', 'adx', 'plus_di',
              'minus_di', 'macd', 'macd_signal', 'macd_hist', 'roc')


def estimate_one_day(payload, symbol, gap, method, *, artificial=False, **window):
    if method not in METHODS:
        raise ValueError('Unknown experimental method')
    audit = audit_daily(payload, symbol, **window)
    if any(audit[key] for key in ('missing_sessions', 'unexpected_sessions', 'adjustment_unknown')):
        raise ValueError('Other history defects must be resolved first')
    expected_invalid = [] if artificial else [gap.isoformat()]
    if audit['invalid_sessions'] != expected_invalid:
        raise ValueError('Experiment requires exactly one invalid session, or a complete control')
    sessions = list(completed_sessions(**window))
    if gap not in sessions:
        raise ValueError('Gap must be a completed session')
    position = sessions.index(gap)
    if position == 0 or len(sessions) - position - 1 < 200:
        raise ValueError('Gap must have neighbours and at least 200 later completed sessions')
    result = deepcopy(payload)
    source = result['chart']['result'][0]
    positions = {datetime.fromtimestamp(t, ISTANBUL).date(): i for i, t in enumerate(source['timestamp'])}
    # Only neighbour session rows, not arbitrary adjacent vendor rows.
    before, index, after = [positions[day] for day in (sessions[position-1], gap, sessions[position+1])]
    quote = source['indicators']['quote'][0]
    adjusted = source['indicators']['adjclose'][0]['adjclose']
    weight = {'previous': 0.0, 'next': 1.0, 'midpoint': .5}[method]
    # Interpolate in adjusted price space, then map through an estimated factor.
    # This avoids blending split/dividend-inconsistent price scales.
    factors = [adjusted[j] / quote['close'][j] for j in (before, after)]
    factor = factors[0]*(1-weight) + factors[1]*weight
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError('Invalid neighbour adjustment factors')
    for key in FIELDS:
        left, right = quote[key][before], quote[key][after]
        quote[key][index] = (left*(1-weight)+right*weight if key == 'volume' else
            (left*factors[0]*(1-weight)+right*factors[1]*weight)/factor)
    adjusted[index] = quote['close'][index] * factor
    return result


def snapshot(payload, symbol, **window):
    frame = prepare_daily_history(payload, symbol, **window)
    calculated = add_indicators(frame, '1d')
    if calculated is None:
        raise ValueError('Indicator calculation failed')
    row = calculated.iloc[-1]
    values = {key: float(row[key]) for key in INDICATORS}
    if not all(math.isfinite(value) for value in values.values()):
        raise ValueError('Nonfinite indicator')
    signal = generate_signal(calculated, symbol, '1d', strict=True)
    return {'indicators': values, 'price': float(row['close']),
            'signal': None if signal is None else {key: signal[key] for key in ('direction', 'strength')},
            'hypothetical_levels': {direction: calculate_atr_based_levels(float(row['close']), values['atr'], direction, '1d')
                                    for direction in ('BUY', 'SELL')}}


def compare(reference, candidate):
    return {'signal_equal': reference['signal'] == candidate['signal'],
            'indicator_absolute_deltas': {key: abs(reference['indicators'][key]-candidate['indicators'][key]) for key in INDICATORS},
            'max_level_relative_delta': max(abs(reference['hypothetical_levels'][d][k]-candidate['hypothetical_levels'][d][k]) /
                reference['hypothetical_levels'][d][k] for d in ('BUY','SELL') for k in ('stop_loss','target_price'))}


def experiment(payload, symbol, gap, *, artificial=False, **window):
    variants = {method: snapshot(estimate_one_day(payload, symbol, gap, method,
                artificial=artificial, **window), symbol, **window) for method in METHODS}
    baseline = snapshot(payload, symbol, **window) if artificial else None
    comparisons = ({method: compare(baseline, value) for method, value in variants.items()} if artificial else
                   {method: compare(variants['midpoint'], value) for method, value in variants.items() if method != 'midpoint'})
    return {'symbol': symbol, 'gap': gap.isoformat(), 'control_with_known_truth': artificial,
            'baseline': baseline, 'variants': variants, 'comparisons': comparisons,
            'synthetic_used_for_research_only': True, 'production_ready': False}


def summarize_experiments(results):
    summary = {'errors': sum('error_type' in row for row in results), 'production_ready': False}
    for control, label in ((True, 'known_truth_controls'), (False, 'missing_day_sensitivity')):
        rows = [row for row in results if 'comparisons' in row and row['control_with_known_truth'] == control]
        comparisons = [value for row in rows for value in row['comparisons'].values()]
        ema_relative = []
        for row in rows:
            reference = row['baseline'] if control else row['variants']['midpoint']
            ema_relative.extend(abs(value['indicators']['ema200']-reference['indicators']['ema200']) /
                                abs(reference['indicators']['ema200']) for value in row['variants'].values())
        summary[label] = {'symbols': len(rows),
            'symbols_with_any_signal': sum(any(v['signal'] is not None for v in row['variants'].values())
                                          or (control and row['baseline']['signal'] is not None) for row in rows),
            'changed_signal_comparisons': sum(not c['signal_equal'] for c in comparisons),
            'max_level_relative_delta': max((c['max_level_relative_delta'] for c in comparisons), default=None),
            'max_ema200_relative_delta': max(ema_relative, default=None),
            'max_indicator_absolute_deltas': {key: max((c['indicator_absolute_deltas'][key] for c in comparisons),
                default=None) for key in INDICATORS}}
    return summary


def main():
    import argparse
    import json
    import time
    from pathlib import Path
    from datetime import date, timedelta, timezone
    import requests

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--coverage', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    coverage = json.loads(args.coverage.read_text(encoding='utf-8'))
    gap = date(2024,4,9)
    selected = [(row['symbol'], row['status'] == 'indicators_ready') for row in coverage['results']
                if row['status'] == 'indicators_ready' or (row.get('reasons') == ['invalid_sessions']
                and row.get('invalid_sessions') == [gap.isoformat()])]
    as_of = datetime.now(timezone.utc)
    window = dict(start=date(2023,1,1), end=as_of.astimezone(ISTANBUL).date(), as_of=as_of,
                  publication_delay=timedelta(minutes=15))
    results = []
    report = {'as_of': as_of.isoformat(), 'selected': len(selected), 'results': results,
              'production_ready': False, 'comparison_scope': 'latest_snapshot_not_backtest'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        session.headers['User-Agent'] = 'CryptoBot-local-research/1.0'
        for symbol, control in selected:
            stop = False
            try:
                response = session.get('https://query1.finance.yahoo.com/v8/finance/chart/'+symbol+'.IS',
                    params={'interval':'1d','range':'5y','events':'div,splits'},timeout=20)
                response.raise_for_status()
                result = experiment(response.json(),symbol,gap,artificial=control,**window)
            except requests.HTTPError as exc:
                result = {'symbol':symbol,'error_type':'HTTPError','status':exc.response.status_code}
                stop = exc.response.status_code in (401,403,429)
            except (ValueError, KeyError, IndexError, TypeError, requests.RequestException) as exc:
                result = {'symbol':symbol,'error_type':type(exc).__name__,'reason':str(exc)[:150]}
            results.append(result)
            args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')
            print(len(results),symbol,'error' if 'error_type' in result else 'compared',flush=True)
            if stop:
                break
            time.sleep(1)
    report['summary'] = summarize_experiments(results)
    args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')


if __name__ == '__main__':
    main()
