"""Offline current-snapshot sensitivity, NOT an enabled history policy.

Compare the observed post-gap suffix (and its last 1000 bars) with three
estimated histories of up to 2000 available bars. The missing candle's true values are unknown.
Cross-interval volume substitutions are a separate experimental axis; originals
are immutable. No estimates are suitable for backtesting or outcome evidence.
"""
from datetime import datetime, timedelta, timezone
import math

import pandas as pd

from bist_gap_experiment import INDICATORS, METHODS, compare
from bist_intraday_history import FIELDS, _grid, audit_intraday
from bist_intraday_compare import compare_intervals
from bist_reference import ISTANBUL
from indicators import add_indicators
from signals import generate_signal, calculate_atr_based_levels


def history_variants(payload, symbol, **window):
    audit, observed = audit_intraday(payload, symbol, '1h', **window)
    source = payload['chart']['result'][0]
    if not source['timestamp']:
        raise ValueError('No source history')
    first = datetime.fromtimestamp(source['timestamp'][0], ISTANBUL)
    slots = {}
    day = window['start']
    while day <= window['end']:
        slots.update({t: end for t, end in _grid(day, '1h').items()
                      if t >= first and end <= window['as_of'] - window['publication_delay']})
        day += timedelta(days=1)
    selected = sorted(slots)[-2000:]
    if len(selected) < 1002:
        raise ValueError('Experiment needs a gap, a neighbour and 1000 real later bars')
    if any(datetime.fromisoformat(t) >= selected[0] for t in audit['unexpected']):
        raise ValueError('Unexpected source rows in experiment window')
    observed_starts = set(observed['source_start'])
    gaps = [t for t in selected if t not in observed_starts]
    if len(gaps) != 1:
        raise ValueError('Experiment requires exactly one interior gap')
    gap = gaps[0]
    pos = selected.index(gap)
    if pos == 0 or len(selected) - pos - 1 < 1000:
        raise ValueError('Gap requires a neighbour and at least 1000 later real bars')
    frame = observed.set_index('source_start', drop=False).reindex(pd.DatetimeIndex(selected))
    suffix = frame.loc[frame.index > gap].copy()
    suffix['synthetic'] = False
    variants = {'observed_suffix': suffix, 'observed_1000': suffix.tail(1000).copy()}
    for method in METHODS:
        weight = {'previous': 0., 'next': 1., 'midpoint': .5}[method]
        estimated = frame.copy()
        estimated['synthetic'] = False
        for field in FIELDS:
            estimated.loc[gap, field] = (frame.iloc[pos-1][field]*(1-weight)
                                          + frame.iloc[pos+1][field]*weight)
        estimated.loc[gap, 'source_start'] = gap
        estimated.loc[gap, 'close_time'] = slots[gap].astimezone(timezone.utc)
        estimated.loc[gap, 'synthetic'] = True
        variants['estimated_long_' + method] = estimated
    for value in variants.values():
        value['close_time'] = pd.to_datetime(value['close_time'], utc=True)
        value.index = pd.DatetimeIndex(value['close_time'], name='time')
        value.attrs.update(production_ready=False, outcome_evidence_allowed=False)
    return variants, {'gap': gap.isoformat(), 'observed_suffix_bars': len(suffix),
                      'long_history_bars': len(selected),
                      'earlier_defects_outside_window': sum(datetime.fromisoformat(t) < selected[0]
                          for k in ('invalid', 'missing', 'unexpected') for t in audit[k]),
                      'missing_candle_truth_known': False}


def snapshot(frame, symbol):
    calculated = add_indicators(frame, '1h')
    if calculated is None:
        raise ValueError('Indicator calculation failed')
    row = calculated.iloc[-1]
    values = {key: float(row[key]) for key in INDICATORS}
    if not all(math.isfinite(v) for v in values.values()):
        raise ValueError('Nonfinite indicator')
    signal = generate_signal(calculated, symbol, '1h', strict=True)
    return {'bars': len(calculated), 'indicators': values, 'price': float(row['close']),
            'signal': None if signal is None else {key: signal[key] for key in ('direction', 'strength')},
            'hypothetical_levels': {direction: calculate_atr_based_levels(
                float(row['close']), values['atr'], direction, '1h') for direction in ('BUY', 'SELL')}}


