"""Read-only Yahoo chart research probe; not a production signal provider.

Counts are source observations, NOT validated closed analysis candles. Daily
session closing, corporate actions and redistribution rights remain unresolved.
No database, runtime market registration or Binance settings are used here.
"""
import argparse
import json
import math
import re
from datetime import datetime, timezone

import requests
from bist_market_policy import require_bist_timeframe

RANGES = {'1d': '10y', '1h': '2y', '15m': '60d'}


def summarize(payload, symbol, interval):
    require_bist_timeframe(interval)
    return summarize_chart(payload, symbol, interval)


def summarize_chart(payload, symbol, interval):
    """Shape audit for source evidence, including 1m; not analysis capabilities."""
    if interval not in ('1m', '15m', '1h', '1d'):
        raise ValueError('Unsupported chart interval')
    chart = payload.get('chart', {})
    if chart.get('error') or not chart.get('result'):
        raise ValueError('Source returned no usable chart')
    result = chart['result'][0]
    meta = result['meta']
    if (meta.get('symbol') != symbol + '.IS' or meta.get('currency') != 'TRY'
            or meta.get('exchangeTimezoneName') != 'Europe/Istanbul'):
        raise ValueError('Unexpected instrument, currency or timezone')
    times = result.get('timestamp', [])
    quote = result['indicators']['quote'][0]
    fields = ('open', 'high', 'low', 'close', 'volume')
    if any(len(quote.get(key, [])) != len(times) for key in fields):
        raise ValueError('Misaligned OHLCV arrays')
    if any(not isinstance(t, int) or isinstance(t, bool) for t in times):
        raise ValueError('Invalid timestamps')
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError('Duplicate or unordered timestamps')
    usable = 0
    for i in range(len(times)):
        values = [quote[key][i] for key in fields]
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                   and math.isfinite(v) for v in values):
            continue
        o, h, low, c, volume = values
        if min(o, h, low, c) > 0 and volume >= 0 and low <= min(o, c) <= max(o, c) <= h:
            usable += 1
    return {'symbol': symbol, 'interval': interval, 'source': 'yahoo_chart_research',
            'currency': 'TRY', 'timezone': 'Europe/Istanbul',
            'received_bars': len(times), 'valid_ohlcv_rows': usable,
            'invalid_rows': len(times) - usable,
            'first_timestamp': times[0] if times else None,
            'last_timestamp': times[-1] if times else None,
            'corporate_action_counts': {key: len(value) for key, value in result.get('events', {}).items()},
            'closed_candles_verified': False, 'production_ready': False}


def probe(symbol, interval, get=requests.get):
    require_bist_timeframe(interval)
    if not re.fullmatch(r'[A-Z0-9]{3,12}', symbol) or interval not in RANGES:
        raise ValueError('Unsupported research symbol or interval')
    response = get('https://query1.finance.yahoo.com/v8/finance/chart/' + symbol + '.IS',
                   params={'interval': interval, 'range': RANGES[interval], 'events': 'div,splits'},
                   headers={'User-Agent': 'CryptoBot-local-research/1.0'}, timeout=20)
    response.raise_for_status()
    return summarize(response.json(), symbol, interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('symbols', nargs='+', help='Explicit sample; not a BIST100 membership list')
    args = parser.parse_args()
    rows = []
    for symbol in args.symbols:
        for interval in RANGES:
            try:
                rows.append(probe(symbol, interval))
            except (ValueError, KeyError, IndexError, TypeError, requests.RequestException) as exc:
                rows.append({'symbol': symbol, 'interval': interval, 'error_type': type(exc).__name__})
    print(json.dumps({'fetched_at': datetime.now(timezone.utc).isoformat(),
                      'scope': 'sample_only', 'results': rows}, indent=2))


if __name__ == '__main__':
    main()
