"""BIST-only observed-bar research policy. Missing sessions are never invented.

Indicators count observed candles, not elapsed sessions. This is distinct from
complete-session indicators and is explicitly recorded in the history metadata.
"""
from datetime import datetime
import math
import pandas as pd
import talib

from bist_daily_audit import audit_daily
from bist_daily_history import PRICE_POLICY
from bist_reference import ISTANBUL, completed_sessions

VERSION = 'bist-daily-observed-bars-v1'
SIGNAL_HISTORY = 200  # Actual EMA200 availability, not a 750-bar warm-up gate.


def prepare_observed_history(payload, symbol, *, start, end, as_of, publication_delay):
    audit = audit_daily(payload, symbol, start=start, end=end, as_of=as_of,
                        publication_delay=publication_delay)
    if audit['unexpected_sessions']:
        raise ValueError('Unexpected daily session dates')
    expected = completed_sessions(start,end,as_of=as_of,publication_delay=publication_delay)
    rejected = set(audit['invalid_sessions'] + audit['adjustment_unknown'])
    source = payload['chart']['result'][0]
    quote = source['indicators']['quote'][0]
    adjusted = source['indicators'].get('adjclose',[{}])[0].get('adjclose',[])
    selected = [(i,datetime.fromtimestamp(t,ISTANBUL).date()) for i,t in enumerate(source['timestamp'])]
    selected = [(i,d) for i,d in selected if d in expected and d.isoformat() not in rejected][-2000:]
    if not selected:
        raise ValueError('No observed valid closed daily candles')
    anchor = adjusted[selected[-1][0]]/quote['close'][selected[-1][0]]
    if not math.isfinite(anchor) or anchor<=0:
        raise ValueError('Invalid adjustment anchor')
    ordinals={day:i for i,day in enumerate(sorted(expected))}
    rows=[]
    for i,day in selected:
        factor=adjusted[i]/quote['close'][i]/anchor
        if not math.isfinite(factor) or factor<=0 or any(not math.isfinite(quote[k][i]*factor) or quote[k][i]*factor<=0 for k in ('open','high','low','close')):
            raise ValueError('Invalid adjusted observed prices')
        rows.append({**{k:quote[k][i]*factor for k in ('open','high','low','close')},
            'volume':quote['volume'][i], 'close_time':expected[day], 'session_date':day,
            'source_close':quote['close'][i], 'adjustment_factor':factor,
            'session_ordinal':ordinals[day], 'synthetic':False})
    frame=pd.DataFrame(rows).set_index('close_time',drop=False)
    omitted=sorted(set(audit['missing_sessions']) | rejected)
    frame.attrs.update(policy=VERSION, price_policy=PRICE_POLICY, source='yahoo_chart_research',
        symbol=symbol,currency='TRY',production_ready=False,missing_sessions=omitted,
        latest_session_observed=selected[-1][1]==max(expected),
        indicator_clock='observed_bars_not_elapsed_sessions')
    return frame


def observed_indicators(frame):
    """Compute available indicators; TA-Lib NaN means unavailable, never zero."""
    if talib.get_compatibility()!=0 or any(talib.get_unstable_period(k)!=0 for k in ('EMA','RSI','ATR','ADX','PLUS_DI','MINUS_DI')):
        raise ValueError('Unexpected TA-Lib numerical settings')
    result=frame.copy()
    for key,period in (('ema20',20),('ema50',50),('ema200',200)):
        result[key]=talib.EMA(result['close'],timeperiod=period)
    result['rsi']=talib.RSI(result['close'],timeperiod=14)
    result['roc']=talib.ROC(result['close'],timeperiod=10)
    for key,fn in (('atr',talib.ATR),('adx',talib.ADX),('plus_di',talib.PLUS_DI),('minus_di',talib.MINUS_DI)):
        result[key]=fn(result['high'],result['low'],result['close'],timeperiod=14)
    result['macd'],result['macd_signal'],result['macd_hist']=talib.MACD(result['close'],fastperiod=12,slowperiod=26,signalperiod=9)
    return result
