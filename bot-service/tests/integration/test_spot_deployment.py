"""Exercise the exact compatibility module shipped to the existing Spot image."""
import importlib.util
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import unittest

import test_v1_pipeline as shared
from signal_contract import ContractError

spec = importlib.util.spec_from_file_location('spot_deployment_pipeline',
    Path(__file__).resolve().parents[2] / 'deployment/spot/v1_pipeline.py')
compat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compat)


class SpotDeploymentTests(unittest.TestCase):
    def setUp(self):
        shared.V1PipelineTests.setUp(self)
        self.pipeline = compat.V1Pipeline(self.db, self.market.get, 'a' * 40,
                                         clock=lambda: self.now)
        self.pipeline.initialize()

    def tearDown(self):
        self.client.close()

    test_futures_excluded_from_queue_and_delayed_counter = (
        shared.V1PipelineTests.test_spot_outcome_queue_and_delayed_counter_exclude_futures)
    test_spot_coverage_updates_without_false_pending = (
        shared.V1PipelineTests.test_submillisecond_clock_does_not_report_complete_coverage_as_pending)
    test_spot_revision_guard_preserved = (
        shared.V1PipelineTests.test_concurrent_checkpoint_keeps_revision_guard)

    def test_foreign_replacement_rejected_before_history_request(self):
        self.pipeline.save_analysis(self.analysis, self.calculated)
        spot = self.db.signal_v1.find_one()
        replacement = deepcopy(spot['contract'])
        replacement['market'] = 'usdt_perpetual'
        with patch.object(self.pipeline.history, 'load') as load:
            with self.assertRaisesRegex(ContractError, 'Spot replacement'):
                self.pipeline.resolve(spot, replacement=replacement)
            load.assert_not_called()
        self.assertEqual(self.db.signal_v1.find_one(), spot)

    def test_foreign_venue_excluded_even_with_spot_market(self):
        self.pipeline.save_analysis(self.analysis, self.calculated)
        self.db.signal_v1.update_one({}, {'$set': {'contract.venue': 'bist'}})
        before = self.db.signal_v1.find_one()
        with patch.object(self.pipeline.history, 'load') as load:
            self.assertEqual(self.pipeline.check_outcomes()['checked'], 0)
            with self.assertRaisesRegex(ContractError, 'Spot pipeline'):
                self.pipeline.resolve(before)
            load.assert_not_called()
        self.assertEqual(self.db.signal_v1.find_one(), before)
