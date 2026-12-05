"""Small, signal-scoped raw-page checkpoints; never terminal before reconciliation."""
from contextvars import ContextVar
from collections import deque
import time
from copy import deepcopy
import hashlib
import json
from math import isfinite

from history_provider import BinanceHistoryProvider, millis, timestamp
from outcome_evaluator import Trade
from signal_contract import require
from work_budget import checkpoint, DeadlineExceeded, current_budget
from http_client import UpstreamError

_state = ContextVar('futures_evidence_state', default=None)


class FuturesEvidence(BinanceHistoryProvider):
    def clear_cache(self):
        super().clear_cache()
        self._lane_remaining = None
        self._weight_spent = deque()
        self.weight_clock = time.monotonic

    def reserve_tracking_weight(self, has_resumable):
        # Keep the existing total ceiling. A single old minute must not consume
        # the allowance needed to start tracking fresh signals.
        with self._lock:
            # Reuse quota only after the requests that consumed it are at least
            # a minute old. Calling this again must never reset an active window.
            now = self.weight_clock()
            while self._weight_spent and self._weight_spent[0][0] <= now - 60:
                _, weight = self._weight_spent.popleft()
                self._trade_weight_remaining = min(1200, self._trade_weight_remaining + weight)
            resume = min(800, self._trade_weight_remaining) if has_resumable else 0
            self._lane_remaining = {'resume': resume,
                                    'fresh': self._trade_weight_remaining - resume}

    def release_resume_weight(self):
        """The sequential old-work phase ended; lend its unused share to fresh work."""
        with self._lock:
            if self._lane_remaining is not None:
                self._lane_remaining['fresh'] += self._lane_remaining['resume']
                self._lane_remaining['resume'] = 0

    def _trade_json(self, path, params):
        weight = 200 if path.endswith('/historicalTrades') else 20
        state = _state.get()
        lane = state['lane'] if state else 'fresh'
        raw = path.endswith('/historicalTrades')
        with self._lock:
            # Lease a useful fresh quantum before aggregate probing. Concurrent
            # readers must not each spend a seed and leave nobody a raw page.
            if (state and lane == 'fresh' and self._lane_remaining is not None
                    and not raw and not state.get('leased')):
                require(self._lane_remaining[lane] >= weight + 220,
                        'Trade history weight allowance exhausted')
                self._lane_remaining[lane] -= 220
                state.update(leased=True, held=220)
            held = state.get('held', 0) if state else 0
            from_hold = min(held, weight) if raw or params.get('limit') == 1 else 0
            if raw and state and lane == 'resume' and self._lane_remaining is not None:
                require(state.get('raw_pages', 0) < 2, 'Trade history weight allowance exhausted')
            require(self._trade_weight_remaining >= weight and
                    (self._lane_remaining is None or self._lane_remaining[lane] >= weight-from_hold),
                    'Trade history weight allowance exhausted')
            self._trade_weight_remaining -= weight
            self._weight_spent.append((self.weight_clock(), weight))
            if self._lane_remaining is not None:
                self._lane_remaining[lane] -= weight-from_hold
            if state:
                state['held'] = held-from_hold
                if raw:
                    state['raw_pages'] = state.get('raw_pages', 0)+1
        return self.get_json(path, params)

    def load_resumable(self, contract, *, through, saved=None, lane=None):
        require(lane in (None, 'resume', 'fresh'), 'Invalid tracking lane')
        state = {'contract': contract, 'progress': deepcopy((saved or {}).get('progress')),
                 'reason': None, 'lane': lane or ('resume' if (saved or {}).get('progress') else 'fresh')}
        token = _state.set(state)
        try:
            history = self.load(contract, through=through, allow_partial_on_deadline=True)
            if history.awaiting_close_from is not None:
                state['reason'] = 'awaiting_close'
                state['progress'] = None
            elif state['reason'] is None:
                state['progress'] = None
            return history, {'reason': state['reason'], 'progress': state['progress']}
        finally:
            with self._lock:
                if self._lane_remaining is not None:
                    self._lane_remaining[state['lane']] += state.get('held', 0)
            _state.reset(token)

    def _on_failure(self, error):
        state = _state.get()
        if state is None:
            return
        message = str(error)
        budget = current_budget()
        while budget and budget.parent:
            budget = budget.parent
        if budget and budget.retry_at > budget.clock():
            reason = 'provider_rate_limit'
        elif isinstance(error, DeadlineExceeded):
            reason = 'time_budget'
        elif 'allowance exhausted' in message:
            reason = 'request_budget'
        elif 'page budget exhausted' in message:
            reason = 'page_budget'
        elif isinstance(error, UpstreamError):
            reason = error.reason or ('provider_timeout' if '408' in message or 'Timeout' in message else 'provider_error')
        elif 'count mismatch' in message:
            reason = 'count_mismatch'
        elif 'Missing' in message:
            reason = 'missing_history'
        else:
            reason = 'invalid_evidence'
        state['reason'] = reason
        if reason in ('count_mismatch', 'invalid_evidence'):
            state['progress'] = None

    def _remember_trades(self, key, count, trades):
        # Raw results below are compressed for one signal's levels and boundaries.
        # Never share that result with another signal for the same symbol/minute.
        pass

    def trades(self, symbol, start, end, expected_count=None):
        state = _state.get()
        if state and state['progress']:
            if state['progress'].get('key') == self._key(symbol, start, end, expected_count):
                return self.raw_futures_trades(symbol, start, end, expected_count)
            state['progress'] = None
        try:
            return super().trades(symbol, start, end, expected_count)
        except ValueError as error:
            can_start_raw = state is not None and state.get('held', 0) >= 220
            if state is not None and expected_count is not None and (
                    'Trade page budget exhausted' in str(error) or
                    (can_start_raw and 'allowance exhausted' in str(error))):
                # Very busy aggregate minutes must also gain a durable cursor.
                return self.raw_futures_trades(symbol, start, end, expected_count)
            raise

    def _key(self, symbol, start, end, count):
        contract = _state.get()['contract']
        scope = [contract['venue'], contract['market'], symbol, contract['signalId'],
                 contract['entry'], contract['validUntil'], start, end, count]
        return hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def raw_futures_trades(self, symbol, start, end, expected_count):
        state = _state.get()
        if state is None:
            return super().raw_futures_trades(symbol, start, end, expected_count)
        key = self._key(symbol, start, end, expected_count)
        progress = state['progress']
        if progress and progress.get('key') == key:
            # BSON decodes millisecond timestamps/large IDs as Int64 (an int
            # subclass). Normalize only genuine integers, never strings/bools.
            for name in ('nextId', 'count', 'lastTime'):
                value = progress.get(name)
                if isinstance(value, int) and not isinstance(value, bool):
                    progress[name] = int(value)
            if isinstance(progress.get('touch'), list) and len(progress['touch']) == 3:
                for index in (0, 2):
                    value = progress['touch'][index]
                    if isinstance(value, int) and not isinstance(value, bool):
                        progress['touch'][index] = int(value)
        if not progress or progress.get('key') != key:
            checkpoint()
            seed = self._trade_json(self.prefix + '/aggTrades', dict(symbol=symbol,
                startTime=max(0, start-1000), endTime=end-1, limit=1))
            require(isinstance(seed, list) and len(seed) == 1, 'Missing raw history starting point')
            first = seed[0]['f']
            require(type(first) is int and first >= 0, 'Invalid raw history starting ID')
            progress = dict(key=key, nextId=first, count=0, lastTime=None, touch=None)
            state['progress'] = progress
        require(type(progress.get('nextId')) is int and progress['nextId'] >= 0 and
                type(progress.get('count')) is int and 0 <= progress['count'] <= expected_count,
                'Invalid saved evidence progress')
        require(progress.get('lastTime') is None or type(progress['lastTime']) is int and
                0 <= progress['lastTime'] < end, 'Invalid saved evidence time')
        c = state['contract']
        left = max(start, millis(c['coverage']['checkedThrough'] or c['entry']['observedAt']))
        right = min(end, millis(c['validUntil']))
        low, high = sorted((c['entry']['levels']['stopLoss'], c['entry']['levels']['targetPrice']))
        touch = progress.get('touch')
        require(touch is None or (isinstance(touch, list) and len(touch) == 3 and
                type(touch[0]) is int and left <= touch[0] < right and
                isinstance(touch[1], (int, float)) and isfinite(touch[1]) and touch[1] > 0 and
                (touch[1] <= low or touch[1] >= high) and type(touch[2]) is int and
                0 <= touch[2] < progress['nextId']), 'Invalid saved evidence touch')
        for _ in range(self.max_trade_pages):
            checkpoint()
            page = self._trade_json(self.prefix + '/historicalTrades',
                dict(symbol=symbol, fromId=progress['nextId'], limit=500))
            require(isinstance(page, list) and len(page) <= 500, 'Invalid raw trade page')
            # Publish a checkpoint only after validating the entire page.
            next_progress = deepcopy(progress)
            complete = not page
            for row in page:
                identity, at = row['id'], row['time']
                require(type(identity) is int and identity >= next_progress['nextId'], 'Repeated/regressed raw trade')
                require(type(at) is int and at >= 0 and (next_progress['lastTime'] is None or
                        at >= next_progress['lastTime']), 'Regressed raw trade time')
                if at >= end:
                    complete = True
                    break
                price = float(row['price'])
                require(isfinite(price) and price > 0, 'Invalid trade price')
                if at >= start:
                    next_progress['count'] += 1
                if next_progress['touch'] is None and left <= at < right and (price <= low or price >= high):
                    next_progress['touch'] = [at, price, identity]
                next_progress.update(nextId=identity+1, lastTime=at)
            require(next_progress['count'] <= expected_count, 'Kline/raw trade count mismatch')
            if complete:
                require(next_progress['count'] == expected_count, 'Kline/raw trade count mismatch')
                state['progress'] = None
                hit = next_progress['touch']
                return (Trade(timestamp(hit[0]), hit[1], hit[2]),) if hit else ()
            progress = next_progress
            state['progress'] = progress
        raise ValueError('Raw trade page budget exhausted; history remains pending')
