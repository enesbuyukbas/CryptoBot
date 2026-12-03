"""Opt-in local research policy. Not registered in any live market pipeline.

Consensus is a sensitivity check, not proof of the missing day's true prices.
Estimates must never be used for entries, outcome evidence or historical tests.
"""
from datetime import date
from itertools import combinations
import math

from bist_daily_audit import audit_daily
from bist_daily_history import prepare_daily_history
from bist_gap_experiment import METHODS, INDICATORS, estimate_one_day, experiment

POLICY_VERSION = 'bist-old-single-gap-consensus-v1'
# Explicit engineering limits, not empirically guaranteed error bounds.
PRICE_INDICATOR_RELATIVE_TOLERANCE = 0.0001  # 0.01% of latest close
OSCILLATOR_ABSOLUTE_TOLERANCE = 0.0001
LEVEL_RELATIVE_TOLERANCE = 0.00001  # 0.001%
PRICE_INDICATORS = frozenset(('ema20','ema50','ema200','atr','macd','macd_signal','macd_hist'))


def require_consensus(variants):
    if set(variants) != set(METHODS):
        raise ValueError('All three independent estimates are required')
    for value in variants.values():
        if not math.isfinite(value['price']) or value['price'] <= 0:
            raise ValueError('Invalid reference price')
        if set(value['indicators']) != set(INDICATORS) or not all(math.isfinite(v) for v in value['indicators'].values()):
            raise ValueError('Invalid consensus indicators')
        for direction in ('BUY','SELL'):
            for field in ('stop_loss','target_price'):
                level = value['hypothetical_levels'][direction][field]
                if not math.isfinite(level) or level <= 0:
                    raise ValueError('Invalid consensus levels')
    for left, right in combinations(variants.values(), 2):
        if left['price'] != right['price'] or left['signal'] != right['signal']:
            raise ValueError('Gap estimates disagree on signal or latest price')
        for key in INDICATORS:
            tolerance = (left['price'] * PRICE_INDICATOR_RELATIVE_TOLERANCE if key in PRICE_INDICATORS
                         else OSCILLATOR_ABSOLUTE_TOLERANCE)
            if abs(left['indicators'][key]-right['indicators'][key]) > tolerance:
                raise ValueError('Gap estimates exceed indicator tolerance: '+key)
        for direction in ('BUY','SELL'):
            for field in ('stop_loss','target_price'):
                a, b = (v['hypothetical_levels'][direction][field] for v in (left,right))
                if abs(a-b)/min(a,b) > LEVEL_RELATIVE_TOLERANCE:
                    raise ValueError('Gap estimates exceed level tolerance')


def prepare_research_history(payload, symbol, **window):
    """Accept clean history or one old invalid row after all-pairs consensus.

    The experiment guard requires >=200 subsequent completed sessions. Missing
    rows, multiple gaps, adjustment defects and insufficient history still fail.
    """
    audit = audit_daily(payload, symbol, **window)
    if not audit['invalid_sessions']:
        frame = prepare_daily_history(payload, symbol, **window)
        frame['synthetic'] = False
        frame.attrs['gap_policy'] = {'version': POLICY_VERSION, 'applied': False}
        return frame
    if len(audit['invalid_sessions']) != 1:
        raise ValueError('Single-gap policy rejects multiple invalid sessions')
    gap = date.fromisoformat(audit['invalid_sessions'][0])
    trial = experiment(payload, symbol, gap, **window)
    require_consensus(trial['variants'])
    estimated = estimate_one_day(payload, symbol, gap, 'midpoint', **window)
    frame = prepare_daily_history(estimated, symbol, **window)
    frame['synthetic'] = frame['session_date'] == gap
    # Do not present the invented close as an observed source price.
    frame.loc[frame['synthetic'], 'source_close'] = float('nan')
    frame.attrs['gap_policy'] = {
        'version': POLICY_VERSION, 'applied': True, 'session': gap.isoformat(),
        'method': 'adjusted-space-neighbour-midpoint', 'source_value_observed': False,
        'methods_checked': list(METHODS), 'minimum_later_sessions': 200,
        'price_indicator_relative_tolerance': PRICE_INDICATOR_RELATIVE_TOLERANCE,
        'oscillator_absolute_tolerance': OSCILLATOR_ABSOLUTE_TOLERANCE,
        'level_relative_tolerance': LEVEL_RELATIVE_TOLERANCE,
        'use': 'current_research_analysis_only', 'outcome_evidence_allowed': False}
    return frame
