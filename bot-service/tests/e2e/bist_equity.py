"""Guarded scan/storage/HTTP integration with deterministic observation fixtures."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'bot-service'),str(ROOT/'bot-service/tests')]
from mongo_test_support import connect_test_database
from test_bist_analysis import UNIVERSE, REV
from test_bist_equity_analysis import hourly
from bist_tracking_fixtures import local
from bist_observation import identifier
from bist_scan import scan
from bist_equity_repository import BistEquityRepository


def main():
    client,db=connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
    try:
        collections=('signal_v1','signal_observations_v1','signal_scopes_v1','signal_strategies_v1')
        before={name:list(db[name].find()) for name in collections}
        calls=[]
        def fetch(symbol,tf):
            calls.append((symbol,tf))
            return {'symbol':symbol,'interval':tf}
        def analyze(jobs,**kwargs):
            job=jobs[0]
            assert job['timeframe']=='1h' and job['fifteen']['interval']=='15m'
            obs=hourly(has_signal=job['symbol'] in ('THYAO','BIMAS'),
                       direction='SELL' if job['symbol']=='BIMAS' else 'BUY')
            obs['symbol']=job['symbol']; obs['scopeKey']=f"bist:equity:TRY:{job['symbol']}:1h"
            obs['observationId']=identifier(obs)
            yield dict(status=obs['decision'],observation=obs)
        result=scan(deepcopy(UNIVERSE),as_of=local(),revision=REV,fetch=fetch,analyze=analyze,equity_only=True)
        assert result['complete'] and len(calls)==200
        repo=BistEquityRepository(db,clock=local)
        assert repo.save_scan(result)=='created'
        expected=repo.get_snapshot()
        assert expected['summary']==dict(attempted=100,signal=2,no_signal=98,unavailable=0)
        with TemporaryDirectory(prefix='bist-http-') as folder:
            path=Path(folder)/'expected.json'
            path.write_text(json.dumps(expected,ensure_ascii=False,allow_nan=False),encoding='utf-8')
            env=os.environ.copy(); env['BIST_TEST_EXPECTED_PATH']=str(path)
            subprocess.run(['dotnet','run','--project','backend-service/BistPreviewTests',
                '--artifacts-path',str(ROOT/'docs/agent/bist-http-build'),'--','--storage-http'],
                cwd=ROOT,env=env,check=True,timeout=120)
        assert before=={name:list(db[name].find()) for name in collections}
        print('BIST scan/storage/HTTP integration completed; crypto collections unchanged.',flush=True)
    finally:client.close()


if __name__=='__main__':main()
