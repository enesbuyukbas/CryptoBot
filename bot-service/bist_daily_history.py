"""Prepare current-snapshot research history, never order or outcome evidence.

Yahoo OHLC already incorporates splits. AdjClose/Close additionally accounts
for dividends; applying split events again would double-adjust prices.
See https://ranaroussi.github.io/yfinance/advanced/price_adjustment.html
All OHLC receive the same factor, rebased to the latest closed source close.
Volume stays in source units (never dividend-adjusted). Historical backtests
must not treat this current vendor snapshot as point-in-time evidence.
"""
import math
from datetime import datetime

import pandas as pd

from bist_daily_audit import audit_daily
from bist_reference import ISTANBUL, completed_sessions

PRICE_POLICY = 'yahoo-split-ohlc-dividend-ratio-latest-closed-anchor-v1'


def prepare_daily_history(payload, symbol, *, start, end, as_of, publication_delay,
                          minimum=750, maximum=2000):
    if type(minimum) is not int or type(maximum) is not int or not 2 <= minimum <= maximum <= 2000:
        raise ValueError('Invalid history limits')
    audit = audit_daily(payload, symbol, start=start, end=end, as_of=as_of,
                        publication_delay=publication_delay)
    for key in ('missing_sessions', 'invalid_sessions', 'unexpected_sessions', 'adjustment_unknown'):
        if audit[key]:
            raise ValueError('Unusable BIST daily history: ' + key)
    expected = completed_sessions(start, end, as_of=as_of, publication_delay=publication_delay)
    source = payload['chart']['result'][0]
    quote = source['indicators']['quote'][0]
    selected = [(i, datetime.fromtimestamp(t, ISTANBUL).date())
                for i, t in enumerate(source.get('timestamp', []))]
    selected = [(i, day) for i, day in selected if day in expected][-maximum:]
    if len(selected) < minimum:
        raise ValueError('Insufficient closed BIST history')
    adjusted = source['indicators']['adjclose'][0]['adjclose']
    last = selected[-1][0]
    anchor = adjusted[last] / quote['close'][last]
    if not math.isfinite(anchor) or anchor <= 0:
        raise ValueError('Invalid adjustment anchor')
    rows = []
    for i, day in selected:
        factor = (adjusted[i] / quote['close'][i]) / anchor
        prices = {key: quote[key][i] * factor for key in ('open', 'high', 'low', 'close')}
        if not math.isfinite(factor) or factor <= 0 or any(not math.isfinite(v) or v <= 0 for v in prices.values()):
            raise ValueError('Invalid adjustment factor')
        rows.append({**prices, 'volume': quote['volume'][i], 'close_time': expected[day],
                     'session_date': day, 'source_close': quote['close'][i], 'adjustment_factor': factor})
    frame = pd.DataFrame(rows).set_index('close_time', drop=False)
    frame.attrs.update(price_policy=PRICE_POLICY, source='yahoo_chart_research',
                       symbol=symbol, currency='TRY', production_ready=False,
                       anchor_session=selected[-1][1].isoformat())
    return frame
