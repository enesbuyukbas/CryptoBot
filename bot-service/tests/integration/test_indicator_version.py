import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'bot-service'))
sys.path.insert(0, str(ROOT / 'bot-service/tests'))
with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a06_no_database'}):
    import repository
    from signals import generate_signal
from indicator_policy import INDICATOR_CALCULATION_VERSION
from mongo_test_support import connect_test_database
import test_signal_levels


class IndicatorVersionPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client, cls.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))

    @classmethod
    def tearDownClass(cls):
        cls.db.drop_collection('signals')
        cls.db.drop_collection('legacy_scan_receipts')
        cls.db.drop_collection('legacy_scan_scopes')
        cls.client.close()

    def setUp(self):
        # This fixture represents a pre-v1 database, isolated from preceding tests.
        for name in self.db.list_collection_names():
            if name != '__test_guard': self.db.drop_collection(name)
        self.guard = patch.object(repository, 'get_db', return_value=self.db)
        self.guard.start()
        self.addCleanup(self.guard.stop)

    def signal(self, version):
        df = test_signal_levels.SignalGenerationTests.frame('BUY')
        if version:
            df.attrs['indicator_calculation_version'] = version
        return generate_signal(df, 'TESTUSDT', '1h')

    def test_version_reaches_storage_and_refresh_does_not_relabel_initial_calculation(self):
        old = self.signal(None)
        self.assertTrue(repository.save_signal_if_new(old))
        new = self.signal(INDICATOR_CALCULATION_VERSION)
        self.assertEqual(new['indicator_calculation_version'], INDICATOR_CALCULATION_VERSION)
        self.assertTrue(repository.save_signal_if_new(new))
        stored = self.db.signals.find_one()
        self.assertIsNone(stored['indicator_calculation_version'])
        self.assertEqual(stored['latest_indicator_calculation_version'], INDICATOR_CALCULATION_VERSION)
        self.assertEqual(self.db.signals.count_documents({}), 1)

    def test_new_record_keeps_initial_and_latest_version(self):
        self.assertTrue(repository.save_signal_if_new(self.signal(INDICATOR_CALCULATION_VERSION)))
        stored = self.db.signals.find_one()
        self.assertEqual(stored['indicator_calculation_version'], INDICATOR_CALCULATION_VERSION)
        self.assertEqual(stored['latest_indicator_calculation_version'], INDICATOR_CALCULATION_VERSION)
