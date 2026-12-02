import os
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[1])]
from mongo_test_support import connect_test_database
from legacy_cleanup import inspect_legacy_cleanup, delete_legacy_data
from signal_contract import ContractError


class LegacyCleanupTests(unittest.TestCase):
    def setUp(self):
        self.client, self.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        for name in self.db.list_collection_names():
            if name != '__test_guard': self.db.drop_collection(name)
        self.db.signal_migration_a05.insert_one({'_id': 'migration', 'state': 'completed'})
        self.db.signals.insert_one({'_id': 'old', 'recordClass': 'legacy_unverified', 'contract': None})
        self.db.signals.create_index('expires_at')
        self.db.signal_migration_a05_backups.insert_many([
            {'_id': 'old', 'collection': 'signals', 'before': {'price': 1}},
            {'_id': 'new', 'collection': 'signal_v1', 'before': {'contract': {'signalId': 'keep'}}}])
        for name in ('signal_v1', 'signal_observations_v1', 'signal_scopes_v1', 'signal_strategies_v1'):
            self.db[name].insert_one({'_id': 'keep', 'value': name})

    def tearDown(self):
        self.client.close()

    def test_deletes_only_legacy_preserves_new_backups_indexes_and_audit(self):
        names = ('signal_v1', 'signal_observations_v1', 'signal_scopes_v1', 'signal_strategies_v1', 'signal_migration_a05')
        before = {n: list(self.db[n].find()) for n in names}
        indexes = self.db.signals.index_information()
        result = delete_legacy_data(self.db, inspect_legacy_cleanup(self.db), legacy_writer_disabled=True)
        self.assertEqual(result, {'deletedSignals': 1, 'deletedBackups': 1})
        self.assertEqual(self.db.signals.count_documents({}), 0)
        self.assertEqual(self.db.signals.index_information(), indexes)
        self.assertEqual({n: list(self.db[n].find()) for n in names}, before)
        self.assertEqual(self.db.signal_migration_a05_backups.find_one()['_id'], 'new')
        self.assertEqual(delete_legacy_data(self.db, inspect_legacy_cleanup(self.db), legacy_writer_disabled=True),
                         {'deletedSignals': 0, 'deletedBackups': 0})

    def test_changed_plan_and_enabled_writer_block_before_deletion(self):
        plan = inspect_legacy_cleanup(self.db)
        with self.assertRaises(ContractError): delete_legacy_data(self.db, plan)
        self.db.signals.update_one({'_id': 'old'}, {'$set': {'price': 2}})
        with self.assertRaises(ContractError): delete_legacy_data(self.db, plan, legacy_writer_disabled=True)
        self.assertEqual(self.db.signals.count_documents({}), 1)

    def test_nonlegacy_record_blocks_cleanup(self):
        self.db.signals.insert_one({'_id': 'unexpected', 'contract': {'signalId': 'keep'}})
        with self.assertRaises(ContractError): inspect_legacy_cleanup(self.db)
