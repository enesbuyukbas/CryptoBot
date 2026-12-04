"""Conservative continuous-session research subset; never production evidence.

Source: https://www.borsaistanbul.com/piyasalar/pay-piyasasi/islem-saatleri
Continuous trading is 10:00-18:00 (half days: 10:00-12:30).
Yahoo hourly starts remain :30. Boundary/auction bars are reported, NOT
relabelled, padded, or represented as a complete exchange-session history.
"""
from datetime import datetime, time, timedelta, timezone
import math

import pandas as pd

from bist_data_probe import summarize
from bist_reference import ISTANBUL, HALF, session_close

FIELDS = ('open', 'high', 'low', 'close', 'volume')
POLICY = 'bist-continuous-interior-research-v1'


def _grid(day, interval):
    if session_close(day) is None:
        return {}
    duration = timedelta(minutes=15 if interval == '15m' else 60)
    opening = datetime.combine(day, time(10), ISTANBUL)
    ending = datetime.combine(day, time(12, 30) if day in HALF else time(18), ISTANBUL)
    cursor = opening if interval == '15m' else opening + timedelta(minutes=30)
    slots = {}
    while cursor + duration <= ending:
        slots[cursor] = cursor + duration
        cursor += duration
    return slots


def audit_intraday(payload, symbol, interval, *, start, end, as_of, publication_delay):
    """Audit an explicit date window, including missing trailing sessions.

    Leading slots before the first provider timestamp are outside source coverage.
    Zero volume alone is not a missing bar. No synthetic prices are introduced.
    """
    if interval not in ('15m', '1h'):
        raise ValueError('Expected 15m or 1h')
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('Expected aware clock')
    if not isinstance(publication_delay, timedelta) or publication_delay < timedelta(0):
        raise ValueError('Expected nonnegative publication delay')
    if start > end:
        raise ValueError('Invalid window')
    session_close(start)
    session_close(end)
    summarize(payload, symbol, interval)
    source = payload['chart']['result'][0]
    if source['meta'].get('dataGranularity') != interval:
        raise ValueError('Unexpected granularity')
    timestamps = [datetime.fromtimestamp(t, ISTANBUL) for t in source['timestamp']]
    quote = source['indicators']['quote'][0]
    cutoff = as_of - publication_delay
    expected = {}
    day = start
    while day <= end:
        expected.update({t: close for t, close in _grid(day, interval).items()
                         if close <= cutoff and (not timestamps or t >= timestamps[0])})
        day += timedelta(days=1)
    report = {'policy': POLICY, 'symbol': symbol, 'interval': interval,
              'missing': [], 'invalid': [], 'unexpected': [], 'excluded_boundary': [],
              'pending': [], 'accepted_rows': 0, 'production_ready': False,
              'complete_session_history': False, 'synthetic_rows': 0}
    rows = []
    seen = set()
    duration = timedelta(minutes=15 if interval == '15m' else 60)
    for i, stamp in enumerate(timestamps):
        if not start <= stamp.date() <= end:
            continue
        seen.add(stamp)
        label = stamp.isoformat()
        grid = _grid(stamp.date(), interval)
        if stamp in grid:
            if grid[stamp] > cutoff:
                report['pending'].append(label)
                continue
            values = [quote[k][i] for k in FIELDS]
            valid = all(isinstance(v, (int, float)) and not isinstance(v, bool)
                        and math.isfinite(v) for v in values)
            if valid:
                o, h, low, c, volume = values
                valid = 0 < low <= min(o, c) <= max(o, c) <= h and volume >= 0
            if not valid:
                report['invalid'].append(label)
                continue
            rows.append(dict(zip(FIELDS, values), source_start=stamp,
                             close_time=grid[stamp].astimezone(timezone.utc)))
        elif session_close(stamp.date()) is not None:
            # Only explicit auction/boundary slots are known exclusions.
            boundary = ({time(9, 30), time(9, 45), time(18)} if interval == '15m'
                        else {time(9, 30), time(17, 30), time(18)})
            if stamp.date() in HALF:
                # Vendor may retain its regular afternoon grid as null slots.
                full_grid = (stamp.second == 0 and stamp.microsecond == 0 and
                             (stamp.minute % 15 == 0 if interval == '15m' else stamp.minute == 30))
                boundary_slot = full_grid and time(12, 30) <= stamp.time() <= time(18)
            else:
                boundary_slot = False
            if stamp.time() in boundary or boundary_slot:
                report['excluded_boundary'].append(label)
            elif stamp + duration > cutoff and stamp <= as_of:
                # A live quote appended at an irregular time is not a closed bar.
                report['pending'].append(label)
            else:
                report['unexpected'].append(label)
        else:
            report['unexpected'].append(label)
    report['missing'] = [t.isoformat() for t in sorted(expected.keys() - seen)]
    report['accepted_rows'] = len(rows)
    report['interior_grid_complete'] = bool(rows) and not any(
        report[k] for k in ('missing', 'invalid', 'unexpected'))
    frame = pd.DataFrame(rows, columns=(*FIELDS, 'source_start', 'close_time'))
    frame.index = pd.DatetimeIndex(frame['close_time'], name='time')
    frame.attrs.update(policy=POLICY, symbol=symbol, currency='TRY',
                       production_ready=False, complete_session_history=False,
                       outcome_evidence_allowed=False)
    return report, frame


def prepare_intraday_history(payload, symbol, interval, *, minimum=1000, maximum=2000, **window):
    if (type(minimum) is not int or type(maximum) is not int
            or not 1 <= minimum <= maximum <= 2000):
        raise ValueError('Invalid history limits')
    report, frame = audit_intraday(payload, symbol, interval, **window)
    if not report['interior_grid_complete']:
        raise ValueError('Incomplete continuous-session research grid')
    if len(frame) < minimum:
        raise ValueError('Insufficient research history')
    return frame.tail(maximum).copy(), report
