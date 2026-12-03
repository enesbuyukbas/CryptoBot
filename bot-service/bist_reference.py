"""Offline BIST reference helpers. Not registered in production pipelines.

Calendar source: https://www.borsaistanbul.com/resmi-tatil-gunleri
Session source: https://www.borsaistanbul.com/piyasa-islem-saatleri
Only the reviewed 2026 calendar is supported. Exceptional exchange closures
must be incorporated before enabling a production feed.
"""
import json
import re
from datetime import date, datetime, time, timedelta, timezone

KAP_URL = 'https://www.kap.org.tr/tr/Endeksler'
# Turkey remains UTC+3 throughout the supported year; no historical DST claim.
ISTANBUL_2026 = timezone(timedelta(hours=3))
CLOSED_2026 = frozenset(date.fromisoformat(d) for d in (
    '2026-01-01', '2026-03-20', '2026-03-21', '2026-03-22',
    '2026-04-23', '2026-05-01', '2026-05-19', '2026-05-27',
    '2026-05-28', '2026-05-29', '2026-05-30', '2026-07-15',
    '2026-08-30', '2026-10-29'))
HALF_2026 = frozenset(date.fromisoformat(d) for d in (
    '2026-03-19', '2026-05-26', '2026-10-28'))


def session_close(day):
    """Conservative end of trading (including closing auction), UTC timestamp."""
    if type(day) is not date or day.year != 2026:
        raise ValueError('BIST calendar coverage is limited to 2026')
    if day.weekday() >= 5 or day in CLOSED_2026:
        return None
    end = time(13) if day in HALF_2026 else time(18, 10)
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
