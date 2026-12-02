"""Deterministic market boundary fixtures; calculation, writer and evaluator remain real."""
from datetime import timedelta
import numpy as np
import pandas as pd
from history_provider import millis


def raw_history(now):
    prices = 100 + np.cumsum(np.random.default_rng(77).normal(.1, 1, 2000))
    index = pd.date_range(end=now - timedelta(minutes=16), periods=2000, freq='15min', tz='UTC')
    return pd.DataFrame(dict(open=prices, high=prices * 1.01, low=prices * .99,
        close=prices, volume=np.full(2000, 100.), close_time=index + pd.Timedelta(minutes=15)), index=index)


class FixtureMarket:
    def __init__(self, price):
        self.price = price
        self.entry_ms = None
        self.levels = None
        self.mode = 'quiet'

    def get(self, path, params):
        if path.endswith('ticker/price'):
            return {'symbol': params['symbol'], 'price': str(self.price)}
        if self.mode == 'missing':
            return []
        if path.endswith('klines'):
            start = params['startTime'] // 60000 * 60000
            end = params['endTime']
            rows = []
            for t in range(start, end + 1, 60000):
                touched = self.mode == 'sl_then_tp' and self.entry_ms // 60000 * 60000 == t
                high = self.levels['targetPrice'] + 1 if touched else self.price + .01
                low = self.levels['stopLoss'] - 1 if touched else self.price - .01
                rows.append([t,str(self.price),str(high),str(low),str(self.price),'1',t+59999,'1',2 if touched else 0])
            return rows
        if path.endswith('aggTrades'):
            if self.mode != 'sl_then_tp': return []
            rows = [dict(a=1,f=1,l=1,T=self.entry_ms+1,p=str(self.levels['stopLoss'])),
                    dict(a=2,f=2,l=2,T=self.entry_ms+2,p=str(self.levels['targetPrice']))]
            return [r for r in rows if params.get('startTime', 0) <= r['T'] <= params.get('endTime', 2**63)
                    and r['a'] >= params.get('fromId', 0)]
        raise AssertionError('Unexpected market path: ' + path)
