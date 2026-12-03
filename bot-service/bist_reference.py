"""Offline BIST reference helpers. Not registered in production pipelines.

Calendar source: https://www.borsaistanbul.com/resmi-tatil-gunleri
Session source: https://www.borsaistanbul.com/piyasa-islem-saatleri
Reviewed research calendar: 2023-2026, including the February 2023 closure.
Exceptional closure source: https://www.kap.org.tr/tr/Bildirim/1111497
"""
import json
import re
from datetime import date, datetime, time, timedelta, timezone

KAP_URL = 'https://www.kap.org.tr/tr/Endeksler'
# Turkey remains UTC+3 throughout the supported years; no earlier DST claim.
ISTANBUL = timezone(timedelta(hours=3))
ISTANBUL_2026 = ISTANBUL  # Compatibility for the initial research audit.
CLOSED_2026 = frozenset(date.fromisoformat(d) for d in (
    '2026-01-01', '2026-03-20', '2026-03-21', '2026-03-22',
    '2026-04-23', '2026-05-01', '2026-05-19', '2026-05-27',
    '2026-05-28', '2026-05-29', '2026-05-30', '2026-07-15',
    '2026-08-30', '2026-10-29'))
HALF_2026 = frozenset(date.fromisoformat(d) for d in (
    '2026-03-19', '2026-05-26', '2026-10-28'))

_HISTORICAL_CLOSED = {
    2023: '01-01 02-08 02-09 02-10 02-13 02-14 04-21 04-22 04-23 05-01 05-19 06-28 06-29 06-30 07-01 07-15 08-30 10-28 10-29',
    2024: '01-01 04-10 04-11 04-12 04-23 05-01 05-19 06-15 06-16 06-17 06-18 06-19 07-15 08-30 10-29',
    2025: '01-01 03-29 03-30 03-31 04-01 04-23 05-01 05-19 06-06 06-07 06-08 06-09 07-15 08-30 10-29',
}
_HISTORICAL_HALF = {2023: '04-20 06-27', 2024: '04-09 10-28', 2025: '06-05 10-28'}
CLOSED = CLOSED_2026 | frozenset(date.fromisoformat(f'{year}-{day}')
    for year, days in _HISTORICAL_CLOSED.items() for day in days.split())
HALF = HALF_2026 | frozenset(date.fromisoformat(f'{year}-{day}')
    for year, days in _HISTORICAL_HALF.items() for day in days.split())
# Officially cancelled trades may remain in vendor histories; never use them.
CANCELLED_SESSIONS = frozenset((date(2023, 2, 8),))


def session_close(day):
    """Conservative end of trading (including closing auction), UTC timestamp."""
    if type(day) is not date or not 2023 <= day.year <= 2026:
        raise ValueError('BIST calendar coverage is limited to 2023-2026')
    if day.weekday() >= 5 or day in CLOSED:
        return None
    end = time(13) if day in HALF else time(18, 10)
    return datetime.combine(day, end, ISTANBUL_2026).astimezone(timezone.utc)


def completed_sessions(start, end, *, as_of, publication_delay):
    """Return expected closed sessions, never synthesize missing price candles.

    Caller must explicitly choose a provider publication allowance; this is not
    a guarantee that the provider has finalized or published a daily candle.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('as_of must be timezone-aware')
    if not isinstance(publication_delay, timedelta) or publication_delay < timedelta(0):
        raise ValueError('publication_delay must be a nonnegative timedelta')
    if start > end:
        raise ValueError('Invalid date range')
    session_close(start)
    session_close(end)
    result = {}
    day = start
    while day <= end:
        close = session_close(day)
        if close is not None and close + publication_delay <= as_of:
            result[day] = close
        day += timedelta(days=1)
    return result


def parse_kap_bist100(html, *, fetched_at):
    """Extract the exact XU100 object from KAP's Next.js serialized payload.

    This is a retrieval-time snapshot, NOT historical index membership. Fail
    closed when KAP changes format, reports a different count or duplicates.
    Never execute page scripts or mix members from neighbouring indices.
    """
    if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
        raise ValueError('fetched_at must be timezone-aware')
    candidates = []
    decoder = json.JSONDecoder()
    for match in re.finditer(r'self\.__next_f\.push\((\[.*?\])\)</script>', html, re.DOTALL):
        try:
            envelope = json.loads(match.group(1))
        except (ValueError, TypeError):
            continue
        if len(envelope) < 2 or not isinstance(envelope[1], str):
            continue
        payload = envelope[1]
        for marker in re.finditer(r'\{"code":"XU100",', payload):
            obj, _ = decoder.raw_decode(payload[marker.start():])
            # KAP also repeats index metadata for its selector without members.
            if 'content' in obj:
                candidates.append(obj)
    if not candidates or any(obj != candidates[0] for obj in candidates):
        raise ValueError('Missing or ambiguous KAP XU100 payload')
    obj = candidates[0]
    if obj.get('name') != 'BIST 100' or obj.get('indicesNo') != 100:
        raise ValueError('Unexpected index identity')
    symbols = [member.get('stockCode') for member in obj.get('content', [])]
    if (len(symbols) != 100 or any(not isinstance(s, str) or not re.fullmatch(r'[A-Z0-9]{3,12}', s)
                                  for s in symbols) or len(set(symbols)) != 100):
        raise ValueError('Expected 100 unique BIST100 symbols')
    return {'universe': 'XU100', 'venue': 'bist', 'currency': 'TRY',
            'source_url': KAP_URL, 'fetched_at': fetched_at.astimezone(timezone.utc).isoformat(),
            'membership_effective_at': None, 'symbols': sorted(symbols)}