def experiment(hourly, fifteen, symbol, **window):
    frames, details = history_variants(hourly, symbol, **window)
    evidence = compare_intervals(fifteen, hourly, symbol, as_of=window['as_of'],
                                 publication_delay=window['publication_delay'])
    mismatches = [r for r in evidence['comparisons']
                  if r['scope'] == 'interior' and r['status'] == 'mismatch']
    if any(r['fields'] != ['volume'] for r in mismatches):
        raise ValueError('Unresolved cross-interval price mismatch')
    groups = {'source_volume': {key: snapshot(value, symbol) for key, value in frames.items()}}
    if mismatches:
        corrected = {}
        for key, value in frames.items():
            altered = value.copy()
            for mismatch in mismatches:
                stamp = datetime.fromisoformat(mismatch['source_start'])
                altered.loc[altered['source_start'] == stamp, 'volume'] = mismatch['aggregated_15m']['volume']
            corrected[key] = snapshot(altered, symbol)
        groups['observed_15m_volume'] = corrected
    comparisons = {group: {key: compare(values['observed_suffix'], value)
                           for key, value in values.items() if key != 'observed_suffix'}
                   for group, values in groups.items()}
    volume_effect = ({key: compare(groups['source_volume'][key], value)
                      for key, value in groups['observed_15m_volume'].items()}
                     if 'observed_15m_volume' in groups else {})
    return dict(details, symbol=symbol, groups=groups, comparisons=comparisons,
                volume_effect=volume_effect, volume_mismatches=mismatches,
                interior_hours_cross_checked=evidence['interior_compared'],
                production_ready=False, scope='latest_snapshot_not_backtest')


def summarize(results):
    good = [r for r in results if 'comparisons' in r]
    comparisons = [c for r in good for group in r['comparisons'].values() for c in group.values()]
    relative_ema = [abs(v['indicators']['ema200'] - group['observed_suffix']['indicators']['ema200']) /
                    abs(group['observed_suffix']['indicators']['ema200'])
                    for r in good for group in r['groups'].values() for v in group.values()]
    by_variant = {}
    for key in ('observed_1000', *('estimated_long_' + m for m in METHODS)):
        pairs = [(r['groups']['source_volume']['observed_suffix'], r['groups']['source_volume'][key])
                 for r in good]
        diffs = [compare(a, b) for a, b in pairs]
        by_variant[key] = {
            'symbols': len(pairs), 'changed_signals': sum(not c['signal_equal'] for c in diffs),
            'max_ema200_relative_delta': max((abs(a['indicators']['ema200']-b['indicators']['ema200']) /
                                             abs(a['indicators']['ema200']) for a, b in pairs), default=None),
            'max_level_relative_delta': max((c['max_level_relative_delta'] for c in diffs), default=None)}
    return {'symbols_compared': len(good), 'errors': len(results)-len(good), 'by_variant': by_variant,
            'changed_signal_comparisons': sum(not c['signal_equal'] for c in comparisons),
            'symbols_with_any_signal': sum(any(v['signal'] is not None for group in r['groups'].values()
                                               for v in group.values()) for r in good),
            'max_ema200_relative_delta': max(relative_ema, default=None),
            'max_level_relative_delta': max((c['max_level_relative_delta'] for c in comparisons), default=None),
            'max_indicator_absolute_deltas': {k: max((c['indicator_absolute_deltas'][k] for c in comparisons),
                                                     default=None) for k in INDICATORS},
            'volume_mismatch_symbols': [r['symbol'] for r in good if r['volume_mismatches']],
            'volume_changed_signal_comparisons': sum(not c['signal_equal'] for r in good for c in r['volume_effect'].values()),
            'production_ready': False}


def main():
    import argparse
    import json
    import re
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--coverage', type=Path, required=True)
    parser.add_argument('--cache-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    coverage = json.loads(args.coverage.read_text(encoding='utf-8'))
    clock = datetime.fromisoformat(coverage['as_of'])
    results = []
    for symbol in coverage['universe']['symbols']:
        if not isinstance(symbol, str) or not re.fullmatch(r'[A-Z0-9]{3,12}', symbol):
            raise ValueError('Invalid cached universe symbol')
        try:
            p = {i: json.loads((args.cache_dir/f'{symbol}-{i}.json').read_text(encoding='utf-8'))['payload']
                 for i in ('15m', '1h')}
            first = p['1h']['chart']['result'][0]['timestamp'][0]
            result = experiment(p['1h'], p['15m'], symbol,
                start=datetime.fromtimestamp(first, ISTANBUL).date(), end=clock.astimezone(ISTANBUL).date(),
                as_of=clock, publication_delay=timedelta(minutes=15))
        except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
            result = {'symbol': symbol, 'error_type': type(exc).__name__, 'reason': str(exc)[:160]}
        results.append(result)
        print(len(results), symbol, result.get('error_type', 'compared'), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'as_of': clock.isoformat(), 'summary': summarize(results),
                                      'results': results}, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
