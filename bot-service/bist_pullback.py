"""Fixed 1h long-only BIST pullback hypothesis, isolated from active signals.

Input must be observed, calculated hourly research data. A candidate is not a
verified execution or evidence of profitability. No score is invented to compare
with the shared trend engine's score. No network, persistence or registration.
"""
from datetime import timedelta
import math
from numbers import Real

from bist_observation import stamp
from bist_reference import ISTANBUL, session_close
from bist_intraday_history import _grid
from signals import calculate_atr_based_levels

SPEC = dict(id='pullback_recovery', version='bist-hourly-pullback-v1', timeframe='1h',
    direction='BUY', minimumObservedBars=200,
    trend='close > EMA50 > EMA200',
    pullback='prior close < preceding close and abs(prior close - prior EMA20) <= 0.5 prior ATR',
    recovery='close > prior high and close > EMA20 and close > open',
    adxMinimum=20, rsiRange=[40,65], volume='current volume >= mean of prior 20 bars; positive mean',
    risk='unchanged shared 1h ATR stop and reward/risk settings',
    entry='candidate available only after candle close plus publication delay',
    performanceValidated=False)


def next_hourly_start(previous):
    previous = previous.astimezone(ISTANBUL)
    day = previous.date()
    while True:
        for start in _grid(day,'1h'):
            if start > previous:
                return start
        day += timedelta(days=1)
        session_close(day)  # fail closed outside the reviewed calendar


def evaluate_pullback(frame, symbol, *, as_of, publication_delay=timedelta(minutes=15)):
    stamp(as_of)
    if not isinstance(publication_delay,timedelta) or publication_delay<timedelta(0):
        raise ValueError('Expected nonnegative publication delay')
    result=dict(methodId=SPEC['id'],methodVersion=SPEC['version'],symbol=symbol,
        basisTimeframe='1h',decision='unavailable',unavailableReason=None,
        candidate=None,checks={},evidence={},publishable=False)
    def unavailable(reason):
        result['decision']='unavailable'
        result['unavailableReason']=reason
        return result
    if len(frame)<200:
        return unavailable('indicator_history_insufficient')
    required={'source_start','close_time','open','high','low','close','volume','ema20','ema50','ema200','atr','adx','rsi'}
    if not required.issubset(frame.columns):
        return unavailable('missing_columns')
    recent=frame.iloc[-21:]
    times=list(recent['source_start'])
    for i,row in enumerate(recent.to_dict('records')):
        stamp(row['source_start']); stamp(row['close_time'])
        start=row['source_start'].astimezone(ISTANBUL)
        if _grid(start.date(),'1h').get(start)!=row['close_time']:
            return unavailable('not_observed_hourly_grid')
        if i and next_hourly_start(times[i-1])!=times[i]:
            return unavailable('missing_recent_hourly_bar')
        if row['close_time']+publication_delay>as_of:
            return unavailable('awaiting_publication')
        values=[row[k] for k in ('open','high','low','close','volume')]
        if any(not isinstance(v,Real) or isinstance(v,bool) or not math.isfinite(v) for v in values):
            return unavailable('invalid_observed_prices')
        o,h,low,c,v=values
        if not (0<low<=min(o,c)<=max(o,c)<=h and v>=0):
            return unavailable('invalid_observed_prices')
    row,prev,preceding=frame.iloc[-1],frame.iloc[-2],frame.iloc[-3]
    values=[row[k] for k in ('ema20','ema50','ema200','atr','adx','rsi')]+[prev['ema20'],prev['atr']]
    if any(not isinstance(v,Real) or isinstance(v,bool) or not math.isfinite(v) for v in values):
        return unavailable('indicator_unavailable')
    if row['atr']<=0 or prev['atr']<=0:
        return unavailable('invalid_atr')
    mean=float(frame['volume'].iloc[-21:-1].mean())
    checks=dict(trend=bool(row['close']>row['ema50']>row['ema200']),
        pullback=bool(prev['close']<preceding['close'] and abs(prev['close']-prev['ema20'])<=.5*prev['atr']),
        recovery=bool(row['close']>prev['high'] and row['close']>row['ema20'] and row['close']>row['open']),
        adx=bool(row['adx']>=20),rsi=bool(40<=row['rsi']<=65),
        volume=bool(mean>0 and row['volume']>=mean))
    result.update(decision='no_signal',checks=checks,evidence=dict(
        candleClosedAt=stamp(row['close_time']),availableAt=stamp(row['close_time']+publication_delay),
        referencePrice=float(row['close']),previousClose=float(prev['close']),precedingClose=float(preceding['close']),
        previousHigh=float(prev['high']),previousEma20=float(prev['ema20']),previousAtr=float(prev['atr']),
        ema20=float(row['ema20']),ema50=float(row['ema50']),ema200=float(row['ema200']),
        atr=float(row['atr']),adx=float(row['adx']),rsi=float(row['rsi']),
        volume=float(row['volume']),priorVolumeMean20=mean,
        volumeRatio=float(row['volume'])/mean if mean>0 else None))
    if all(checks.values()):
        try:
            levels=calculate_atr_based_levels(float(row['close']),float(row['atr']),'BUY','1h')
        except ValueError:
            return unavailable('invalid_risk_levels')
        result.update(decision='signal',candidate=dict(direction='BUY',scenario='upward_scenario',
            referencePrice=float(row['close']),strength=None,
            reasons=['UPTREND','PULLBACK_TO_EMA20','RECOVERY_ABOVE_PRIOR_HIGH','ADX_SUPPORT','RSI_RANGE','VOLUME_SUPPORT'],
            levels=dict(stopLoss=levels['stop_loss'],targetPrice=levels['target_price'],riskReward=levels['risk_reward'])))
    return result
