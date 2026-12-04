from copy import deepcopy
from datetime import datetime, timedelta, timezone
import time
import os
import unittest
from bson import ObjectId
from mongo_test_support import connect_test_database
from test_contract_validation import EXAMPLES
from test_market_isolation import futures_contract
from expired_retention import shorten_expired_retention
from signal_contract import utc, ContractError
from outcome_evaluator import stamp


class ExpiredRetentionTests(unittest.TestCase):
    def setUp(self):
        self.client, self.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        for name in self.db.list_collection_names():
            if name != '__test_guard': self.db.drop_collection(name)

    def tearDown(self):
        self.client.close()

    def test_only_verified_expired_records_are_shortened_and_receipts_are_preserved(self):
        originals = []
        for c in EXAMPLES.values():
            for market in ('spot', 'usdt_perpetual'):
                contract = deepcopy(c) if market == 'spot' else futures_contract(c)
                row = {'_id': ObjectId(), 'revision': 1, 'contract': contract}
                if contract['retentionUntil']:
                    row['retentionUntilDate'] = utc(contract['retentionUntil'])
                self.db.signal_v1.insert_one(row)
                self.db.signal_observations_v1.insert_one({'signalId': str(row['_id']), 'action': 'accepted',
                    'expireAt': datetime.now(timezone.utc) + timedelta(days=1)})
                originals.append(row)
        receipts = list(self.db.signal_observations_v1.find())
        bist = {'_id': 'bist', 'contract': {'venue':'bist','market':'equity','status':'expired'}}
        self.db.signal_v1.insert_one(bist)
        originals.append(bist)
        expected = sum(c['contract']['status'] == 'expired' and c['contract']['venue']=='binance' for c in originals)
        self.assertGreater(expected, 0)
        dry = shorten_expired_retention(self.db)
        self.assertEqual(dry['eligible'], expected)
        self.assertEqual(dry['updated'], 0)
        self.assertEqual(list(self.db.signal_v1.find()), originals)
        result = shorten_expired_retention(self.db, apply=True)
        self.assertEqual(result['updated'], expected)
        for before in originals:
            actual = self.db.signal_v1.find_one({'_id': before['_id']})
            if before['contract']['status'] != 'expired' or before['contract']['venue'] != 'binance':
                self.assertEqual(actual, before)
                continue
            until = utc(before['contract']['endedAt'])
            self.assertEqual(actual['contract']['retentionUntil'], stamp(until))
            self.assertEqual(actual['retentionUntilDate'].replace(tzinfo=until.tzinfo), until)
            before['contract']['retentionUntil'] = stamp(until)
            self.assertEqual(actual['contract'], before['contract'])
        self.assertEqual(shorten_expired_retention(self.db, apply=True)['updated'], 0)
        self.assertEqual(list(self.db.signal_observations_v1.find()), receipts)

    def test_unverified_expiry_is_rejected_without_any_write(self):
        c = deepcopy(EXAMPLES['expired'])
        c['coverage']['status'] = 'gap'
        row={'_id':ObjectId(),'revision':1,'contract':c}
        self.db.signal_v1.insert_one(row)
        with self.assertRaises(ContractError):
            shorten_expired_retention(self.db,apply=True)
        self.assertEqual(self.db.signal_v1.find_one(),row)

    def test_ttl_deletes_confirmed_expiries_only_and_leaves_controls_and_bist(self):
        from runtime_schema import TTL_FILTER, TTL_NAME
        expired=[]
        for market in ('spot','usdt_perpetual'):
            c=deepcopy(EXAMPLES['expired']) if market=='spot' else futures_contract(EXAMPLES['expired'])
            # Exercise compatibility with the previous one-day policy.
            c['retentionUntil']=stamp(utc(c['endedAt'])+timedelta(days=1))
            row={'_id':ObjectId(),'revision':1,'contract':c,'retentionUntilDate':utc(c['retentionUntil'])}
            self.db.signal_v1.insert_one(row); expired.append(row['_id'])
            pending=deepcopy(EXAMPLES['open']) if market=='spot' else futures_contract(EXAMPLES['open'])
            self.db.signal_v1.insert_one({'_id':ObjectId(),'revision':1,'contract':pending})
        pending_before=list(self.db.signal_v1.find({'contract.status':'open'}))
        controls={'_id':'durable','activeSignalId':None,'lastCandleClosedAt':'saved'}
        self.db.signal_scopes_v1.insert_one(controls)
        receipt={'_id':'receipt','signalId':str(expired[0]),'expireAt':datetime.now(timezone.utc).replace(microsecond=0)+timedelta(days=1)}
        self.db.signal_observations_v1.insert_one(receipt)
        bist={'_id':'bist','analysis':'unchanged'}
        self.db.bist_equity_latest.insert_one(bist)
        shorten_expired_retention(self.db,apply=True)
        self.db.signal_v1.create_index('retentionUntilDate',name=TTL_NAME,
            expireAfterSeconds=0,partialFilterExpression=TTL_FILTER)
        self.client.admin.command({'setParameter':1,'ttlMonitorSleepSecs':1})
        deadline=time.monotonic()+10
        while self.db.signal_v1.count_documents({'_id':{'$in':expired}}) and time.monotonic()<deadline:
            time.sleep(.1)
        self.assertEqual(self.db.signal_v1.count_documents({'_id':{'$in':expired}}),0)
        self.assertEqual(list(self.db.signal_v1.find()),pending_before)
        self.assertEqual(self.db.signal_scopes_v1.find_one(),controls)
        self.assertEqual(self.db.signal_observations_v1.find_one(),receipt)
        self.assertEqual(self.db.bist_equity_latest.find_one(),bist)
