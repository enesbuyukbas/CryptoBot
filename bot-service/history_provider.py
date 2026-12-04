"""Bounded Binance history adapter. HTTP errors/gaps never become terminal evidence."""
from datetime import datetime, timezone
from math import isfinite
from collections import OrderedDict
from threading import RLock
from outcome_evaluator import History, Interval, Trade, stamp
from signal_contract import require, utc
from work_budget import checkpoint, DeadlineExceeded
from market_contract import SPOT, require_binance_market


def millis(text):
    return int(utc(text).timestamp() * 1000)


def timestamp(ms):
    return stamp(datetime.fromtimestamp(ms / 1000, timezone.utc))


class BinanceHistoryProvider:
    def __init__(self, get_json, *, max_trade_pages=20, max_cached_minutes=512, max_cached_trades=10000, market=SPOT, clock=None):
        self.market = require_binance_market(market)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.prefix = "/api/v3" if market == SPOT else "/fapi/v1"
        self.get_json = get_json
        self.max_trade_pages = max_trade_pages
        require(type(max_cached_minutes) is int and max_cached_minutes >= 0, 'Invalid candle cache budget')
        require(type(max_cached_trades) is int and max_cached_trades >= 0, 'Invalid trade cache budget')
        self.max_cached_minutes = max_cached_minutes
        self.max_cached_trades = max_cached_trades
        self._lock = RLock()
        # Raw Futures pages cost 200 IP weight each. Bound the expensive fallback
        # per invocation so a backlog cannot throttle ordinary candle checks.
        self.clear_cache()

    def clear_cache(self):
        """Invocation-local evidence only; never persisted or shared across Lambdas."""
        with self._lock:
            self._raw_requests_remaining = 6
            self._trade_weight_remaining = 1200
            self._minutes = OrderedDict()
            self._trades = OrderedDict()
            self._trade_count = 0

    def _closed(self, end):
        return end <= int(self.clock().timestamp() * 1000)

    def _on_failure(self, error):
        pass

    def _trade_json(self, path, params):
        if self.market != SPOT:
            weight = 200 if path.endswith('/historicalTrades') else 20
            with self._lock:
                require(self._trade_weight_remaining >= weight, 'Trade history weight allowance exhausted')
                self._trade_weight_remaining -= weight
        return self.get_json(path, params)

    def _remember_minute(self, symbol, row, fetched_before):
        if not self.max_cached_minutes or row[0] + 60000 > fetched_before:
            return
        low, high = float(row[3]), float(row[2])
        if not (isfinite(low) and isfinite(high) and 0 < low <= high and type(row[8]) is int and row[8] >= 0):
            return
        with self._lock:
            key = (symbol, row[0])
            # Only fields used by the evaluator; no mutable upstream list retained.
            self._minutes[key] = (row[0], None, high, low, None, None, row[6], None, row[8])
            self._minutes.move_to_end(key)
            while len(self._minutes) > self.max_cached_minutes:
                self._minutes.popitem(last=False)

    def _cached_minutes(self, symbol, start, end):
        with self._lock:
            keys = [(symbol, minute) for minute in range(start // 60000 * 60000, end, 60000)]
            if not all(key in self._minutes for key in keys):
                return None
            for key in keys: self._minutes.move_to_end(key)
            return [self._minutes[key] for key in keys]

    def _remember_trades(self, key, count, trades):
        if not self.max_cached_minutes or not self.max_cached_trades or len(trades) > self.max_cached_trades:
            return
        with self._lock:
            previous = self._trades.pop(key, None)
            if previous is not None: self._trade_count -= len(previous[1])
            self._trades[key] = (count, trades)
            self._trade_count += len(trades)
            while self._trade_count > self.max_cached_trades or len(self._trades) > self.max_cached_minutes:
                _, removed = self._trades.popitem(last=False)
                self._trade_count -= len(removed[1])

    def trades(self, symbol, start, end, expected_count=None):
        checkpoint()
        key = (symbol, start, end)
        cacheable = (expected_count is not None and start % 60000 == 0 and
                     end == start + 60000 and self._closed(end))
        if cacheable:
            with self._lock:
                cached = self._trades.get(key)
                if cached is not None and cached[0] == expected_count:
                    self._trades.move_to_end(key)
                    return cached[1]
                if cached is not None:
                    self._trade_count -= len(self._trades.pop(key)[1])
        trades, previous, previous_last = [], None, None
        params = dict(symbol=symbol, startTime=start, endTime=end - 1, limit=1000)
        count = 0
        for _ in range(self.max_trade_pages):
            checkpoint()
            page = self._trade_json(self.prefix + '/aggTrades', params)
            require(isinstance(page, list) and len(page) <= 1000, 'Invalid aggregate trade page')
            reached_end = False
            for row in page:
                a, at, first, last = (row[k] for k in ('a', 'T', 'f', 'l'))
                require(all(type(x) is int and x >= 0 for x in (a, at, first, last)) and first <= last,
                        'Invalid trade identity')
                if at >= end:
                    reached_end = True
                    break
                require(start <= at and (not trades or at >= millis(trades[-1].at)), 'Regressed trade time')
                require(previous is None or a == previous + 1, 'Missing/repeated aggregate trade')
                if previous_last is not None and first != previous_last + 1 and self.market != SPOT and cacheable:
                    # Futures aggregate IDs may be consecutive while their raw
                    # execution ranges are not. Verify the full closed minute
                    # against raw IDs/counts instead of accepting partial evidence.
                    result = self.raw_futures_trades(symbol, start, end, expected_count)
                    self._remember_trades(key, expected_count, result)
                    return result
                require(previous_last is None or first == previous_last + 1, 'Missing underlying trades')
                price = float(row['p'])
                require(isfinite(price) and price > 0, 'Invalid trade price')
                trades.append(Trade(timestamp(at), price, a))
                count += last - first + 1
                previous, previous_last = a, last
            if reached_end or len(page) < 1000:
                if self.market != SPOT and expected_count is not None and count != expected_count:
                    # Futures aggregates can straddle a minute boundary. Reconcile
                    # actual execution timestamps; never waive the candle count.
                    result = self.raw_futures_trades(symbol, start, end, expected_count)
                    if cacheable: self._remember_trades(key, expected_count, result)
                    return result
                require(expected_count is None or count == expected_count, 'Kline/trade count mismatch')
                result = tuple(trades)
                if cacheable: self._remember_trades(key, count, result)
                return result
            require(previous is not None, 'No trade pagination progress')
            params = dict(symbol=symbol, fromId=previous + 1, limit=1000)
        raise ValueError('Trade page budget exhausted; history remains pending')

    def raw_futures_trades(self, symbol, start, end, expected_count):
        require(self.market != SPOT, 'Raw Futures history cannot serve Spot')
        checkpoint()
        # Start before a possible 100ms aggregate crossing the left boundary.
        seed = self._trade_json(self.prefix + '/aggTrades', dict(symbol=symbol,
            startTime=max(0, start-1000), endTime=end-1, limit=1))
        require(isinstance(seed, list) and len(seed) == 1, 'Missing raw history starting point')
        first = seed[0]['f']
        require(type(first) is int and first >= 0, 'Invalid raw history starting ID')
        result, previous_time = [], None
        for _ in range(self.max_trade_pages):
            checkpoint()
            with self._lock:
                require(self._raw_requests_remaining > 0, 'Raw history request allowance exhausted')
                self._raw_requests_remaining -= 1
            page = self._trade_json(self.prefix + '/historicalTrades', dict(symbol=symbol, fromId=first, limit=500))
            require(isinstance(page, list) and len(page) <= 500, 'Invalid raw trade page')
            for row in page:
                identity, at = row['id'], row['time']
                # IDs can skip non-public executions. Strict forward progress plus
                # the closed candle count establishes public-trade completeness.
                require(type(identity) is int and identity >= first, 'Repeated/regressed raw trade')
                require(type(at) is int and at >= 0 and (previous_time is None or at >= previous_time), 'Regressed raw trade time')
                if at >= end:
                    require(len(result) == expected_count, 'Kline/raw trade count mismatch')
                    return tuple(result)
                price = float(row['price'])
                require(isfinite(price) and price > 0, 'Invalid raw trade price')
                if at >= start: result.append(Trade(timestamp(at), price, identity))
                first, previous_time = identity+1, at
            # A short Futures page is not EOF: filtered IDs can reduce its size.
            # Continue from the last returned ID until the time boundary or empty page.
            if not page:
                require(len(result) == expected_count, 'Kline/raw trade count mismatch')
                return tuple(result)
        raise ValueError('Raw trade page budget exhausted; history remains pending')

    def load(self, contract, *, through, allow_partial_on_deadline=False):
        require(contract.get('venue') == 'binance' and contract.get('market') == self.market, 'History market mismatch')
        start = millis(contract['coverage']['checkedThrough'] or contract['entry']['observedAt'])
        end = min(millis(through), millis(contract['validUntil']))
        require(start <= end and end - start <= 1000 * 60000, 'Invalid history window')
        intervals = []
        awaiting_close_from = None
        if start == end:
            return History('binance', self.market, contract['symbol'], ())
        try:
            checkpoint()
            fetched_before = int(self.clock().timestamp() * 1000)
            rows = self._cached_minutes(contract['symbol'], start, end)
            if rows is None:
                # Futures kline weight scales with the requested limit. Most
                # outcome checks need only minutes, not a 1,000-row response.
                limit = (min(1000, (end - start // 60000 * 60000 + 59999) // 60000)
                         if self.market != SPOT else 1000)
                rows = self.get_json(self.prefix + '/klines', dict(symbol=contract['symbol'], interval='1m',
                    startTime=start // 60000 * 60000, endTime=end - 1, limit=limit))
            require(isinstance(rows, list), 'Invalid kline response')
            by_time = {}
            previous = None
            for row in rows:
                require(isinstance(row, (list, tuple)) and len(row) >= 9, 'Invalid kline')
                t = row[0]
                require(type(t) is int and t % 60000 == 0 and row[6] == t + 59999,
                        'Invalid minute bounds')
                require(previous is None or t > previous, 'Repeated/regressed kline page')
                previous = t
                by_time[t] = row
            for row in rows:
                self._remember_minute(contract['symbol'], row, fetched_before)
            cursor = start
            levels = contract['entry']['levels']
            low_level, high_level = sorted((levels['stopLoss'], levels['targetPrice']))
            while cursor < end:
                checkpoint()
                minute = cursor // 60000 * 60000
                finish = min(minute + 60000, end)
                if self.market != SPOT and minute + 60000 > fetched_before:
                    awaiting_close_from = timestamp(cursor)
                    break
                row = by_time.get(minute)
                require(row is not None, 'Missing minute history')
                low, high = float(row[3]), float(row[2])
                require(isfinite(low) and isfinite(high) and 0 < low <= high, 'Invalid OHLC')
                require(type(row[8]) is int and row[8] >= 0, 'Invalid trade count')
                whole = cursor == minute and finish == minute + 60000
                # A closed candle that touches neither level also proves no
                # touch in any subinterval (entry/deadline may split the candle).
                # Touching candles still require complete chronological trades.
                if low > low_level and high < high_level and (whole or minute + 60000 <= fetched_before):
                    intervals.append(Interval(timestamp(cursor), timestamp(finish), low=low, high=high))
                else:
                    # Fetch a complete closed minute when available to cross-check its count.
                    # A partial minute uses the endpoint's inclusive start/end pagination contract.
                    if self.market != SPOT:
                        # Futures evidence must reconcile against a full closed minute.
                        # Missing/omitted aggregate trades must remain a coverage gap,
                        # especially when entry falls inside a candle.
                        require(minute + 60000 <= fetched_before, 'Unfinished Futures minute')
                        complete = self.trades(contract['symbol'], minute, minute + 60000, row[8])
                        trades = tuple(t for t in complete if cursor <= millis(t.at) < finish)
                    else:
                        trades = self.trades(contract['symbol'], cursor, finish,
                                             row[8] if whole else None)
                    intervals.append(Interval(timestamp(cursor), timestamp(finish), trades=trades))
                    # Verified chronological trades already settle the outcome.
                    # Later minutes cannot change which level was touched first.
                    if self.market != SPOT and any(t.price <= low_level or t.price >= high_level for t in trades):
                        break
                cursor = finish
        except DeadlineExceeded as exc:
            self._on_failure(exc)
            if not allow_partial_on_deadline:
                raise
        except (ValueError, KeyError, TypeError, IndexError, RuntimeError) as exc:
            self._on_failure(exc)
            # Keep only fully verified prefix intervals; the evaluator records the gap.
            pass
        return History('binance', self.market, contract['symbol'], tuple(intervals), awaiting_close_from)
