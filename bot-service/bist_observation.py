"""BIST research observations, deliberately separate from publishable signals.

Reference prices are closed-candle prices, not executable quotes. SELL means a
downward technical scenario, not evidence that a stock may be shorted.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import re

from bist_market_policy import require_bist_timeframe

SCHEMA = 'bist-research-observation-v1'


def stamp(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Expected aware datetime')
    return value.astimezone(timezone.utc).isoformat()


def identifier(observation):
    body = {k: v for k, v in observation.items() if k not in ('observationId', 'analyzedAt')}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def validate_observation(value):
    if (value.get('schema') != SCHEMA or value.get('venue') != 'bist'
            or value.get('market') != 'equity' or value.get('currency') != 'TRY'
            or value.get('publishable') is not False or value.get('outcomeEvidenceAllowed') is not False):
        raise ValueError('Invalid BIST research identity or permissions')
    require_bist_timeframe(value['timeframe'])
    if not isinstance(value['symbol'], str) or not re.fullmatch(r'[A-Z0-9]{3,12}', value['symbol']):
        raise ValueError('Invalid equity symbol')
    expected_scope = f"bist:equity:TRY:{value['symbol']}:{value['timeframe']}"
    if value['scopeKey'] != expected_scope:
        raise ValueError('Invalid BIST scope')
    closed = datetime.fromisoformat(value['candleClosedAt'])
    analyzed = datetime.fromisoformat(value['analyzedAt'])
    stamp(closed); stamp(analyzed)
    if closed > analyzed:
        raise ValueError('Analysis predates closed candle')
    price = value['referencePrice']['value']
    if (value['referencePrice']['kind'] != 'closed_candle' or isinstance(price, bool)
            or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0):
        raise ValueError('Invalid reference price')
    candidate = value['candidate']
    if value['decision'] not in ('signal', 'no_signal', 'partial') or (candidate is None) != (value['decision'] != 'signal'):
        raise ValueError('Invalid analysis decision')
    if value['decision']=='partial' and value['history'].get('signalEvaluationAvailable') is not False:
        raise ValueError('Partial analysis must declare unavailable signal evaluation')
    if candidate is not None:
        if candidate['direction'] not in ('BUY', 'SELL') or type(candidate['strength']) is not int or not 0 <= candidate['strength'] <= 100:
            raise ValueError('Invalid technical direction or strength')
        expected = 'upward_scenario' if candidate['direction'] == 'BUY' else 'downward_scenario'
        if candidate['scenario'] != expected:
            raise ValueError('Invalid equity scenario')
        stop, target = candidate['levels']['stopLoss'], candidate['levels']['targetPrice']
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in (stop, target)):
            raise ValueError('Invalid scenario levels')
        if not (stop < price < target if candidate['direction'] == 'BUY' else target < price < stop):
            raise ValueError('Invalid directional levels')
    if value['observationId'] != identifier(value):
        raise ValueError('Observation fingerprint mismatch')
    # Reject NaN/Infinity anywhere in nested provenance or analysis data.
    json.dumps(value, allow_nan=False)


def build_observation(*, symbol, timeframe, as_of, row, signal, history, strategy, universe,
                      volume_average=None):
    if signal is not None and (signal['symbol'] != symbol or signal['timeframe'] != timeframe
                               or float(signal['price']) != float(row['close'])):
        raise ValueError('Signal does not match the analyzed instrument or candle price')
    candidate = None if signal is None else {
        'direction': signal['direction'], 'strength': int(signal['strength']),
        'scenario': 'upward_scenario' if signal['direction'] == 'BUY' else 'downward_scenario',
        'reasons': deepcopy(signal['reason']), 'levels': {
            'stopLoss': float(signal['stop_loss']), 'targetPrice': float(signal['target_price']),
            'riskReward': float(signal['risk_reward'])}}
    value = dict(schema=SCHEMA, venue='bist', market='equity', currency='TRY', symbol=symbol,
        timeframe=timeframe, scopeKey=f'bist:equity:TRY:{symbol}:{timeframe}',
        analyzedAt=stamp(as_of), candleClosedAt=stamp(row['close_time']),
        referencePrice={'kind': 'closed_candle', 'value': float(row['close']), 'source': 'yahoo_chart_research'},
        decision=('partial' if history.get('signalEvaluationAvailable') is False else 'no_signal') if signal is None else 'signal', candidate=candidate,
        indicators={key: float(row[key]) if math.isfinite(float(row[key])) else None for key in ('ema20', 'ema50', 'ema200', 'rsi', 'atr',
            'adx', 'plus_di', 'minus_di', 'macd', 'macd_signal', 'macd_hist', 'roc', 'volume')},
        history=deepcopy(history), strategy=deepcopy(strategy), universe=deepcopy(universe),
        publishable=False, outcomeEvidenceAllowed=False)
    if volume_average is not None:
        average = float(volume_average)
        if not math.isfinite(average) or average < 0:
            raise ValueError('Invalid observed average volume')
        value['indicators']['volumeMean20'] = average
        value['indicators']['volumeRatio'] = float(row['volume']) / average if average > 0 else None
        value['indicatorContext'] = {'volumeMeanBars': 20, 'volumeMeanIncludesCurrentCandle': True}
    value['observationId'] = identifier(value)
    validate_observation(value)
    return value
