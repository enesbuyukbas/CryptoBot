from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from uuid import uuid4
from bson import json_util

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mongo_test_support import connect_test_database
from signal_snapshot import capture, restore_test
from signal_contract import ContractError
from outcome_evaluator import stamp
from migration_backup_retention import MigrationBackupRetention, COLLECTION, TTL_NAME, TTL_FIELD


class BackupRetentionTests(unittest.TestCase):
    def setUp(self):
        self.client, self.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        for name in self.db.list_collection_names():
            if name != '__test_guard': self.db.drop_collection(name)
        self.now = self.client.admin.command('hello')['localTime'].replace(tzinfo=timezone.utc)
        self.completed = self.now - timedelta(days=1)
        self.db.signal_migration_a05.insert_one({'_id': 'migration', 'state': 'completed',
            'plan': {'now': stamp(self.completed - timedelta(minutes=1))}, 'completedAt': self.completed})
        self.db[COLLECTION].insert_many([
            {'_id': 'legacy', 'collection': 'signals', 'before': {'price': 10}, 'afterHash': 'a'},
            {'_id': 'new', 'collection': 'signals', 'before': {'price': 20}, 'afterHash': 'b', 'migrationId': 'migration'}])
        self.maintenance = MigrationBackupRetention(self.db)
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'snapshot.json'
        self.targets = []

    def tearDown(self):
        for name in self.targets: self.client.drop_database(name)
        self.temp.cleanup()
        self.client.close()

    def snapshot(self):
        snapshot = capture(self.db, writers_paused=True)
        self.path.write_text(json_util.dumps(snapshot, json_options=json_util.CANONICAL_JSON_OPTIONS), encoding='utf-8')
        run = uuid4().hex[:12]
        target = self.client['cryptobot_restore_test_' + run]
        self.targets.append(target.name)
        target['__test_guard'].insert_one({'_id': 'a14-restore', 'runId': run})
        restore_test(target, snapshot, max_logical_bytes=1000000)
        self.restored = target

    def inspect(self, **kwargs):
        return self.maintenance.inspect(self.path, self.restored, now=stamp(self.now), **kwargs)

    def apply(self, plan, budget=0):
        return self.maintenance.apply(plan, self.path, self.restored,
            writers_paused=True, max_immediate_deletions=budget)

    def test_verified_restore_arms_exact_completion_plus_fourteen_days_and_repeat_keeps_date(self):
        self.snapshot()
        before = list(self.db[COLLECTION].find())
        plan = self.inspect()
        self.assertEqual(list(self.db[COLLECTION].find()), before)
        self.assertEqual(plan['immediatelyEligible'], 0)
        self.apply(plan)
        for doc in self.db[COLLECTION].find():
            self.assertEqual(doc[TTL_FIELD], self.completed + timedelta(days=14))
            self.assertEqual(doc['verifiedSnapshotFingerprint'], plan['backupFingerprint'])
        index = self.db[COLLECTION].index_information()[TTL_NAME]
        self.assertEqual(index['expireAfterSeconds'], 0)
        self.assertEqual(index['key'], [(TTL_FIELD, 1)])
        self.apply(self.inspect())
        self.assertEqual(self.db[COLLECTION].count_documents({}), 2)

    def test_unverified_or_changed_backup_is_never_armed(self):
        self.snapshot()
        self.restored[COLLECTION].update_one({'_id': 'new'}, {'$set': {'before.price': 99}})
        with self.assertRaises(ContractError): self.inspect()
        self.assertNotIn(TTL_NAME, self.db[COLLECTION].index_information())
        self.assertEqual(self.db[COLLECTION].count_documents({TTL_FIELD: {'$exists': True}}), 0)

    def test_missing_historical_completion_requires_explicit_review(self):
        self.db.signal_migration_a05.update_one({}, {'$unset': {'completedAt': ''}})
        self.snapshot()
        with self.assertRaises(ContractError): self.inspect()
        plan = self.inspect(reviewed_completion_times={'migration': stamp(self.completed)})
        self.apply(plan)
        self.assertEqual(self.db[COLLECTION].find_one()[TTL_FIELD], self.completed + timedelta(days=14))

    def test_stale_plan_and_running_writers_are_rejected(self):
        self.snapshot();plan = self.inspect()
        with self.assertRaises(ContractError):
            self.maintenance.apply(plan, self.path, self.restored, max_immediate_deletions=0)
        self.db[COLLECTION].insert_one({'_id': 'unbacked', 'before': {'price': 30}})
        with self.assertRaises(ContractError): self.apply(plan)
        self.assertNotIn(TTL_NAME, self.db[COLLECTION].index_information())

    def test_incomplete_migration_is_rejected(self):
        self.db.signal_migration_a05.update_one({}, {'$set': {'state': 'started'}})
        self.snapshot()
        with self.assertRaises(ContractError): self.inspect()

    def test_actual_ttl_deletes_verified_expired_backups_but_keeps_unverified_records(self):
        self.client.admin.command({'setParameter': 1, 'ttlMonitorSleepSecs': 1})
        old = self.now - timedelta(days=15)
        self.db.signal_migration_a05.update_one({}, {'$set': {
            'completedAt': old, 'plan.now': stamp(old - timedelta(minutes=1))}})
        self.snapshot();plan = self.inspect()
        self.assertEqual(plan['immediatelyEligible'], 2)
        with self.assertRaises(ContractError): self.apply(plan)
        self.assertEqual(self.db[COLLECTION].count_documents({TTL_FIELD: {'$exists': True}}), 0)
        self.apply(plan, budget=2)
        self.db[COLLECTION].insert_one({'_id': 'unverified', 'before': {'price': 30}})
        deadline = time.monotonic() + 10
        while self.db[COLLECTION].count_documents({TTL_FIELD: {'$exists': True}}) and time.monotonic() < deadline:
            time.sleep(.2)
        self.assertEqual([d['_id'] for d in self.db[COLLECTION].find()], ['unverified'])
        self.assertEqual(self.restored[COLLECTION].count_documents({}), 2)
        self.assertEqual(self.db.signal_migration_a05.count_documents({}), 1)
