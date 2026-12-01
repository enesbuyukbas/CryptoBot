from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mongo_test_support import connect_test_database
from signal_snapshot import capture, restore_test
from signal_contract import ContractError


class SnapshotRestoreTests(unittest.TestCase):
    def test_restore_preserves_data_and_receipts_without_reenabling_deletion(self):
        client, db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        run = uuid4().hex[:12]
        target = client['cryptobot_restore_test_' + run]
        try:
            for name in db.list_collection_names():
                if name != '__test_guard':
                    db.drop_collection(name)
            db.signals.insert_one({'_id': 'legacy', 'price': 1, 'expires_at': datetime(2099, 1, 1, tzinfo=timezone.utc)})
            db.signals.create_index('expires_at', expireAfterSeconds=0)
            db.signal_observations_v1.insert_one({'_id': 'receipt', 'signalId': 'deleted-lifecycle'})
            with self.assertRaises(ContractError):
                capture(db)
            snapshot = capture(db, writers_paused=True)
            with self.assertRaises(ContractError):
                restore_test(target, snapshot, max_logical_bytes=100000)
            target['__test_guard'].insert_one({'_id': 'a14-restore', 'runId': run})
            with self.assertRaises(ContractError):
                restore_test(target, snapshot, max_logical_bytes=0)
            db.signals.delete_many({})
            db.signal_observations_v1.delete_many({})
            result = restore_test(target, snapshot, max_logical_bytes=100000)
            self.assertEqual(len(result['quarantinedTtlIndexes']), 1)
            self.assertEqual(target.signals.find_one()['price'], 1)
            self.assertIsNotNone(target.signal_observations_v1.find_one({'_id': 'receipt'}))
            self.assertFalse(any('expireAfterSeconds' in i for i in target.signals.list_indexes()))
            with self.assertRaises(ContractError):
                restore_test(target, snapshot, max_logical_bytes=100000)
        finally:
            client.drop_database(target.name)
            client.close()
