"""Called only by the owned local replica-set runner (--a14). No production fallback."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'bot-service'), str(ROOT/'bot-service/tests')]
from mongo_test_support import connect_test_database
from a14_support import raw_history, FixtureMarket
from contract_repository import ContractRepository
from signal_migration import SignalMigration
from signal_snapshot import capture, restore_test
from outcome_evaluator import History, Interval, Trade, evaluate, stamp
from signal_contract import utc
from history_provider import millis
from bson import ObjectId


def run():
    uri = os.environ.get('CRYPTOBOT_TEST_MONGODB_URI')
    client, db = connect_test_database(uri)
    host = None
    try:
        os.environ['MONGODB_URI'] = uri
        from v1_pipeline import V1Pipeline
        from runner import execute_run
        for name in db.list_collection_names():
            if name != '__test_guard': db.drop_collection(name)
        now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=3)
        clock = [now]
        frame = raw_history(now)
        market = FixtureMarket(float(frame.iloc[-1]['close']) * 1.01)
        pipeline = V1Pipeline(db, market.get, 'a'*40, clock=lambda:clock[0])
        pipeline.repo.initialize()
        db.signals.insert_one(dict(symbol='LEGACYUSDT', timeframe='15m', direction='BUY', strength=80,
            reason=['LEGACY'], price=100., stop_loss=90., target_price=110., risk_reward=1., risk_amount=10.,
            reward_amount=10., atr=1., opened_at=now, created_at=now, updated_at=now, tp_hit=None, sl_hit=None))
        migration = SignalMigration(db)
        migration.apply(migration.inspect(now=stamp(datetime.now(timezone.utc))), max_logical_bytes=10000000,
                        max_immediate_deletions=0, writers_paused=True)
        with patch('jobs.fetch_klines',return_value=frame), patch('jobs.get_spot_symbols',return_value=['TESTUSDT']), patch('runner.get_db',return_value=db):
            result = execute_run('15m',mode='v1',pipeline=pipeline)
            assert result['status']=='ok',result
            result = execute_run('15m',mode='v1',pipeline=pipeline)
            assert result['status']=='ok',result
        assert db.signal_v1.count_documents({})==1
        original = db.signal_v1.find_one()['contract']
        market.entry_ms = millis(original['entry']['observedAt']); market.levels = original['entry']['levels']
        market.mode='sl_then_tp';clock[0] += timedelta(minutes=2)
        pipeline.check_outcomes()
        assert db.signal_v1.find_one()['contract']['status']=='sl_hit'

        # Additional renderer fixtures use the real validator/writer/evaluator. They
        # are separate symbols, never synthetic terminal flags written into Mongo.
        repo = ContractRepository(db, clock=lambda:datetime.now(timezone.utc));repo.initialize()
        for status, symbol in [('tp_hit','TPUSDT'),('expired','EXPIREDUSDT'),('ambiguous','AMBIGUSDT'),('superseded','REPLACEDUSDT')]:
            c=deepcopy(original);c['signalId']=str(ObjectId());c['symbol']=symbol
            c['coverage']=dict(status='pending', **{'from':c['entry']['observedAt']}, checkedThrough=None, gaps=[])
            from signal_contract import observation_id
            c['entry']['analysis']['observationId']=observation_id(c,c['entry']['analysis'])
            c['latestObservation']=deepcopy(c['entry']['analysis'])
            if status=='expired':
                # Shift every contract timestamp consistently; latest observation
                # remains old while closure is recent (history must use endedAt).
                delta=timedelta(days=2)
                for key in ['publishedAt','validUntil']:c[key]=stamp(utc(c[key])-delta)
                c['entry']['observedAt']=stamp(utc(c['entry']['observedAt'])-delta)
                for obs in [c['entry']['analysis'],c['latestObservation']]:
                    for key in ['candleClosedAt','analyzedAt']:obs[key]=stamp(utc(obs[key])-delta)
                    obs['observationId']=observation_id(c,obs)
                c['coverage']['from']=c['entry']['observedAt']
            insert_repo=ContractRepository(db,clock=lambda:utc(c['publishedAt']));insert_repo.initialize()
            insert_repo.record_observation(c)
            start=c['entry']['observedAt'];end=c['validUntil'] if status=='expired' else stamp(utc(start)+timedelta(seconds=10))
            low=c['entry']['price']-.01;high=c['entry']['price']+.01
            replacement=None
            if status=='ambiguous':
                low=c['entry']['levels']['stopLoss'];high=c['entry']['levels']['targetPrice']
            if status=='superseded':
                replacement=deepcopy(c);replacement['signalId']=str(ObjectId())
                replacement['strategy']['version']='a14-replacement-fixture'
                replacement['entry']['observedAt']=end;replacement['publishedAt']=end
                replacement['validUntil']=stamp(utc(end)+timedelta(hours=4));replacement['coverage']['from']=end
                for obs in [replacement['entry']['analysis'],replacement['latestObservation']]:
                    obs['analyzedAt']=end;obs['observationId']=observation_id(replacement,obs)
            interval = Interval(start,end,trades=(Trade(start,c['entry']['levels']['targetPrice'],1),)) if status=='tp_hit' else Interval(start,end,low=low,high=high)
            resolution=evaluate(c,History('binance','spot',symbol,(interval,)),
                through=end,evaluated_at=stamp(datetime.now(timezone.utc)),replacement=replacement)
            assert resolution['status']==status,resolution
            if replacement:repo.record_observation(replacement,resolved_active=resolution,expected_active_revision=1)
            else:repo.commit_evaluation(c['signalId'],1,resolution)

        # Expired validity with missing history must not block a fresh lifecycle.
        pending=deepcopy(original);pending['signalId']=str(ObjectId());pending['symbol']='WAITUSDT'
        delta=timedelta(hours=6)
        for key in ['publishedAt','validUntil']:pending[key]=stamp(utc(pending[key])-delta)
        pending['entry']['observedAt']=stamp(utc(pending['entry']['observedAt'])-delta)
        for obs in [pending['entry']['analysis'],pending['latestObservation']]:
            for key in ['candleClosedAt','analyzedAt']:obs[key]=stamp(utc(obs[key])-delta)
            obs['observationId']=observation_id(pending,obs)
        pending['coverage']=dict(status='pending', **{'from':pending['entry']['observedAt']}, checkedThrough=None, gaps=[])
        old_repo=ContractRepository(db,clock=lambda:utc(pending['publishedAt']));old_repo.initialize()
        old_repo.record_observation(pending)
        fresh=deepcopy(original);fresh['signalId']=str(ObjectId());fresh['symbol']='WAITUSDT'
        for obs in [fresh['entry']['analysis'],fresh['latestObservation']]:obs['observationId']=observation_id(fresh,obs)
        fresh['coverage']=dict(status='pending', **{'from':fresh['entry']['observedAt']}, checkedThrough=None, gaps=[])
        gap=evaluate(pending,History('binance','spot','WAITUSDT',()),through=pending['validUntil'],evaluated_at=stamp(datetime.now(timezone.utc)))
        repo.record_observation(fresh,resolved_active=gap,expected_active_revision=1,defer_expired=True)

        # Full dataset restore rehearsal includes contract documents, replay receipts,
        # reservations, strategy definitions, telemetry and migration metadata.
        snapshot=capture(db,writers_paused=True)
        restore_db=client['cryptobot_restore_test_'+db.name.rsplit('_',1)[1]]
        try:
            restore_db['__test_guard'].insert_one({'_id':'a14-restore','runId':db.name.rsplit('_',1)[1]})
            restored=restore_test(restore_db,snapshot,max_logical_bytes=10000000)
            assert restored['restoredCollections']>=7
            assert restore_db.signal_v1.count_documents({})==db.signal_v1.count_documents({})
        finally:client.drop_database(restore_db.name)

        lines=queue.Queue()
        host=subprocess.Popen(['dotnet','backend-service/EndToEndHost/bin/Debug/net10.0/EndToEndHost.dll',
            uri,db.name.rsplit('_',1)[1],str(ROOT/'frontend-service/frontend/dist/frontend/browser')],
            cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        threading.Thread(target=lambda:[lines.put(line) for line in host.stdout],daemon=True).start()
        address=None
        for _ in range(30):
            line=lines.get(timeout=20)
            print('Test host: '+line.strip(),flush=True)
            if line.startswith('A14_URL='):address=line.strip().split('=',1)[1];break
        assert address,'Test API did not start'
        subprocess.run(['node','tests/e2e/browser.cjs',address,str(ROOT/'docs/agent/a14-e2e')],cwd=ROOT,check=True,timeout=120)
        print('A14 PASS: real calculation -> quote -> replay-safe Mongo -> chronological SL -> HTTP API -> desktop/mobile browser; restore verified',flush=True)
    finally:
        if host:
            host.terminate()
            try:host.wait(timeout=10)
            except subprocess.TimeoutExpired:host.kill();host.wait()
        client.close()


if __name__=='__main__':run()
