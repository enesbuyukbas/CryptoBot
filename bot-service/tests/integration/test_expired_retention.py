from copy import deepcopy
from datetime import timedelta
import os
import unittest
from bson import ObjectId
from mongo_test_support import connect_test_database
from test_contract_validation import EXAMPLES
from test_market_isolation import futures_contract
from expired_retention import shorten_expired_retention
from signal_contract import utc
from outcome_evaluator import stamp


class ExpiredRetentionTests(unittest.TestCase):
    def setUp(self):
        self.client, self.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        for name in self.db.list_collection_names():
            if name != '__test_guard': self.db.drop_collection(name)

    def tearDown(self):
        self.client.close()

    def test_only_verified_expired_records_and_their_receipts_are_shortened(self):
        originals = []
        for c in EXAMPLES.values():
            for market in ('spot', 'usdt_perpetual'):
                contract = deepcopy(c) if market == 'spot' else futures_contract(c)
                row = {'_id': ObjectId(), 'revision': 1, 'contract': contract}
                if contract['retentionUntil']:
                    row['retentionUntilDate'] = utc(contract['retentionUntil'])
                self.db.signal_v1.insert_one(row)
                self.db.signal_observations_v1.insert_one({'signalId': str(row['_id']), 'action': 'accepted'})
                originals.append(row)
        expected = sum(c['contract']['status'] == 'expired' for c in originals)
        self.assertGreater(expected, 0)
        dry = shorten_expired_retention(self.db)
        self.assertEqual(dry['eligible'], expected)
        self.assertEqual(dry['updated'], 0)
        self.assertEqual(list(self.db.signal_v1.find()), originals)
        result = shorten_expired_retention(self.db, apply=True)
        self.assertEqual(result['updated'], expected)
        for before in originals:
            actual = self.db.signal_v1.find_one({'_id': before['_id']})
            receipt = self.db.signal_observations_v1.find_one({'signalId': str(before['_id'])})
            if before['contract']['status'] != 'expired':
                self.assertEqual(actual, before)
                self.assertNotIn('expireAt', receipt)
                continue
            until = utc(before['contract']['endedAt'])+timedelta(days=1)
            self.assertEqual(actual['contract']['retentionUntil'], stamp(until))
            self.assertEqual(actual['retentionUntilDate'].replace(tzinfo=until.tzinfo), until)
            self.assertEqual(receipt['expireAt'].replace(tzinfo=until.tzinfo), until)
            before['contract']['retentionUntil'] = stamp(until)
            self.assertEqual(actual['contract'], before['contract'])
        self.assertEqual(shorten_expired_retention(self.db, apply=True)['updated'], 0)
