from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import timedelta
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'bot-service'))
sys.path.insert(0, str(ROOT/'bot-service/tests'))
from mongo_test_support import connect_test_database
from bist_tracking_fixtures import local, observation, evidence, PriceRange
from bist_research_repository import BistResearchRepository, StaleResearchRevision, COLLECTION


class BistResearchRepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client, cls.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def setUp(self):
        self.db.drop_collection(COLLECTION)
        self.repo = BistResearchRepository(self.db,clock=local)
        self.repo.initialize()

    def tearDown(self):
        # Other suites assert their exact collection inventory in the same
        # disposable database. Remove only this suite's isolated collection.
        self.db.drop_collection(COLLECTION)

    def test_concurrent_replay_creates_one_record(self):
        obs = observation()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.repo.record(obs), range(8)))
        self.assertEqual(results.count('created'),1)
        self.assertEqual(results.count('duplicate'),7)
        self.assertEqual(self.db[COLLECTION].count_documents({}),1)
        retry = copy.deepcopy(obs); retry['analyzedAt'] = (local()+timedelta(minutes=1)).isoformat()
        self.assertEqual(self.repo.record(retry),'duplicate')
        self.assertEqual(self.repo.get(obs['observationId'])['observation'],obs)

    def test_evaluation_preserves_observation_and_other_collections(self):
        names = ('signal_v1','signal_observations_v1','signal_scopes_v1','signal_strategies_v1')
        before = {name:list(self.db[name].find()) for name in names}
        obs = observation(); self.repo.record(obs)
        result = self.repo.evaluate(obs['observationId'],0,evidence(PriceRange(local(),local(minute=15),99,111)),
            through=local(minute=15),evaluated_at=local(minute=15))
        stored = self.repo.get(obs['observationId'])
        self.assertEqual(stored['observation'],obs)
        self.assertEqual(stored['revision'],1)
        self.assertEqual(result['phase'],'target_range_touch')
        self.assertEqual(before,{name:list(self.db[name].find()) for name in names})

    def test_concurrent_evaluation_rejects_stale_revision(self):
        obs = observation(); self.repo.record(obs)
        def update(_):
            try:
                self.repo.evaluate(obs['observationId'],0,evidence(PriceRange(local(),local(minute=15),99,101)),
                    through=local(minute=15),evaluated_at=local(minute=15))
                return 'updated'
            except StaleResearchRevision:
                return 'stale'
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(update,range(2)))
        self.assertEqual(sorted(results),['stale','updated'])

    def test_ambiguous_touch_can_refine_but_cannot_disappear(self):
        obs=observation(); key=obs['observationId']; self.repo.record(obs)
        self.repo.evaluate(key,0,evidence(PriceRange(local(),local(minute=15),94,111)),
            through=local(minute=15),evaluated_at=local(minute=15))
        result=self.repo.evaluate(key,1,evidence(PriceRange(local(),local(minute=5),99,111),
            PriceRange(local(minute=5),local(minute=15),94,101)),
            through=local(minute=15),evaluated_at=local(minute=15))
        self.assertEqual(result['phase'],'target_range_touch')
        with self.assertRaises(ValueError):
            self.repo.evaluate(key,2,evidence(PriceRange(local(),local(minute=15),99,101)),
                through=local(minute=15),evaluated_at=local(minute=15))
        self.assertEqual(self.repo.get(key)['revision'],2)

    def test_initialize_required_and_unsupported_payload_rejected(self):
        repo=BistResearchRepository(self.db)
        with self.assertRaises(RuntimeError):repo.record(observation())
        obs=observation();obs['market']='spot'
        with self.assertRaises(ValueError):self.repo.record(obs)
        self.assertEqual(self.db[COLLECTION].count_documents({}),0)

    def test_checkpoint_cannot_rewind(self):
        obs=observation();key=obs['observationId'];self.repo.record(obs)
        self.repo.evaluate(key,0,evidence(PriceRange(local(),local(minute=15),99,101)),
            through=local(minute=15),evaluated_at=local(minute=15))
        with self.assertRaises(ValueError):
            self.repo.evaluate(key,1,evidence(),through=local(minute=15),evaluated_at=local(minute=15))
