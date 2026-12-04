"""Audit a daily Yahoo sample against reviewed sessions; never emit signals."""
import math
from datetime import datetime

from bist_data_probe import summarize
from bist_reference import ISTANBUL_2026, completed_sessions, session_close, CANCELLED_SESSIONS


def audit_daily(payload, symbol, *, start, end, as_of, publication_delay):
    summarize(payload, symbol, '1d')  # Validate identity, shape and ordering first.
    result = payload['chart']['result'][0]
    if result['meta'].get('dataGranularity') != '1d':
        raise ValueError('Daily audit requires daily source candles')
    expected = completed_sessions(start, end, as_of=as_of, publication_delay=publication_delay)
    quote = result['indicators']['quote'][0]
    adjusted = result['indicators'].get('adjclose', [{}])[0].get('adjclose')
    if adjusted is not None and len(adjusted) != len(result.get('timestamp', [])):
        raise ValueError('Misaligned adjusted closes')
    seen, valid = set(), set()
    invalid, unfinished, unexpected, adjustment_required, adjustment_unknown = [], [], [], [], []
    cancelled = []
    for i, timestamp in enumerate(result.get('timestamp', [])):
        day = datetime.fromtimestamp(timestamp, ISTANBUL_2026).date()
        if not start <= day <= end:
            continue
        if day in seen:
            raise ValueError('Multiple candles for one session')
        seen.add(day)
        if day in CANCELLED_SESSIONS:
            cancelled.append(day.isoformat())
            continue
        if day not in expected:
            (unexpected if session_close(day) is None else unfinished).append(day.isoformat())
            continue
        values = [quote[key][i] for key in ('open', 'high', 'low', 'close', 'volume')]
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values):
            invalid.append(day.isoformat())
            continue
        o, high, low, close, volume = values
        if not (0 < low <= min(o, close) <= max(o, close) <= high and volume >= 0):
            invalid.append(day.isoformat())
            continue
        valid.add(day)
        adj = adjusted[i] if adjusted is not None else None
        if not isinstance(adj, (float, int)) or isinstance(adj, bool) or not math.isfinite(adj) or adj <= 0:
            adjustment_unknown.append(day.isoformat())
        elif not math.isclose(adj, close, rel_tol=1e-6):
            adjustment_required.append(day.isoformat())
    return {'symbol': symbol, 'expected_sessions': len(expected), 'valid_closed_rows': len(valid),
            'missing_sessions': sorted(day.isoformat() for day in set(expected)-seen),
            'invalid_sessions': invalid, 'unfinished_sessions': unfinished,
            'unexpected_sessions': unexpected, 'adjusted_close_differs': adjustment_required,
            'cancelled_sessions_excluded': cancelled,
            'adjustment_unknown': adjustment_unknown,
            'price_policy': 'source_ohlc_unchanged_adjusted_close_audited_separately',
            'production_ready': False}
