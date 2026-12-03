"""Session-aware research range tracking, never executed-trade performance.

Supplied evidence must independently cover opening/closing auctions and use
unadjusted, observed prices. Analysis frames are explicitly not such evidence.
OHLC touches have an interval, never a fabricated exact touch time or fill.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import math

from bist_observation import validate_observation, stamp
from bist_reference import ISTANBUL, HALF, session_close

VERSION = 'bist-session-research-ranges-v2'


@dataclass(frozen=True)
class PriceRange:
    start: datetime
    end: datetime
    low: float
    high: float


@dataclass(frozen=True)
class SessionEvidence:
    symbol: str
    ranges: tuple[PriceRange, ...]
    source: str
    venue: str = 'bist'
    market: str = 'equity'
    currency: str = 'TRY'
    includes_auctions: bool = False
    observed_unadjusted: bool = False


def session_bounds(day):
    """Equity session including auctions, half-day final close at 12:40.

    https://www.borsaistanbul.com/piyasalar/pay-piyasasi/islem-saatleri
    Daily research's conservative 13:00 release bound is not a trading hour.
    """
    if session_close(day) is None:
        return None
    return (datetime.combine(day, time(9, 40), ISTANBUL),
            datetime.combine(day, time(12, 40) if day in HALF else time(18, 10), ISTANBUL))


def session_segments(start, end):
    stamp(start); stamp(end)
    if start > end:
        raise ValueError('Reversed tracking window')
    day, last = start.astimezone(ISTANBUL).date(), end.astimezone(ISTANBUL).date()
    session_close(day); session_close(last)
    result = []
    while day <= last:
        bounds = session_bounds(day)
        if bounds:
            # 09:40-09:55 collects opening orders, not executions. Keep
            # 09:55 onward: auction matching can execute before 10:00.
            execution_start = datetime.combine(day, time(9, 55), ISTANBUL)
            left, right = max(start, execution_start), min(end, bounds[1])
            if left < right:
                result.append((left.astimezone(timezone.utc), right.astimezone(timezone.utc)))
        day += timedelta(days=1)
    return result


def evaluate_research(observation, evidence, *, through, evaluated_at):
    validate_observation(observation)
    stamp(through); stamp(evaluated_at)
    start = datetime.fromisoformat(observation['analyzedAt'])
    if not start <= through <= evaluated_at:
        raise ValueError('Invalid research evaluation clock')
    if (not isinstance(evidence, SessionEvidence) or
            (evidence.venue, evidence.market, evidence.currency, evidence.symbol) !=
            ('bist', 'equity', 'TRY', observation['symbol'])):
        raise ValueError('Evidence instrument or market mismatch')
    if not isinstance(evidence.ranges, tuple) or not isinstance(evidence.source, str) or not evidence.source:
        raise ValueError('Explicit immutable evidence and source required')
    if evidence.includes_auctions is not True or evidence.observed_unadjusted is not True:
        raise ValueError('Interior/adjusted/synthetic history cannot prove session outcomes')
    previous = None
    for item in evidence.ranges:
        if not isinstance(item, PriceRange):
            raise ValueError('Invalid price range')
        stamp(item.start); stamp(item.end)
    ranges = sorted(evidence.ranges, key=lambda r: r.start)
    for item in ranges:
        if not isinstance(item, PriceRange):
            raise ValueError('Invalid price range')
        stamp(item.start); stamp(item.end)
        if not item.start < item.end <= evaluated_at:
            raise ValueError('Unfinished or reversed evidence range')
        bounds = session_bounds(item.start.astimezone(ISTANBUL).date())
        if bounds is None or not bounds[0] <= item.start < item.end <= bounds[1]:
            raise ValueError('Range crosses a closed session')
        if previous is not None and item.start < previous:
            raise ValueError('Overlapping evidence ranges')
        previous = item.end
        if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
                for v in (item.low, item.high)) or item.low > item.high):
            raise ValueError('Invalid observed price bounds')
    result = dict(version=VERSION, observationId=observation['observationId'],
                  through=stamp(through), evaluatedAt=stamp(evaluated_at),
                  checkedThrough=stamp(start), phase='pending', uncertainInterval=None,
                  touchAt=None, fillPrice=None, evidenceSource=evidence.source,
                  performanceEligible=False, publishable=False)
    if observation['candidate'] is None:
        result['phase'] = 'not_applicable'
        return result
    segments = session_segments(start, through)
    candidate = observation['candidate']
    target, stop = candidate['levels']['targetPrice'], candidate['levels']['stopLoss']
    for left, right in segments:
        cursor = left
        result['checkedThrough'] = stamp(cursor)  # Skip known market closures only.
        for item in ranges:
            if item.end <= cursor or item.start >= right:
                continue
            if item.start > cursor:
                result.update(phase='awaiting_evidence', uncertainInterval={
                    'from': stamp(cursor), 'to': stamp(min(item.start, right))})
                return result
            end = min(item.end, right)
            target_hit, stop_hit = ((item.high >= target, item.low <= stop)
                                   if candidate['direction'] == 'BUY' else
                                   (item.low <= target, item.high >= stop))
            if target_hit or stop_hit:
                result['uncertainInterval'] = {'from': stamp(cursor), 'to': stamp(end)}
                if item.start != cursor or item.end != end:
                    result['phase'] = 'awaiting_finer_evidence'
                    return result
                result.update(phase='ambiguous_range_touch' if target_hit and stop_hit else
                              'target_range_touch' if target_hit else 'stop_range_touch',
                              checkedThrough=stamp(end))
                return result
            cursor = end
            result['checkedThrough'] = stamp(cursor)
            if cursor == right:
                break
        if cursor < right:
            result.update(phase='awaiting_evidence', uncertainInterval={'from': stamp(cursor), 'to': stamp(right)})
            return result
    result.update(phase='no_touch' if segments else 'market_closed' if start < through else 'pending',
                  checkedThrough=stamp(through))
    return result
