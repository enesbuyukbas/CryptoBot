"""BIST research capabilities, independent of deployed Binance markets.

This does not register an equity market in production contracts or APIs.
The dashboard must use these capabilities when BIST support is connected.
"""
BIST_TIMEFRAMES = ('15m', '1h', '1d')
BIST_POLICY_VERSION = 'bist-timeframes-15m-1h-1d-v1'


def require_bist_timeframe(timeframe):
    if not isinstance(timeframe, str) or timeframe not in BIST_TIMEFRAMES:
        raise ValueError('Unsupported BIST timeframe; supported: 15m, 1h, 1d')
    return timeframe


def bist_capabilities():
    return {'venue': 'bist', 'market': 'equity', 'universe': 'XU100',
            'quote_currency': 'TRY', 'supported_timeframes': list(BIST_TIMEFRAMES),
            'policy_version': BIST_POLICY_VERSION, 'production_enabled': False}
