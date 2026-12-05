"""Bounded closed-minute evidence shared across a market's signal timeframes.

No trade endpoints, persisted candles, or inference across missing minutes.
The legacy trade providers remain available for offline comparison only.
"""
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from math import isfinite
from threading import Lock
import time

from history_provider import millis, timestamp
from market_contract import SPOT, require_binance_market
from outcome_evaluator import History, Interval
from signal_contract import require
from work_budget import checkpoint, current_budget, DeadlineExceeded


class MinuteHistoryProvider:
    PAGE_MINUTES = 499

    # Accommodate the symbol universe without cache churn. The unchanged 4/s
    # pacer and invocation deadline remain authoritative; this is a hard ceiling.
    def __init__(self, get_json, *, market=SPOT, clock=None, max_pages=1024,
                 max_requests=720, request_interval=.25, monotonic=time.monotonic,
                 sleep=time.sleep):
        self.market = require_binance_market(market)
        self.prefix = '/api/v3' if market == SPOT else '/fapi/v1'
        self.get_json = get_json
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.max_pages, self.max_requests = max_pages, max_requests
        require(max_pages > 0 and max_requests > 0 and request_interval >= 0,
                'Invalid history request/cache bounds')
        self.request_interval, self.monotonic, self.sleep = request_interval, monotonic, sleep
        self._lock, self._rate_lock = Lock(), Lock()
        # Fixed stripes bound lock memory and coalesce overlapping symbol reads.
        self._stripes = [Lock() for _ in range(64)]
        self.clear_cache()

    def clear_cache(self):
        self._pages = OrderedDict()
        self.requests = self.cache_hits = 0
        self.completed_signals = set()
        self.queue_as_of = None
        self._next_request = 0.
        self._phase_limit = self.max_requests

    @contextmanager
    def phase(self, allowance=None):
        allowance = self.max_requests // 2 if allowance is None else allowance
        self._phase_limit = min(self.max_requests, self.requests+allowance)
        try:
            yield
        finally:
            self._phase_limit = self.max_requests

    def _request(self, symbol, start, end):
        with self._rate_lock:
            checkpoint()
            require(self.requests < self._phase_limit, 'Candle request allowance exhausted')
            delay = max(0, self._next_request - self.monotonic())
            if delay:
                budget = current_budget()
                if budget:
                    budget.pause(delay)
                else:
                    self.sleep(delay)
            checkpoint()
            self.requests += 1
            self._next_request = self.monotonic() + self.request_interval
        return self.get_json(self.prefix + '/klines', dict(symbol=symbol, interval='1m',
            startTime=start, endTime=end-1, limit=(end-start)//60000))

    def _page(self, symbol, minute, closed_end):
        width = self.PAGE_MINUTES * 60000
        start = minute // width * width
        end = min(start+width, closed_end)
        key = (symbol, start)
        # The market is fixed per provider. It cannot share prices with another market.
        with self._stripes[hash(symbol) % len(self._stripes)]:
            checkpoint()
            with self._lock:
                cached = self._pages.get(key)
                if cached is not None:
                    self._pages.move_to_end(key)
                    if cached[0] >= end:
                        self.cache_hits += 1
                        return cached[1]
            # Closed evidence is immutable: fetch only newly closed tail minutes.
            request_start = cached[0] if cached else start
            rows = self._request(symbol, request_start, end)
            require(isinstance(rows, list) and len(rows) <= self.PAGE_MINUTES, 'Invalid candle page')
            page, previous = dict(cached[1]) if cached else {}, None
            for row in rows:
                require(isinstance(row, (tuple, list)) and len(row) >= 9, 'Invalid candle')
                at = row[0]
                require(type(at) is int and request_start <= at < end and at % 60000 == 0 and
                        row[6] == at+59999 and (previous is None or at > previous),
                        'Invalid candle bounds/order')
                low, high, opening, close = map(float, (row[3], row[2], row[1], row[4]))
                require(all(isfinite(v) and v > 0 for v in (low, high, opening, close)) and
                        low <= min(opening, close) <= max(opening, close) <= high,
                        'Invalid candle prices')
                page[at] = (low, high)
                previous = at
            # Never cache a missing page: a subsequent retry must be able to repair it.
            if len(page) == (end-start)//60000:
                with self._lock:
                    self._pages[key] = (end, page)
                    while len(self._pages) > self.max_pages:
                        self._pages.popitem(last=False)
            return page

    def load(self, contract, *, through, allow_partial_on_deadline=False, as_of=None):
        require(contract.get('venue') == 'binance' and contract.get('market') == self.market,
                'History market mismatch')
        cursor = millis(contract['coverage']['checkedThrough'] or contract['entry']['observedAt'])
        end = min(millis(through), millis(contract['validUntil']))
        require(cursor <= end, 'Invalid history window')
        # Snapshot closure once; an in-flight request must never promote an open candle.
        closed_end = (millis(as_of) if as_of else int(self.clock().timestamp()*1000))//60000*60000
        intervals, awaiting, failure = [], None, None
        page, page_start = {}, None
        pages_read = 0
        levels = contract['entry']['levels']
        lower, upper = sorted((levels['stopLoss'], levels['targetPrice']))
        try:
            while cursor < end:
                checkpoint()
                minute = cursor//60000*60000
                if minute >= closed_end:
                    awaiting = timestamp(cursor)
                    break
                block = minute//(self.PAGE_MINUTES*60000)
                if page_start != block:
                    # A long historical gap is continued next turn, not unbounded I/O.
                    if pages_read == 2:
                        failure = 'history_window'
                        break
                    page = self._page(contract['symbol'], minute, closed_end)
                    page_start, pages_read = block, pages_read+1
                require(minute in page, 'Missing minute history')
                low, high = page[minute]
                intervals.append(Interval(timestamp(minute), timestamp(minute+60000),
                                          low=low, high=high, closed_minute=True))
                if low <= lower or high >= upper:
                    break
                cursor = min(end, minute+60000)
        except DeadlineExceeded:
            budget = current_budget()
            while budget and budget.parent: budget = budget.parent
            failure = 'provider_rate_limit' if budget and budget.retry_at > budget.clock() else 'time_budget'
            if not allow_partial_on_deadline:
                raise
        except (ValueError, KeyError, TypeError, IndexError, RuntimeError) as exc:
            # Provider errors/limits/missing data are retryable gaps, never expiry.
            failure = ('request_budget' if 'allowance exhausted' in str(exc) else
                       'missing_history' if 'Missing minute' in str(exc) else
                       getattr(exc, 'reason', None) or 'invalid_evidence')
        return History('binance', self.market, contract['symbol'], tuple(intervals), awaiting, failure)
