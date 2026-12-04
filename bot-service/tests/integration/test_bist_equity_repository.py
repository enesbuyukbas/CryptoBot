from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import os
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'bot-service'))
sys.path.insert(0,str(ROOT/'bot-service/tests'))
from mongo_test_support import connect_test_database
from bist_equity_repository import BistEquityRepository, COLLECTION, LOCK_KEY, SCAN_LEASE_SECONDS
from bist_tracking_fixtures import local
from test_bist_equity_analysis import hourly
from test_bist_analysis import UNIVERSE
from bist_observation import identifier


def report():
    results=[dict(status='blocked',venue='bist',market='equity',symbol=s,timeframe='1h',
                  reason='source_unavailable') for s in UNIVERSE['symbols'] if s!='THYAO']
    results.append(dict(status='signal',observation=hourly()))
    return dict(complete=True,stopReason=None,universe=deepcopy(UNIVERSE),
                as_of=local().isoformat(),results=results)


class BistEquityRepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client,cls.db=connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))

    @classmethod
    def tearDownClass(cls):cls.client.close()

    def setUp(self):
        self.db.drop_collection(COLLECTION)
        self.repo=BistEquityRepository(self.db,clock=lambda:local()+timedelta(days=2))

    def tearDown(self):self.db.drop_collection(COLLECTION)

    def test_only_one_concurrent_scan_acquires_lease(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            owners=list(pool.map(lambda _:self.repo.acquire_scan(),range(16)))
        winners=[owner for owner in owners if owner is not None]
        self.assertEqual(len(winners),1)
        self.assertEqual(self.db[COLLECTION].count_documents({}),1)
        self.assertIsNone(self.repo.get_snapshot())
        self.repo.release_scan(winners[0])
        self.assertIsNotNone(self.repo.acquire_scan())

    def test_killed_worker_lease_expires_and_old_owner_cannot_release_new_one(self):
        current=local()+timedelta(days=2)
        self.repo.clock=lambda:current
        old=self.repo.acquire_scan()
        current+=timedelta(seconds=SCAN_LEASE_SECONDS-1)
        self.assertIsNone(self.repo.acquire_scan())
        current+=timedelta(seconds=1)
        new=self.repo.acquire_scan()
        self.assertIsNotNone(new)
        self.repo.release_scan(old)
        self.assertIsNone(self.repo.acquire_scan())
        self.repo.release_scan(new)
        self.assertIsNotNone(self.repo.acquire_scan())

    def test_lock_is_reused_and_never_replaces_snapshot(self):
        self.repo.save_scan(report())
        before=self.repo.get_snapshot()
        for _ in range(10):
            owner=self.repo.acquire_scan()
            self.assertIsNotNone(owner)
            self.repo.release_scan(owner)
        self.assertEqual(before,self.repo.get_snapshot())
        self.assertEqual(self.repo.last_scan_at(),local())
        self.assertEqual(self.db[COLLECTION].count_documents({}),2)
        self.assertNotIn('owner',self.db[COLLECTION].find_one({'_id':LOCK_KEY}))

    def test_atomic_complete_list_and_crypto_isolation(self):
        names=('signal_v1','signal_observations_v1','signal_scopes_v1','signal_strategies_v1')
        before={name:list(self.db[name].find()) for name in names}
        self.assertEqual(self.repo.save_scan(report()),'created')
        self.assertEqual(self.repo.last_scan_at(),local())
        snapshot=self.repo.get_snapshot()
        self.assertEqual(snapshot['summary'],dict(attempted=100,signal=1,no_signal=0,unavailable=99))
        self.assertFalse(snapshot['live'])
        self.assertEqual(self.db[COLLECTION].count_documents({}),1)
        self.assertEqual(before,{name:list(self.db[name].find()) for name in names})

    def test_concurrent_replay_is_one_document(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:self.repo.save_scan(report()),range(8)))
        self.assertEqual(results.count('created'),1)
        self.assertEqual(results.count('duplicate'),7)
        self.assertEqual(self.db[COLLECTION].count_documents({}),1)

    def test_older_scan_cannot_replace_newer_and_later_scan_replaces_entire_list(self):
        old=report(); newer=deepcopy(old)
        newer['as_of']=(local()+timedelta(hours=1)).isoformat()
        self.repo.save_scan(old)
        self.assertEqual(self.repo.save_scan(newer),'updated')
        saved=self.repo.get_snapshot()
        self.assertEqual(self.repo.save_scan(old),'stale')
        self.assertEqual(saved,self.repo.get_snapshot())
        self.assertEqual(self.db[COLLECTION].count_documents({}),1)

    def test_conflicting_same_clock_rejected_without_mutation(self):
        source=report(); self.repo.save_scan(source)
        before=self.repo.get_snapshot()
        source['results'][0]['reason']='different_failure'
        with self.assertRaises(ValueError):self.repo.save_scan(source)
        self.assertEqual(before,self.repo.get_snapshot())

    def test_incomplete_missing_foreign_and_future_reports_rejected(self):
        self.repo.save_scan(report()); before=self.repo.get_snapshot()
        for mode in ('incomplete','missing','foreign','future','clock'):
            source=report()
            if mode=='incomplete':source['complete']=False
            elif mode=='missing':source['results'].pop()
            elif mode=='foreign':source['results'][0]['venue']='binance'
            elif mode=='future':source['as_of']=(local()+timedelta(days=3)).isoformat()
            else:source['as_of']=(local()-timedelta(minutes=1)).isoformat()
            with self.assertRaises(ValueError):self.repo.save_scan(source)
            self.assertEqual(before,self.repo.get_snapshot())

    def test_newer_scan_with_rewound_source_is_rejected(self):
        self.repo.save_scan(report()); before=self.repo.get_snapshot()
        source=report(); source['as_of']=(local()+timedelta(hours=1)).isoformat()
        obs=source['results'][-1]['observation']
        from datetime import datetime
        obs['candleClosedAt']=(datetime.fromisoformat(obs['candleClosedAt'])-timedelta(hours=1)).isoformat()
        obs['observationId']=identifier(obs)
        with self.assertRaises(ValueError):self.repo.save_scan(source)
        self.assertEqual(before,self.repo.get_snapshot())
