"""Chronological v1 evaluation over explicitly supplied, complete history intervals.

Intervals/checkpoints use [start, end). Trade timestamps are UTC milliseconds.
The provider must attest completeness, including pagination, before supplying
trades. Explicit closed-minute OHLC can prove a single-level touch within a
minute, never an exact touch timestamp; legacy OHLC stays conservative.
No environment, live client, scheduler or legacy record access occurs here.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from itertools import groupby

from signal_contract import (retention_days, TERMINAL, number, require, scope_key, utc,
                             validate_contract, validate_evaluation)

EVALUATION_VERSION = 'chronological-intervals-v1'


@dataclass(frozen=True)
class Trade:
    at: str
    price: float
    sequence: int | None = None


@dataclass(frozen=True)
class Interval:
    start: str
    end: str
    trades: tuple[Trade, ...] | None = None
    low: float | None = None
    high: float | None = None
    unrecoverable: bool = False
    closed_minute: bool = False


@dataclass(frozen=True)
class History:
    venue: str
    market: str
    symbol: str
    intervals: tuple[Interval, ...]
    awaiting_close_from: str | None = None
    failure_reason: str | None = None


def stamp(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _validate_interval(item, now):
    require(isinstance(item, Interval), 'Expected a history interval')
    require(utc(item.start) < utc(item.end) <= now, 'Invalid or unfinished history interval')
    require(type(item.unrecoverable) is bool, 'Invalid missing-history classification')
    require(type(item.closed_minute) is bool, 'Invalid candle evidence flag')
    if item.closed_minute:
        left, right = utc(item.start), utc(item.end)
        require(left.second == 0 and left.microsecond == 0 and right-left == timedelta(minutes=1)
                and item.trades is None and item.low is not None and item.high is not None
                and not item.unrecoverable, 'Expected a complete closed minute')
    if item.trades is not None:
        require(not item.unrecoverable and item.low is None and item.high is None,
                'Trade evidence cannot also be OHLC or a gap')
        require(isinstance(item.trades, tuple), 'Trades must be an immutable complete batch')
        seen = {}
        for trade in item.trades:
            require(isinstance(trade, Trade), 'Invalid trade')
            require(utc(item.start) <= utc(trade.at) < utc(item.end), 'Trade outside its interval')
            number(trade.price, positive=True)
            require(trade.sequence is None or (type(trade.sequence) is int and trade.sequence >= 0), 'Invalid trade sequence')
            if trade.sequence is not None:
                require(trade.sequence not in seen or seen[trade.sequence] == trade, 'Conflicting trade identity')
                seen[trade.sequence] = trade
    elif item.low is not None or item.high is not None:
        require(not item.unrecoverable, 'OHLC cannot also be a gap')
        number(item.low, positive=True)
        number(item.high, positive=True)
        require(item.low <= item.high, 'Invalid OHLC range')


def evaluate(contract, history, *, through, evaluated_at, replacement=None):
    """Return a validated snapshot; do not mutate input or persist anything.

    Missing intervals defer finalization. An explicit unrecoverable interval
    yields ambiguity. Supply finer complete trade intervals in place of an
    OHLC interval to resolve its ordering; overlapping evidence is rejected.
    """
    validate_contract(contract)
    require(contract['evaluationVersion'] == EVALUATION_VERSION, 'Unsupported evaluation version')
    if contract['status'] in TERMINAL:
        return deepcopy(contract)
    require(isinstance(history, History), 'Expected scoped history')
    require((history.venue, history.market, history.symbol) ==
            tuple(contract[k] for k in ('venue', 'market', 'symbol')), 'History market mismatch')
    now = utc(evaluated_at)
    require(now >= utc(contract['publishedAt']), 'Evaluation before publication')
    requested = utc(through)
    require(requested <= now, 'Cannot evaluate future history')
    start = utc(contract['entry']['observedAt'])
    deadline = utc(contract['validUntil'])
    cursor = utc(contract['coverage']['checkedThrough']) if contract['coverage']['checkedThrough'] else start
    limit = min(requested, deadline)
    if replacement is not None:
        validate_contract(replacement)
        require(replacement['status'] == 'open' and scope_key(contract) == scope_key(replacement), 'Invalid replacement scope/state')
        require(replacement['signalId'] != contract['signalId'], 'Replacement must have a new identity')
        require(replacement['direction'] != contract['direction'] or
                replacement['strategy']['version'] != contract['strategy']['version'], 'Replacement must change direction or strategy')
        boundary = utc(replacement['entry']['observedAt'])
        require(start <= boundary <= now, 'Invalid replacement time')
        limit = min(limit, boundary)
    require(cursor <= limit, 'Evaluation cannot rewind its checkpoint')
    # Do not discard previously known missing history on a shorter retry.
    require(all(utc(g['to']) <= limit for g in contract['coverage']['gaps']), 'Retry must cover known gaps')
    intervals = sorted(history.intervals, key=lambda item: (item.start, item.end))
    unique = []
    for item in intervals:
        _validate_interval(item, now)
        if unique and item == unique[-1]:
            continue
        require(not unique or item.start >= unique[-1].end, 'Overlapping history intervals')
        unique.append(item)
    result = deepcopy(contract)
    coverage = result['coverage']
    coverage.update(status='complete', checkedThrough=stamp(cursor), gaps=[])

    def finish(status, end, reason, *, touch=None, uncertain=None, exact=True):
        result.update(status=status, endedAt=stamp(end), resolvedAt=evaluated_at,
                      retentionUntil=stamp(end + timedelta(days=retention_days(contract['timeframe'], status))))
        result['outcome'] = dict(touchAt=stamp(end) if touch is not None and exact else None,
            touchPrice=touch, observedAt=None, observedPrice=None, uncertainInterval=uncertain,
            reason=reason, supersededBySignalId=replacement['signalId'] if status == 'superseded' else None)
        validate_evaluation(contract, result)
        return result

    def gap(end, unrecoverable=False):
        interval = {'from': stamp(cursor), 'to': stamp(end)}
        coverage.update(status='gap', checkedThrough=stamp(cursor), gaps=[interval])
        if unrecoverable:
            return finish('ambiguous', end, 'unrecoverable_gap', uncertain=interval)
        validate_evaluation(contract, result)
        return result

    sl = contract['entry']['levels']['stopLoss']
    tp = contract['entry']['levels']['targetPrice']
    buy = contract['direction'] == 'BUY'

    def touches(low, high):
        return ((high >= tp, low <= sl) if buy else (low <= tp, high >= sl))

    for item in unique:
        left, right = utc(item.start), utc(item.end)
        if right <= cursor or left >= limit:
            continue
        if left > cursor:
            return gap(min(left, limit))
        end = min(right, limit)
        if item.trades is None:
            if item.low is None:
                return gap(end, item.unrecoverable)
            target, stop = touches(item.low, item.high)
            if target or stop:
                if item.closed_minute:
                    coverage['checkedThrough'] = stamp(end)
                    window = {'from': stamp(cursor), 'to': stamp(end)}
                    if left != cursor or right != end:
                        return finish('ambiguous', end, 'partial_candle_touch', uncertain=window)
                    if target and stop:
                        return finish('ambiguous', end, 'double_touch', uncertain=window)
                    return finish('tp_hit' if target else 'sl_hit', end,
                                  'target_touched_1m' if target else 'stop_touched_1m',
                                  touch=tp if target else sl, uncertain=window, exact=False)
                # A candle crossing entry/deadline cannot locate the movement
                # in the eligible subinterval; request finer evidence.
                if left != cursor or right != end:
                    return gap(end)
                if target and stop:
                    coverage['checkedThrough'] = stamp(end)
                    return finish('ambiguous', end, 'double_touch',
                                  uncertain={'from': stamp(cursor), 'to': stamp(end)})
                return gap(end)  # A single touch still needs its actual time.
        else:
            trades = sorted(set(item.trades), key=lambda t: (t.at, t.sequence if t.sequence is not None else -1))
            for at, grouped in groupby(trades, key=lambda t: t.at):
                time = utc(at)
                if time < cursor or time >= end:
                    continue
                group = list(grouped)
                hits = [(trade, touches(trade.price, trade.price)) for trade in group]
                if any(t.sequence is None for t in group):
                    target = any(hit[0] for _, hit in hits)
                    stop = any(hit[1] for _, hit in hits)
                    if target and stop:
                        uncertain_end = min(time + timedelta(milliseconds=1), end)
                        coverage['checkedThrough'] = stamp(uncertain_end)
                        return finish('ambiguous', uncertain_end, 'double_touch',
                                      uncertain={'from': at, 'to': stamp(uncertain_end)})
                for _, (target, stop) in hits:
                    if target or stop:
                        coverage['checkedThrough'] = at
                        return finish('tp_hit' if target else 'sl_hit', time,
                                      'target_touched' if target else 'stop_touched', touch=tp if target else sl)
        cursor = end
        coverage['checkedThrough'] = stamp(cursor)
        if cursor == limit:
            break
    if cursor < limit:
        # Only an explicitly identified unfinished tail may wait for closure.
        # Any missing prefix above remains a real gap.
        if history.awaiting_close_from is not None and cursor == utc(history.awaiting_close_from):
            minute = cursor.replace(second=0, microsecond=0)
            require(history.market in ('spot', 'usdt_perpetual') and
                    minute <= now < minute + timedelta(minutes=1), 'Invalid unfinished minute')
            coverage.update(status='awaiting_close', checkedThrough=stamp(cursor), gaps=[])
            validate_evaluation(contract, result)
            return result
        return gap(limit)
    if cursor == deadline:
        return finish('expired', deadline, 'validity_elapsed')
    if replacement is not None and cursor == utc(replacement['entry']['observedAt']):
        reason = ('strategy_changed' if contract['strategy']['version'] != replacement['strategy']['version']
                  else 'direction_changed')
        return finish('superseded', cursor, reason)
    validate_evaluation(contract, result)
    return result


def evaluate_and_commit(repository, signal_id, history, *, through, evaluated_at, replacement=None):
    """Read once, evaluate, then CAS. A stale revision must be reloaded by caller.

    Pending gaps persist their checkpoint and keep the existing active slot.
    A replacement is opened only together with the evaluated terminal snapshot.
    """
    stored = repository.get_signal(signal_id)
    require(stored is not None, 'Unknown signal')
    result = evaluate(stored['contract'], history, through=through,
                      evaluated_at=evaluated_at, replacement=replacement)
    if stored['contract']['status'] in TERMINAL:
        from contract_repository import WriteResult
        return WriteResult('duplicate', signal_id, stored['revision'])
    if replacement is not None and result['status'] in TERMINAL and stored['contract']['status'] == 'open':
        return repository.record_observation(replacement, resolved_active=result,
                                              expected_active_revision=stored['revision'])
    return repository.commit_evaluation(signal_id, stored['revision'], result)
