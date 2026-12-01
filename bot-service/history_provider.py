"""Bounded Binance history adapter. HTTP errors/gaps never become terminal evidence."""
from datetime import datetime, timezone
from math import isfinite
from outcome_evaluator import History, Interval, Trade, stamp
from signal_contract import require, utc
from work_budget import checkpoint, DeadlineExceeded


def millis(text):
    return int(utc(text).timestamp() * 1000)


def timestamp(ms):
    return stamp(datetime.fromtimestamp(ms / 1000, timezone.utc))


class BinanceHistoryProvider:
    def __init__(self, get_json, *, max_trade_pages=20):
        self.get_json = get_json
        self.max_trade_pages = max_trade_pages

    def trades(self, symbol, start, end, expected_count=None):
        trades, previous, previous_last = [], None, None
        params = dict(symbol=symbol, startTime=start, endTime=end - 1, limit=1000)
        count = 0
        for _ in range(self.max_trade_pages):
            checkpoint()
            page = self.get_json('/api/v3/aggTrades', params)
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
                require(previous_last is None or first == previous_last + 1, 'Missing underlying trades')
                price = float(row['p'])
                require(isfinite(price) and price > 0, 'Invalid trade price')
                trades.append(Trade(timestamp(at), price, a))
                count += last - first + 1
                previous, previous_last = a, last
            if reached_end or len(page) < 1000:
                require(expected_count is None or count == expected_count, 'Kline/trade count mismatch')
                return tuple(trades)
            require(previous is not None, 'No trade pagination progress')
            params = dict(symbol=symbol, fromId=previous + 1, limit=1000)
        raise ValueError('Trade page budget exhausted; history remains pending')

    def load(self, contract, *, through):
        start = millis(contract['coverage']['checkedThrough'] or contract['entry']['observedAt'])
        end = min(millis(through), millis(contract['validUntil']))
        require(start <= end and end - start <= 1000 * 60000, 'Invalid history window')
        intervals = []
        if start == end:
            return History('binance', 'spot', contract['symbol'], ())
        try:
            rows = self.get_json('/api/v3/klines', dict(symbol=contract['symbol'], interval='1m',
                startTime=start // 60000 * 60000, endTime=end - 1, limit=1000))
            require(isinstance(rows, list), 'Invalid kline response')
            by_time = {}
            previous = None
            for row in rows:
                require(isinstance(row, list) and len(row) >= 9, 'Invalid kline')
                t = row[0]
                require(type(t) is int and t % 60000 == 0 and row[6] == t + 59999,
                        'Invalid minute bounds')
                require(previous is None or t > previous, 'Repeated/regressed kline page')
                previous = t
                by_time[t] = row
            cursor = start
            levels = contract['entry']['levels']
            low_level, high_level = sorted((levels['stopLoss'], levels['targetPrice']))
            while cursor < end:
                checkpoint()
                minute = cursor // 60000 * 60000
                finish = min(minute + 60000, end)
                row = by_time.get(minute)
                require(row is not None, 'Missing minute history')
                low, high = float(row[3]), float(row[2])
                require(isfinite(low) and isfinite(high) and 0 < low <= high, 'Invalid OHLC')
                require(type(row[8]) is int and row[8] >= 0, 'Invalid trade count')
                whole = cursor == minute and finish == minute + 60000
                if whole and low > low_level and high < high_level:
                    intervals.append(Interval(timestamp(cursor), timestamp(finish), low=low, high=high))
                else:
                    # Fetch a complete closed minute when available to cross-check its count.
                    # A partial minute uses the endpoint's inclusive start/end pagination contract.
                    trades = self.trades(contract['symbol'], cursor, finish,
                                         row[8] if whole else None)
                    intervals.append(Interval(timestamp(cursor), timestamp(finish), trades=trades))
                cursor = finish
        except DeadlineExceeded:
            raise
        except (ValueError, KeyError, TypeError, IndexError, RuntimeError):
            # Keep only fully verified prefix intervals; the evaluator records the gap.
            pass
        return History('binance', 'spot', contract['symbol'], tuple(intervals))
