from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'bot-service'))
sys.path.insert(0, str(ROOT / 'bot-service/tests'))
from contract_repository import ContractRepository, StaleRevision
from mongo_test_support import connect_test_database
from outcome_evaluator import EVALUATION_VERSION, History, Interval, Trade, evaluate_and_commit
from test_contract_repository import candidate


class OutcomePersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client, cls.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def setUp(self):
        for name in ('signal_v1', 'signal_observations_v1', 'signal_scopes_v1', 'signal_strategies_v1'):
            self.db.drop_collection(name)
        self.now = '2026-12-01T12:00:00.000Z'
        self.repo = ContractRepository(self.db, clock=lambda: datetime(2026, 12, 1, 12, tzinfo=timezone.utc))
        self.repo.initialize()
        self.c = candidate()
        self.c['evaluationVersion'] = EVALUATION_VERSION
        self.repo.record_observation(self.c)
        self.start = self.c['entry']['observedAt']
        self.mid = '2026-12-01T00:30:00.000Z'
        self.end = '2026-12-01T01:00:00.000Z'

    def commit(self, *items, replacement=None):
        return evaluate_and_commit(self.repo, self.c['signalId'],
            History('binance', 'spot', self.c['symbol'], tuple(items)),
            through=replacement['entry']['observedAt'] if replacement else self.end,
            evaluated_at=self.now, replacement=replacement)

    def test_checkpoint_resume_and_terminal_replay_are_persisted(self):
        self.commit(Interval(self.start, self.mid, ()))
        pending = self.repo.get_signal(self.c['signalId'])
        self.assertEqual(pending['contract']['coverage']['checkedThrough'], self.mid)
        self.commit(Interval(self.mid, self.end, (Trade(self.mid, 95),)))
        closed = self.repo.get_signal(self.c['signalId'])
        self.assertEqual(closed['contract']['status'], 'sl_hit')
        self.assertEqual(closed['contract']['outcome']['touchAt'], self.mid)
        self.assertIsNone(self.repo.get_active(self.c))
        self.assertEqual(self.commit().action, 'duplicate')
        self.assertEqual(self.repo.get_signal(self.c['signalId']), closed)

    def test_gap_blocks_replacement_until_history_is_resolved(self):
        new = candidate(1, 'SELL')
        new['evaluationVersion'] = EVALUATION_VERSION
        self.commit(replacement=new)
        self.assertEqual(self.repo.signals.count_documents({}), 1)
        self.assertEqual(self.repo.get_active(self.c)['contract']['status'], 'open')
        self.commit(Interval(self.start, new['entry']['observedAt'], ()), replacement=new)
        old = self.repo.get_signal(self.c['signalId'])['contract']
        self.assertEqual(old['status'], 'superseded')
        self.assertEqual(old['outcome']['supersededBySignalId'], new['signalId'])
        self.assertEqual(self.repo.get_active(new)['contract'], new)
        self.assertEqual(self.commit(replacement=new).action, 'duplicate')

    def test_earlier_stop_has_priority_over_direction_change(self):
        new = candidate(1, 'SELL')
        new['evaluationVersion'] = EVALUATION_VERSION
        self.commit(Interval(self.start, new['entry']['observedAt'], (Trade(self.mid, 95),)), replacement=new)
        old = self.repo.get_signal(self.c['signalId'])['contract']
        self.assertEqual(old['status'], 'sl_hit')
        self.assertIsNone(old['outcome']['supersededBySignalId'])
        self.assertEqual(self.repo.get_active(new)['contract'], new)

    def test_concurrent_refresh_makes_evaluation_snapshot_stale(self):
        original = self.repo.commit_evaluation
        def refresh_before_commit(*args):
            fresh = candidate(1)
            fresh['evaluationVersion'] = EVALUATION_VERSION
            self.repo.record_observation(fresh)
            return original(*args)
        with patch.object(self.repo, 'commit_evaluation', side_effect=refresh_before_commit):
            with self.assertRaises(StaleRevision):
                self.commit(Interval(self.start, self.end, (Trade(self.mid, 110),)))
        self.assertEqual(self.repo.get_active(self.c)['contract']['status'], 'open')
        self.assertEqual(self.repo.get_active(self.c)['revision'], 2)

    def test_failure_after_outcome_write_rolls_back_real_evaluation(self):
        before = deepcopy(self.repo.get_active(self.c))
        with patch.object(self.repo.scopes, 'update_one', side_effect=RuntimeError('injected')):
            with self.assertRaises(RuntimeError):
                self.commit(Interval(self.start, self.end, (Trade(self.mid, 110),)))
        self.assertEqual(self.repo.get_active(self.c), before)

    def test_ambiguous_result_persists_without_fake_touch(self):
        self.commit(Interval(self.start, self.end, low=90, high=110))
        stored = self.repo.get_signal(self.c['signalId'])['contract']
        self.assertEqual(stored['status'], 'ambiguous')
        self.assertIsNone(stored['outcome']['touchAt'])
        self.assertIsNone(self.repo.get_active(self.c))
