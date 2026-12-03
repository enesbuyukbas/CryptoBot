"""Offline cross-interval diagnostics; no price repair or production readiness.

Compare closed Yahoo hourly OHLCV with complete underlying 15m slots.
Boundary comparisons cover only continuous trading, so agreement there is
not proof that auction trades or the full exchange session are represented.
"""
from datetime import datetime, time, timedelta
import math

from bist_data_probe import summarize
from bist_intraday_history import FIELDS, _grid
from bist_reference import ISTANBUL, HALF, session_close


def _rows(payload, symbol, interval):
    summarize(payload, symbol, interval)
    source = payload['chart']['result'][0]
    if source['meta'].get('dataGranularity') != interval:
        raise ValueError('Unexpected granularity')
    quote = source['indicators']['quote'][0]
    return {datetime.fromtimestamp(t, ISTANBUL): {k: quote[k][i] for k in FIELDS}
            for i, t in enumerate(source['timestamp'])}


def _valid(row):
    if row is None or not all(isinstance(row[k], (int, float)) and not isinstance(row[k], bool)
                             and math.isfinite(row[k]) for k in FIELDS):
        return False
    return (0 < row['low'] <= min(row['open'], row['close']) <=
            max(row['open'], row['close']) <= row['high'] and row['volume'] >= 0)


def compare_intervals(fifteen, hourly, symbol, *, as_of, publication_delay):
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('Expected aware clock')
    if not isinstance(publication_delay, timedelta) or publication_delay < timedelta(0):
        raise ValueError('Expected nonnegative publication delay')
    small, large = _rows(fifteen, symbol, '15m'), _rows(hourly, symbol, '1h')
    cutoff = as_of - publication_delay
    results = []
    if not small:
        return {'symbol': symbol, 'comparisons': [], 'interior_compared': 0,
                'interior_mismatches': 0, 'production_ready': False}
    first_day, last_day = min(small).date(), max(small).date()
    for stamp, hourly_row in sorted(large.items()):
        # Restrict comparisons to overlapping source dates, never invent evidence.
        if not first_day <= stamp.date() <= last_day:
            continue
        close = session_close(stamp.date())
        if close is None:
            continue
        opening = datetime.combine(stamp.date(), time(10), ISTANBUL)
        ending = datetime.combine(stamp.date(), time(12, 30) if stamp.date() in HALF else time(18), ISTANBUL)
        left, right = max(stamp, opening), min(stamp + timedelta(hours=1), ending)
        if left >= right or stamp.second or stamp.minute != 30:
            continue
        interior = stamp in _grid(stamp.date(), '1h')
        # For boundaries wait until the whole session is closed, not just :00.
        if (right if interior else close) > cutoff:
            continue
        slots = []
        cursor = left
        while cursor + timedelta(minutes=15) <= right:
            slots.append(cursor)
            cursor += timedelta(minutes=15)
        record = {'source_start': stamp.isoformat(),
                  'scope': 'interior' if interior else 'boundary_continuous_slice',
                  'expected_15m_slots': len(slots)}
        if not _valid(hourly_row) or not slots or any(not _valid(small.get(t)) for t in slots):
            record['status'] = 'insufficient_evidence'
        else:
            rows = [small[t] for t in slots]
            merged = {'open': rows[0]['open'], 'high': max(r['high'] for r in rows),
                      'low': min(r['low'] for r in rows), 'close': rows[-1]['close'],
                      'volume': sum(r['volume'] for r in rows)}
            mismatch = [k for k in FIELDS if not math.isclose(
                hourly_row[k], merged[k], rel_tol=0 if k == 'volume' else 1e-6, abs_tol=1e-8)]
            record.update(status='mismatch' if mismatch else 'match', fields=mismatch,
                          hourly=hourly_row, aggregated_15m=merged)
        results.append(record)
    return {'symbol': symbol, 'comparisons': results,
            'interior_compared': sum(r['scope'] == 'interior' and r['status'] != 'insufficient_evidence' for r in results),
            'interior_mismatches': sum(r['scope'] == 'interior' and r['status'] == 'mismatch' for r in results),
            'production_ready': False}
