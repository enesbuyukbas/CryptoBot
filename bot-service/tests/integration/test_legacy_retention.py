from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from uuid import uuid4

from bson import json_util

sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[1])]
from mongo_test_support import connect_test_database
from signal_contract import ContractError
from signal_migration import SignalMigration
from signal_snapshot import capture, restore_test
from legacy_retention import LegacyRetention, LEGACY_TTL_NAME, LEGACY_TTL_FIELD
from v1_pipeline import V1Pipeline


class LegacyRetentionTests(unittest.TestCase):
    def setUp(self):
        self.client, self.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        for name in self.db.list_collection_names():
            if name != '__test_guard': self.db.drop_collection(name)
        self.run = uuid4().hex[:12]
        self.restored = self.client['cryptobot_restore_test_' + self.run]
        self.folder = tempfile.TemporaryDirectory(prefix='cryptobot-legacy-backup-')
        self.path = Path(self.folder.name) / 'backup.json'
        self.retention = LegacyRetention(self.db)

    def tearDown(self):
        self.client.drop_database(self.restored.name)
        self.client.close()
        self.folder.cleanup()

    def now(self):
        return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')

    def prepare(self, *, expired=False):
        # Future dates keep the original TTL from racing the pre-migration backup.
        start = datetime.now(timezone.utc).replace(microsecond=0)
        self.db.signals.insert_many([
            {'_id': 'short', 'timeframe': '15m', 'created_at': start, 'expires_at': start + timedelta(days=3)},
            {'_id': 'long', 'timeframe': '1d', 'created_at': start, 'expires_at': start + timedelta(days=60)},
            {'_id': 'unknown', 'timeframe': '1h', 'price': 1}])
        self.db.signals.create_index('expires_at', expireAfterSeconds=0)
        self.db.signals.create_index('created_at', expireAfterSeconds=30 * 86400)
        snapshot = capture(self.db, writers_paused=True)
        if expired:
            # Build a past-dated fixture only after disabling the original TTL.
            self.db.signals.drop_index('expires_at_1')
            self.db.signals.drop_index('created_at_1')
            past = start - timedelta(days=10)
            self.db.signals.update_one({'_id': 'short'}, {'$set': {'expires_at': past}})
            for doc in snapshot['collections']['signals']['documents']:
                if doc['_id'] == 'short': doc['expires_at'] = past
            from signal_migration import fingerprint
            snapshot['fingerprint'] = fingerprint(snapshot['collections'])
        self.path.write_text(json_util.dumps(snapshot), encoding='utf-8')
        self.restored['__test_guard'].insert_one({'_id': 'a14-restore', 'runId': self.run})
        restore_test(self.restored, snapshot, max_logical_bytes=1_000_000)
        migration = SignalMigration(self.db)
        migration.apply(migration.inspect(now=self.now()), max_logical_bytes=1_000_000,
                        max_immediate_deletions=0, writers_paused=True)
        return start

    def apply(self, budget=0):
        plan = self.retention.inspect(self.path, self.restored, now=self.now())
        return self.retention.apply(plan, self.path, self.restored,
                                    max_immediate_deletions=budget, writers_paused=True)

    def test_original_dates_and_earliest_original_policy_are_preserved(self):
        start = self.prepare()
        result = self.apply()
        self.assertEqual(result['unknownExpiry'], 1)
        self.assertEqual(self.db.signals.find_one({'_id': 'short'})[LEGACY_TTL_FIELD], start + timedelta(days=3))
        self.assertEqual(self.db.signals.find_one({'_id': 'long'})[LEGACY_TTL_FIELD], start + timedelta(days=30))
        self.assertNotIn(LEGACY_TTL_FIELD, self.db.signals.find_one({'_id': 'unknown'}))
        self.assertEqual(self.apply()['count'], 3)
        # A later migration must not silently disable the verified cleanup.
        migration = SignalMigration(self.db)
        migration.apply(migration.inspect(now=self.now()), max_logical_bytes=1_000_000,
                        max_immediate_deletions=0, writers_paused=True)
        self.assertIn(LEGACY_TTL_NAME, self.db.signals.index_information())
        V1Pipeline(self.db, lambda *a: None, 'a' * 40).initialize()

    def test_real_ttl_removes_due_legacy_only_after_verified_restore(self):
        self.prepare(expired=True)
        with self.assertRaises(ContractError): self.apply(budget=0)
        self.assertNotIn(LEGACY_TTL_NAME, self.db.signals.index_information())
        self.assertEqual(self.db.signals.count_documents({}), 3)
        self.apply(budget=1)
        self.client.admin.command({'setParameter': 1, 'ttlMonitorSleepSecs': 1})
        deadline = time.monotonic() + 10
        while self.db.signals.find_one({'_id': 'short'}) and time.monotonic() < deadline:
            time.sleep(.1)
        self.assertIsNone(self.db.signals.find_one({'_id': 'short'}))
        self.assertEqual(self.db.signals.count_documents({}), 2)
        self.assertIsNotNone(self.restored.signals.find_one({'_id': 'short'}))

    def test_tampered_file_or_restore_blocks_before_date_writes(self):
        self.prepare()
        self.restored.signals.update_one({'_id': 'short'}, {'$set': {'price': 999}})
        with self.assertRaises(ContractError): self.apply()
        self.assertEqual(self.db.signals.count_documents({LEGACY_TTL_FIELD: {'$exists': True}}), 0)
        self.restored.signals.update_one({'_id': 'short'}, {'$unset': {'price': ''}})
        snapshot = json_util.loads(self.path.read_text(encoding='utf-8'))
        snapshot['fingerprint'] = 'bad'
        self.path.write_text(json_util.dumps(snapshot), encoding='utf-8')
        with self.assertRaises(ContractError): self.apply()
        self.assertNotIn(LEGACY_TTL_NAME, self.db.signals.index_information())

    def test_changed_source_and_missing_pause_block_activation(self):
        self.prepare()
        plan = self.retention.inspect(self.path, self.restored, now=self.now())
        with self.assertRaises(ContractError):
            self.retention.apply(plan, self.path, self.restored, max_immediate_deletions=0)
        self.db.signals.update_one({'_id': 'short'}, {'$set': {'price': 5}})
        with self.assertRaises(ContractError):
            self.retention.apply(plan, self.path, self.restored, max_immediate_deletions=0, writers_paused=True)
        self.assertNotIn(LEGACY_TTL_NAME, self.db.signals.index_information())

    def test_partial_failure_leaves_ttl_disabled_and_can_resume(self):
        from unittest.mock import patch
        from pymongo.collection import Collection
        self.prepare()
        original = Collection.update_one
        calls = [0]
        def fail(collection, *args, **kwargs):
            if collection.name == 'signals':
                calls[0] += 1
                if calls[0] == 2: raise RuntimeError('injected write failure')
            return original(collection, *args, **kwargs)
        with patch.object(Collection, 'update_one', fail):
            with self.assertRaises(RuntimeError): self.apply()
        self.assertNotIn(LEGACY_TTL_NAME, self.db.signals.index_information())
        self.assertEqual(self.apply()['count'], 3)
        self.assertIn(LEGACY_TTL_NAME, self.db.signals.index_information())
