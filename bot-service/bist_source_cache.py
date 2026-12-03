"""Local Yahoo history cache. No database, credentials or live bot integration.

Short overlapping requests retry incomplete recent bars. A daily full refresh
retries older defects; price revisions or corporate actions also force a full read.
Cached rows are never used as a successful response after a network failure.
"""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re

from bist_data_probe import summarize
from bist_intraday_history import _grid
from bist_reference import ISTANBUL, session_close

RANGES = {'15m': '60d', '1h': '2y', '1d': '5y'}
FIELDS = ('open', 'high', 'low', 'close', 'volume')


def source(payload, symbol, timeframe):
    summarize(payload, symbol, timeframe)
    result = payload['chart']['result'][0]
    if result['meta'].get('dataGranularity') != timeframe:
        raise ValueError('Unexpected cached granularity')
    adjusted = result['indicators'].get('adjclose', [{}])[0].get('adjclose')
    if timeframe == '1d' and (adjusted is None or len(adjusted) != len(result['timestamp'])):
        raise ValueError('Daily source requires aligned adjusted closes')
    return result


def rows(result, timeframe):
    q = result['indicators']['quote'][0]
    adjusted = result['indicators'].get('adjclose', [{}])[0].get('adjclose')
    return {stamp: {**{k: q[k][i] for k in FIELDS},
                    **({'adjclose': adjusted[i]} if timeframe == '1d' else {})}
            for i, stamp in enumerate(result['timestamp'])}


def valid(row):
    if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v)
           for v in row.values()):
        return False
    return (0 < row['low'] <= min(row['open'], row['close']) <= max(row['open'], row['close']) <= row['high']
            and row['volume'] >= 0 and row.get('adjclose', 1) > 0)


def closed_at(stamp, timeframe):
    start = datetime.fromtimestamp(stamp, ISTANBUL)
    # Historical rows outside the reviewed calendar are not used by BIST analysis.
    if start.year < 2023:
        return None
    if timeframe == '1d':
        return session_close(start.date())
    return _grid(start.date(), timeframe).get(start)


def close_equal(a, b):
    return math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-9)


def price_revision(old, new, timeframe, prior_fetch):
    before, after = rows(old, timeframe), rows(new, timeframe)
    for stamp in before.keys() & after.keys():
        end = closed_at(stamp, timeframe)
        if end is None or end + timedelta(minutes=15) > prior_fetch or not valid(before[stamp]):
            continue
        for key in ('open', 'high', 'low', 'close', 'adjclose'):
            value = after[stamp].get(key)
            if key in before[stamp] and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                if not close_equal(before[stamp][key], value):
                    return True
    old_events = old.get('events', {})
    for kind, events in new.get('events', {}).items():
        for key, event in events.items():
            if old_events.get(kind, {}).get(key) != event:
                return True
    return False


def merge_payload(previous, fresh, symbol, timeframe, prior_fetch, *, full=False):
    old = source(previous, symbol, timeframe)
    new = source(fresh, symbol, timeframe)
    revised = price_revision(old, new, timeframe, prior_fetch)
    if revised:
        if not full:
            raise ValueError('full_history_refresh_required')
        return deepcopy(fresh), 0
    original, incoming = rows(old, timeframe), rows(new, timeframe)
    if not full and not (original.keys() & incoming.keys()):
        raise ValueError('full_history_refresh_required')
    merged = {} if full else dict(original)
    retained = 0
    for stamp, row in incoming.items():
        prior = original.get(stamp)
        end = closed_at(stamp, timeframe)
        # Preserve an actually observed closed row, never fill individual cells.
        if (prior is not None and valid(prior) and not valid(row) and end is not None
                and end + timedelta(minutes=15) <= prior_fetch):
            merged[stamp] = prior
            retained += 1
        else:
            merged[stamp] = row
    # Raw intraday rows also contain excluded auction slots. Keep enough raw
    # history for the engine's 2,000 accepted bars, not 2,000 pre-filter rows.
    stamps = sorted(merged)[-(2000 if timeframe == '1d' else 4000):]
    result = deepcopy(fresh)
    target = result['chart']['result'][0]
    target['timestamp'] = stamps
    target['indicators']['quote'] = [{k: [merged[t][k] for t in stamps] for k in FIELDS}]
    if timeframe == '1d':
        target['indicators']['adjclose'] = [{'adjclose': [merged[t]['adjclose'] for t in stamps]}]
    if not full:
        events = deepcopy(old.get('events', {}))
        for kind, values in new.get('events', {}).items():
            events.setdefault(kind, {}).update(values)
        target['events'] = events
    source(result, symbol, timeframe)
    return result, retained


def fetch_cached(directory, symbol, timeframe, *, now, request):
    """request(symbol, timeframe, query) must raise on HTTP/network failure."""
    if not re.fullmatch(r'[A-Z0-9]{3,12}', symbol) or timeframe not in RANGES:
        raise ValueError('Invalid cache instrument')
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Aware fetch clock required')
    path = Path(directory) / f'{symbol}-{timeframe}.json'
    previous = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
    full = True
    query = {'range': RANGES[timeframe]}
    prior_fetch = None
    if previous:
        old = source(previous['payload'], symbol, timeframe)
        prior_fetch = datetime.fromisoformat(previous['fetched_at'])
        last_full = datetime.fromisoformat(previous.get('full_fetched_at', previous['fetched_at']))
        if prior_fetch.tzinfo is None or last_full.tzinfo is None or now < prior_fetch:
            raise ValueError('Invalid cache clock')
        overlap = now - timedelta(days=7)
        # A long outage must not leave a hole between the cached and new windows.
        full = now-last_full >= timedelta(days=1) or not old['timestamp']
        if not full:
            query = {'period1': int(overlap.timestamp()), 'period2': int(now.timestamp())}
    fresh = request(symbol, timeframe, query)
    if not source(fresh, symbol, timeframe)['timestamp']:
        raise ValueError('Empty fresh source history')
    retained = 0
    if previous:
        try:
            payload, retained = merge_payload(previous['payload'], fresh, symbol, timeframe, prior_fetch, full=full)
        except ValueError as exc:
            if str(exc) != 'full_history_refresh_required':
                raise
            fresh = request(symbol, timeframe, {'range': RANGES[timeframe]})
            if not source(fresh, symbol, timeframe)['timestamp']:
                raise ValueError('Empty fresh source history')
            full = True
            payload, retained = merge_payload(previous['payload'], fresh, symbol, timeframe, prior_fetch, full=True)
    else:
        payload = fresh
    envelope = dict(fetched_at=now.isoformat(),
        full_fetched_at=now.isoformat() if full else previous.get('full_fetched_at', previous['fetched_at']),
        payload=payload, cache=dict(version='bist-source-cache-v1', mode='full' if full else 'overlap',
                                   retainedObservedRows=retained))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(envelope, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temporary.replace(path)
    return payload
