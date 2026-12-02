from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

from bson import ObjectId

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'bot-service'))
sys.path.insert(0, str(ROOT / 'bot-service/tests'))
from contract_repository import ContractRepository
from mongo_test_support import connect_test_database
from signal_contract import ContractError, utc
from signal_migration import SignalMigration, TTL_NAME
from test_contract_repository import candidate, resolution


class MigrationIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client, cls.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        cls.client.admin.command({'setParameter': 1, 'ttlMonitorSleepSecs': 1})

    @classmethod
    def tearDownClass(cls):
        for name in cls.db.list_collection_names():
            if name != '__test_guard':
                cls.db.drop_collection(name)
        cls.client.close()

    def setUp(self):
        for name in self.db.list_collection_names():
            if name != '__test_guard':
                self.db.drop_collection(name)
        self.repo = ContractRepository(self.db, clock=lambda: datetime(2026, 12, 1, 12, tzinfo=timezone.utc))
        self.repo.initialize()
        self.migration = SignalMigration(self.db)

    def plan(self):
        now = self.client.admin.command('hello')['localTime'].replace(tzinfo=timezone.utc)
        return self.migration.inspect(now=now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'))

    def apply(self, plan=None, **kwargs):
        return self.migration.apply(plan or self.plan(), max_logical_bytes=10_000_000,
                                    max_immediate_deletions=10, writers_paused=True, **kwargs)

    def test_legacy_flags_and_missing_first_values_are_preserved(self):
        for tp, sl in ((None, None), (False, False), (True, False), (False, True), (True, True), (False, None)):
            self.db.signals.insert_one({'tp_hit': tp, 'sl_hit': sl, 'price': 123})
        before = list(self.db.signals.find())
        self.apply()
        for old in before:
            new = self.db.signals.find_one({'_id': old['_id']})
            self.assertEqual(new, dict(old, recordClass='legacy_unverified', contract=None))
            self.assertNotIn('first_price', new)
            self.assertNotIn('retentionUntilDate', new)
        self.assertEqual(self.db.signal_migration_a05_backups.count_documents({}), 6)
        self.assertEqual(self.apply()['changed'], 0)
        self.assertEqual(self.db.signal_migration_a05_backups.count_documents({}), 12)

    def test_dry_run_does_not_write_and_stale_plan_is_rejected(self):
        self.db.signals.insert_one({'price': 1})
        before = set(self.db.list_collection_names())
        plan = self.plan()
        self.assertEqual(set(self.db.list_collection_names()), before)
        self.assertEqual(plan['legacy'], 1)
        self.db.signals.insert_one({'price': 2})
        with self.assertRaises(ContractError):
            self.apply(plan)
        self.assertNotIn('signal_migration_a05', self.db.list_collection_names())

    def test_completion_timestamp_survives_repeat_and_legacy_missing_date_is_not_invented(self):
        self.apply()
        # Stabilize the no-change plan after initial indexes were installed.
        self.apply()
        audit = self.db.signal_migration_a05.find_one({'_id': self.plan()['fingerprint']})
        self.assertIsNotNone(audit['completedAt'])
        self.apply()
        self.assertEqual(self.db.signal_migration_a05.find_one({'_id': audit['_id']})['completedAt'], audit['completedAt'])
        self.db.signal_migration_a05.update_one({'_id': audit['_id']}, {'$unset': {'completedAt': ''}})
        self.apply()
        self.assertNotIn('completedAt', self.db.signal_migration_a05.find_one({'_id': audit['_id']}))

    def test_capacity_pause_and_bad_contract_block_before_mutation(self):
        self.db.signals.insert_one({'price': 1})
        plan = self.plan()
        with self.assertRaises(ContractError):
            self.migration.apply(plan, max_logical_bytes=0, max_immediate_deletions=0, writers_paused=True)
        with self.assertRaises(ContractError):
            self.migration.apply(plan, max_logical_bytes=10_000, max_immediate_deletions=0)
        self.db.signal_v1.insert_one({'contract': {'status': 'nonsense'}})
        self.assertTrue(self.plan()['blockers'])
        with self.assertRaises(ContractError):
            self.apply()
        self.assertNotIn('recordClass', self.db.signals.find_one())

    def test_old_ttl_indexes_removed_without_modifying_legacy_dates(self):
        future = datetime.now(timezone.utc) + timedelta(days=300)
        self.db.signals.insert_one({'created_at': future, 'expires_at': future})
        self.db.signals.create_index('created_at', expireAfterSeconds=30 * 86400)
        self.db.signals.create_index('expires_at', expireAfterSeconds=0)
        self.apply()
        self.assertFalse(any('expireAfterSeconds' in s for s in self.db.signals.list_indexes()))
        self.assertEqual(self.db.signals.find_one()['expires_at'], future.replace(microsecond=future.microsecond // 1000 * 1000))

    def test_backfill_date_is_bson_and_open_has_no_retention(self):
        c = candidate()
        self.repo.record_observation(c)
        self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        self.db.signal_v1.update_one({'_id': ObjectId(c['signalId'])}, {'$unset': {'retentionUntilDate': ''}})
        new = candidate(1)
        self.repo.record_observation(new)
        self.db.signal_v1.update_one({'_id': ObjectId(new['signalId'])}, {'$set': {'retentionUntilDate': datetime.now(timezone.utc)}})
        self.apply()
        old = self.repo.get_signal(c['signalId'])
        self.assertEqual(old['retentionUntilDate'], utc(old['contract']['retentionUntil']))
        self.assertNotIn('retentionUntilDate', self.repo.get_signal(new['signalId']))

    def test_transaction_failure_preserves_original_and_can_resume(self):
        self.db.signals.insert_one({'price': 123})
        old = self.db.signals.find_one()
        from pymongo.collection import Collection
        original = Collection.replace_one
        def fail(collection, *args, **kwargs):
            if collection.name == 'signals':
                raise RuntimeError('injected')
            return original(collection, *args, **kwargs)
        with patch.object(Collection, 'replace_one', fail):
            with self.assertRaises(RuntimeError):
                self.apply()
        self.assertEqual(self.db.signals.find_one(), old)
        self.assertEqual(self.db.signal_migration_a05_backups.count_documents({}), 0)
        self.assertNotIn(TTL_NAME, self.db.signal_v1.index_information())
        self.apply()
        self.assertEqual(self.db.signals.find_one()['recordClass'], 'legacy_unverified')

    def test_actual_ttl_deletes_terminal_receipts_and_preserves_open_evidence(self):
        c = candidate()
        self.repo.record_observation(c)
        self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        # Shift a self-consistent terminal fixture into the past, including its
        # deterministic observation identity, by using contract timestamps.
        old = self.repo.get_signal(c['signalId'])
        from signal_contract import observation_id
        from test_contract_repository import stamp
        shift = timedelta(days=500)
        contract = old['contract']
        for key in ('publishedAt', 'validUntil', 'endedAt', 'resolvedAt', 'retentionUntil'):
            contract[key] = stamp(utc(contract[key]) - shift)
        contract['entry']['observedAt'] = stamp(utc(contract['entry']['observedAt']) - shift)
        for obs in (contract['entry']['analysis'], contract['latestObservation']):
            for key in ('candleClosedAt', 'analyzedAt'):
                obs[key] = stamp(utc(obs[key]) - shift)
            obs['observationId'] = observation_id(contract, obs)
        for key in ('from', 'checkedThrough'):
            contract['coverage'][key] = stamp(utc(contract['coverage'][key]) - shift)
        contract['outcome']['touchAt'] = contract['endedAt']
        old.pop('retentionUntilDate')
        self.db.signal_v1.replace_one({'_id': old['_id']}, old)
        new = candidate(1)
        self.repo.record_observation(new)
        plan = self.plan()
        self.assertEqual(plan['immediatelyEligible'], 1)
        with self.assertRaises(ContractError):
            self.migration.apply(plan, max_logical_bytes=10_000_000, max_immediate_deletions=0, writers_paused=True)
        self.apply(plan)
        # Even an accidental date on an open document is excluded by the
        # partial TTL filter. Legacy dates no longer drive deletion either.
        past = datetime.now(timezone.utc) - timedelta(days=1)
        self.db.signal_v1.update_one({'_id': ObjectId(new['signalId'])}, {'$set': {'retentionUntilDate': past}})
        self.db.signals.insert_one({'created_at': past, 'expires_at': past})
        deadline = time.monotonic() + 10
        while self.repo.get_signal(c['signalId']) is not None and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertIsNone(self.repo.get_signal(c['signalId']))
        self.assertIsNotNone(self.repo.get_active(new))
        self.assertEqual(self.db.signals.count_documents({}), 1)
        deadline = time.monotonic() + 10
        while self.repo.observations.find_one({'signalId': c['signalId']}) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertIsNone(self.repo.observations.find_one({'signalId': c['signalId']}))
        self.assertIsNotNone(self.repo.observations.find_one({'signalId': new['signalId']}))
        self.assertEqual(self.repo.record_observation(c).action, 'ignored_stale')
        self.assertEqual(self.repo.observations.count_documents({}), 2)
        self.assertEqual(self.db.signal_migration_a05_backups.count_documents({'collection': 'signal_v1'}), 2)

    def test_unexpected_ttl_or_duplicate_active_scope_blocks_activation(self):
        self.repo.observations.create_index('danger', expireAfterSeconds=0)
        with self.assertRaises(ContractError):
            self.apply()
        self.repo.observations.drop_index('danger_1')
        c = candidate()
        self.repo.record_observation(c)
        duplicate = self.repo.get_signal(c['signalId'])
        duplicate['_id'] = ObjectId()
        duplicate['contract']['signalId'] = str(duplicate['_id'])
        self.repo.signals.drop_index('unique_opening_observation')
        self.repo.signals.insert_one(duplicate)
        with self.assertRaises(ContractError):
            self.apply()
        self.assertNotIn(TTL_NAME, self.db.signal_v1.index_information())

    def test_writer_sets_terminal_bson_date_after_ttl_activation(self):
        self.apply()
        c = candidate()
        self.repo.record_observation(c)
        self.assertNotIn('retentionUntilDate', self.repo.get_signal(c['signalId']))
        self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        stored = self.repo.get_signal(c['signalId'])
        self.assertEqual(stored['retentionUntilDate'], utc(stored['contract']['retentionUntil']))

    def test_receipt_backfill_requires_boundary_and_preserves_open_receipts(self):
        from signal_migration import RECEIPT_TTL_NAME
        c = candidate()
        self.repo.record_observation(c)
        self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        self.repo.observations.update_many({}, {'$unset': {'expireAt': '', 'timeframe': ''}})
        scope = self.repo.scopes.find_one()
        self.repo.scopes.update_one({'_id': scope['_id']}, {'$unset': {'lastCandleClosedAt': ''}})
        with self.assertRaises(ContractError): self.apply()
        self.assertNotIn(RECEIPT_TTL_NAME, self.repo.observations.index_information())
        self.repo.scopes.replace_one({'_id': scope['_id']}, scope)
        new = candidate(1)
        self.repo.record_observation(new)
        self.apply()
        self.assertEqual(self.repo.observations.find_one({'signalId': c['signalId']})['expireAt'],
                         utc(self.repo.get_signal(c['signalId'])['contract']['retentionUntil']))
        self.assertNotIn('expireAt', self.repo.observations.find_one({'signalId': new['signalId']}))
        self.assertIn(RECEIPT_TTL_NAME, self.repo.observations.index_information())
