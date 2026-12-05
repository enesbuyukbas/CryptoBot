"""Expiry is a verified no-touch outcome, never a shortcut for missing evidence."""
from copy import deepcopy
from datetime import timedelta
from unittest import TestCase
from unittest.mock import MagicMock

from test_contract_validation import EXAMPLES
from test_market_isolation import futures_contract
from history_provider import millis, timestamp
from outcome_evaluator import EVALUATION_VERSION
from signal_contract import utc
from v1_pipeline import V1Pipeline


class FuturesExpiryTests(TestCase):
    def setUp(self):
        self.c = futures_contract(deepcopy(EXAMPLES['open']))
        self.c['evaluationVersion'] = EVALUATION_VERSION
        self.c['timeframe'] = '1h'
        self.start = millis(self.c['entry']['observedAt'])
        self.end = self.start + 24*3600000
        self.c['validUntil'] = timestamp(self.end)
        self.now = utc(timestamp(self.end)) + timedelta(minutes=5)
        self.price = self.c['entry']['price']

    def candles(self, path, params):
        self.assertTrue(path.endswith('klines'))
        return [[t,self.price,self.price,self.price,self.price,'1',t+59999,'1',1]
                for t in range(params['startTime'], params['endTime']+1,60000)][:params['limit']]

    def test_delayed_full_day_no_touch_expires_only_after_all_windows_verified(self):
        pipeline=V1Pipeline(MagicMock(),self.candles,'a'*40,market='usdt_perpetual',clock=lambda:self.now)
        document={'contract':self.c}
        for expected in ('open','open','expired'):
            document['contract']=pipeline.resolve(document)
            self.assertEqual(document['contract']['status'],expected)
        result=document['contract']
        self.assertEqual(result['endedAt'],self.c['validUntil'])
        self.assertNotEqual(result['endedAt'],result['resolvedAt'])
        self.assertEqual(result['coverage']['checkedThrough'],self.c['validUntil'])
        self.assertEqual(result['retentionUntil'],timestamp(self.end))

    def test_missing_candle_does_not_expire_and_raw_quota_is_no_longer_needed(self):
        for missing in (True, False):
            def get(path, params):
                rows=self.candles(path, params)
                if missing:
                    return [r for r in rows if r[0]!=self.start]
                for row in rows:
                    if row[0]==self.start: row[2]=self.c['entry']['levels']['targetPrice']
                return rows
            pipeline=V1Pipeline(MagicMock(),get,'a'*40,market='usdt_perpetual',clock=lambda:self.now)
            result=pipeline.resolve({'contract':self.c})
            self.assertEqual(result['status'], 'open' if missing else 'tp_hit')
            if missing:
                self.assertEqual(result['coverage']['status'], 'gap')
                self.assertIsNone(result['retentionUntil'])
            else:
                self.assertIsNone(result['outcome']['touchAt'])
                self.assertEqual(result['outcome']['reason'],'target_touched_1m')
