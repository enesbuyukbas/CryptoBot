"""Pure local BIST analysis from supplied source snapshots. No network/DB I/O.

Daily BIST uses an observed-bar indicator policy; intraday retains its policy.
Signal rules remain shared and unchanged. Output is a separate
research contract, never a Binance candidate or a published trade opportunity.
"""
from datetime import date, datetime
import re

from bist_data_probe import summarize
from bist_hourly_policy import prepare_hourly_research_history
from bist_intraday_history import prepare_intraday_history
from bist_market_policy import require_bist_timeframe
from bist_observation import build_observation, stamp
from bist_reference import ISTANBUL, KAP_URL
from indicator_policy import INDICATOR_CALCULATION_VERSION, minimum_history_bars
from indicators import add_indicators
from bist_daily_observed import prepare_observed_history, observed_indicators, SIGNAL_HISTORY, VERSION
from signals import generate_signal, TIMEFRAME_RISK_SETTINGS, TIMEFRAME_ROC_THRESHOLDS


def require_member(universe, symbol):
    symbols = universe.get('symbols', [])
    if (universe.get('venue') != 'bist' or universe.get('universe') != 'XU100'
            or universe.get('currency') != 'TRY' or universe.get('source_url') != KAP_URL
            or len(symbols) != 100 or any(not isinstance(s, str) or not re.fullmatch(r'[A-Z0-9]{3,12}', s) for s in symbols)
            or len(set(symbols)) != 100 or symbol not in symbols):
        raise ValueError('Expected a member of an explicit KAP BIST100 snapshot')
    retrieved = datetime.fromisoformat(universe['fetched_at'])
    return {'id': 'XU100', 'sourceUrl': KAP_URL, 'retrievedAt': stamp(retrieved),
            'historicalMembershipVerified': False}


def analyze_bist(payload, symbol, timeframe, *, universe, revision, as_of,
                 publication_delay, fifteen=None, allow_old_daily_gap=False):
    require_bist_timeframe(timeframe)
    membership = require_member(universe, symbol)
    stamp(as_of)
    if not isinstance(revision, str) or not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Explicit implementation commit required')
    summarize(payload, symbol, timeframe)
    source = payload['chart']['result'][0]
    if not source['timestamp']:
        raise ValueError('No source candles')
    first = datetime.fromtimestamp(source['timestamp'][0], ISTANBUL).date()
    # Validate source before choosing its first ROW; never skip leading nulls.
    window = dict(start=max(date(2023, 1, 1), first), end=as_of.astimezone(ISTANBUL).date(),
                  as_of=as_of, publication_delay=publication_delay)
    if timeframe == '1d':
        # Legacy flag remains accepted, but never creates estimated daily bars.
        frame = prepare_observed_history(payload, symbol, **window)
    elif timeframe == '1h':
        if fifteen is None:
            raise ValueError('Hourly analysis requires observed 15m volume evidence')
        frame, _ = prepare_hourly_research_history(payload, fifteen, symbol, **window)
    else:
        frame, _ = prepare_intraday_history(payload, symbol, '15m', **window)
    history = {'bars': len(frame), 'minimumBars': SIGNAL_HISTORY if timeframe=='1d' else minimum_history_bars(timeframe),
               'fromClosedAt': stamp(frame.iloc[0]['close_time']),
               'throughClosedAt': stamp(frame.iloc[-1]['close_time']),
               'syntheticPriceRows': int(frame['synthetic'].sum()) if 'synthetic' in frame else 0,
               'continuousInteriorOnly': timeframe != '1d',
               'provenance': {k: v for k, v in frame.attrs.items()
                              if k in ('policy', 'price_policy', 'gap_policy', 'hourly_policy')}}
    calculated = observed_indicators(frame) if timeframe=='1d' else add_indicators(frame, timeframe)
    if calculated is None or calculated.empty:
        raise ValueError('BIST indicator calculation failed')
    ready = timeframe!='1d' or (len(frame)>=SIGNAL_HISTORY and frame.attrs['latest_session_observed'])
    if timeframe=='1d':
        history.update(missingSessions=frame.attrs['missing_sessions'],
            indicatorClock=frame.attrs['indicator_clock'], signalEvaluationAvailable=ready,
            analysisStatus='complete' if ready else 'partial',
            unavailableIndicators=[k for k in ('ema20','ema50','ema200','rsi','atr','adx','macd','roc')
                                   if calculated[k].isna().iloc[-1]],
            pendingReason=('latest_daily_candle_unavailable' if not frame.attrs['latest_session_observed']
                           else 'indicator_history_insufficient' if len(frame)<SIGNAL_HISTORY else None),
            latestSessionObserved=frame.attrs['latest_session_observed'])
    signal = generate_signal(calculated, symbol, timeframe, strict=True) if ready else None
    import numpy
    import pandas
    import talib
    strategy = {'id': 'trendiepilot-bist-equity-research', 'implementationRevision': revision,
        'indicatorCalculationVersion': VERSION if timeframe=='1d' else INDICATOR_CALCULATION_VERSION,
        'runtime': {'numpy': numpy.__version__, 'pandas': pandas.__version__, 'talib': talib.__version__},
        'riskSettings': dict(TIMEFRAME_RISK_SETTINGS[timeframe]),
        'rocThreshold': TIMEFRAME_ROC_THRESHOLDS[timeframe]}
    return build_observation(symbol=symbol, timeframe=timeframe, as_of=as_of,
        row=calculated.iloc[-1], signal=signal, history=history, strategy=strategy, universe=membership,
        volume_average=calculated['volume'].tail(20).mean() if len(calculated)>=20 else None)


def analyze_batch(jobs, **settings):
    """One rejected symbol must not stop the rest; no rejected job is a no-signal."""
    for job in jobs:
        try:
            observation = analyze_bist(**job, **settings)
            yield {'status': observation['decision'], 'observation': observation}
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            yield {'status': 'blocked', 'venue': 'bist', 'market': 'equity',
                   'symbol': job.get('symbol'), 'timeframe': job.get('timeframe'),
                   'errorType': type(exc).__name__, 'reason': str(exc)[:200]}
