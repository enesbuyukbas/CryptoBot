from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from test_bist_equity_repository import BistEquityRepositoryTests, report
from bist_equity_repository import TODAY_COLLECTION, ISTANBUL
from bist_observation import identifier


class BistTodayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        from mongo_test_support import connect_test_database
        cls.client, cls.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))

    @classmethod
    def tearDownClass(cls): cls.client.close()

    def setUp(self):
        BistEquityRepositoryTests.setUp(self)
        self.db.drop_collection(TODAY_COLLECTION)
        self.now = datetime.now(timezone.utc)
        self.repo.clock = lambda:self.now

    def tearDown(self):
        self.db.drop_collection(TODAY_COLLECTION)
        BistEquityRepositoryTests.tearDown(self)

    def scan(self, direction='BUY', signal=True):
        source = report()
        source['as_of'] = self.now.isoformat()
        observation = source['results'][-1]['observation']
        if not signal:
            observation['decision']='no_signal'; observation['candidate']=None
            source['results'][-1]['status']='no_signal'
        elif direction=='SELL':
            observation['candidate']['direction']='SELL'
            observation['candidate']['scenario']='downward_scenario'
            observation['candidate']['levels']['stopLoss']=105.
            observation['candidate']['levels']['targetPrice']=90.
        observation['observationId']=identifier(observation)
        return source

    def test_daily_dedup_first_values_status_and_reverse_direction(self):
        self.repo.save_scan(self.scan())
        day = self.now.astimezone(ISTANBUL).date().isoformat()
        first = self.repo.today.find_one({'_id':day})['payload']['rows'][0]
        self.now += timedelta(minutes=1)
        self.repo.save_scan(self.scan())
        rows = self.repo.today.find_one({'_id':day})['payload']['rows']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['firstSeenAt'],first['firstSeenAt'])
        self.assertEqual(rows[0]['referencePrice'],first['referencePrice'])
        self.now += timedelta(minutes=1)
        self.repo.save_scan(self.scan(signal=False))
        self.assertEqual(self.repo.today.find_one({'_id':day})['payload']['rows'][0]['latestStatus'],'not_present')
        self.now += timedelta(minutes=1)
        self.repo.save_scan(self.scan(direction='SELL'))
        rows=self.repo.today.find_one({'_id':day})['payload']['rows']
        self.assertEqual({r['todayKey'] for r in rows},{'THYAO:BUY','THYAO:SELL'})

    def test_concurrent_scan_replay_creates_one_daily_entry(self):
        from concurrent.futures import ThreadPoolExecutor
        source=self.scan()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:self.repo.save_scan(deepcopy(source)),range(8)))
        self.assertEqual(results.count('created'),1)
        self.assertEqual(results.count('duplicate'),7)
        stored=self.repo.today.find_one({'_id':self.now.astimezone(ISTANBUL).date().isoformat()})
        self.assertEqual(len(stored['payload']['rows']),1)

    def test_unavailable_then_returning_signal_retains_first_observation(self):
        self.repo.save_scan(self.scan())
        day=self.now.astimezone(ISTANBUL).date().isoformat()
        first=self.repo.today.find_one({'_id':day})['payload']['rows'][0]
        self.now+=timedelta(minutes=1)
        source=self.scan();source['results'][-1]=dict(status='blocked',venue='bist',market='equity',symbol='THYAO',timeframe='1h',reason='source_unavailable')
        self.repo.save_scan(source)
        self.assertEqual(self.repo.today.find_one({'_id':day})['payload']['rows'][0]['latestStatus'],'unavailable')
        self.now+=timedelta(minutes=1)
        self.repo.save_scan(self.scan())
        rows=self.repo.today.find_one({'_id':day})['payload']['rows']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['firstSeenAt'],first['firstSeenAt'])
        self.assertEqual(rows[0]['latestStatus'],'continuing')

    def test_next_istanbul_day_has_new_key_and_midnight_ttl(self):
        self.repo.save_scan(self.scan())
        day=self.now.astimezone(ISTANBUL).date()
        stored=self.repo.today.find_one({'_id':day.isoformat()})
        expiry=datetime.combine(day+timedelta(days=1),datetime.min.time(),ISTANBUL)
        self.assertEqual(stored['expiresAt'],expiry)
        self.assertEqual(self.repo.today.index_information()['bist_today_expiry']['expireAfterSeconds'],0)
        self.now=expiry+timedelta(hours=12)
        self.repo.save_scan(self.scan())
        self.assertEqual(len(self.repo.today.find_one({'_id':self.now.astimezone(ISTANBUL).date().isoformat()})['payload']['rows']),1)

    def test_daily_failure_rolls_back_current_snapshot(self):
        self.repo.save_scan(self.scan()); before=self.repo.get_snapshot()
        self.now+=timedelta(minutes=1)
        with patch.object(self.repo.today,'replace_one',side_effect=RuntimeError('test failure')):
            with self.assertRaises(RuntimeError):self.repo.save_scan(self.scan(signal=False))
        self.assertEqual(self.repo.get_snapshot(),before)

    def test_ttl_removes_expired_daily_document_without_deleting_snapshot(self):
        import time
        self.repo.save_scan(self.scan())
        self.client.admin.command({'setParameter':1,'ttlMonitorSleepSecs':1})
        self.repo.today.insert_one({'_id':'expired-test','expiresAt':self.now-timedelta(days=1)})
        deadline=time.monotonic()+15
        while self.repo.today.find_one({'_id':'expired-test'}) and time.monotonic()<deadline:
            time.sleep(.2)
        self.assertIsNone(self.repo.today.find_one({'_id':'expired-test'}))
        self.assertIsNotNone(self.repo.get_snapshot())
        self.assertIsNotNone(self.repo.today.find_one({'_id':self.now.astimezone(ISTANBUL).date().isoformat()}))
