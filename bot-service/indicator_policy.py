"""Versioned numerical policy; no strategy thresholds or trading rules."""
INDICATOR_CALCULATION_VERSION = 'talib-sma-seed-closed-adaptive-2000-v2'
INDICATOR_HISTORY_BARS = 2000
MIN_HISTORY_BARS = {'15m': 1000, '1h': 1000, '4h': 750, '1d': 750}


def minimum_history_bars(timeframe=None):
    """Without a timeframe retain the full-window numerical reference policy."""
    if timeframe is None:
        return INDICATOR_HISTORY_BARS
    if timeframe not in MIN_HISTORY_BARS:
        raise ValueError('Unsupported indicator timeframe')
    return MIN_HISTORY_BARS[timeframe]


EMA_REFERENCE_RTOL = 1e-6
EMA_REFERENCE_ATOL = 1e-12
KLINE_PAGE_LIMIT = 1000
