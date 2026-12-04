"""Separate opt-in BIST Lambda entrypoint. No Binance config or .env imports."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import time

from bist_local_refresh import due_slot
from bist_reference import KAP_URL, parse_kap_bist100
from bist_scan import scan
from bist_source_cache import fetch_cached


def eligible(event, now, enabled):
    if not enabled:
        return 'disabled'
    if not isinstance(event, dict):
        raise ValueError('Invalid BIST event')
    scheduled = event.get('source') == 'aws.events' and event.get('detail-type') == 'Scheduled Event'
    if not scheduled and (event.get('venue'),event.get('market')) != ('bist','equity'):
        raise ValueError('Expected explicit BIST equity event')
    if event.get('market','equity') != 'equity' or event.get('venue','bist') != 'bist':
        raise ValueError('Foreign market rejected')
    slot = due_slot(now)
    if slot is None:
        return 'outside_refresh_window'
    if scheduled and due_slot(datetime.fromisoformat(event['time'].replace('Z','+00:00'))) != slot:
        return 'obsolete_event'
    return None


def execute(now, revision, repository, universe, fetch, remaining_ms, *, scanner=scan):
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Explicit implementation commit required')
    slot = due_slot(now)
    if slot is None:
        return {'status':'outside_refresh_window'}
    previous = repository.last_scan_at()
    if previous and previous >= datetime.fromisoformat(slot) + timedelta(minutes=15):
        return {'status':'already_completed'}
    if remaining_ms() < 60000:
        raise RuntimeError('Insufficient BIST execution budget')
    report = scanner(universe, as_of=now, revision=revision, fetch=fetch, equity_only=True,
                     should_stop=lambda:remaining_ms() < 60000)
    if not report['complete']:
        raise RuntimeError('Incomplete BIST scan: ' + str(report['stopReason']))
    return {'status':repository.save_scan(report), 'stocks':100, 'basisTimeframe':'1h'}


def handler(event, context):
    now = datetime.now(timezone.utc)
    client = None
    try:
        skip = eligible(event, now, os.environ.get('BIST_ENABLED') == 'true')
        if skip:
            return {'status':skip}
        revision = os.environ['BIST_IMPLEMENTATION_REVISION']
        if not re.fullmatch(r'[0-9a-f]{40}',revision):
            raise ValueError('Explicit implementation commit required')
        import boto3
        import requests
        from pymongo import MongoClient
        from bist_equity_repository import BistEquityRepository
        secret = json.loads(boto3.client('secretsmanager').get_secret_value(
            SecretId=os.environ['BIST_MONGO_SECRET_ARN'])['SecretString'])
        # The secret must be dedicated to BIST; deploy with a DB user restricted
        # to bist_equity_current_v1. Never use the Spot/Futures bot environment.
        client = MongoClient(secret['uri'], serverSelectionTimeoutMS=10000, connectTimeoutMS=10000,
                             socketTimeoutMS=10000, tz_aware=True)
        repository = BistEquityRepository(client[secret['database']])
        with requests.Session() as session:
            session.headers['User-Agent'] = 'TrendiePilot-BIST/1.0'
            def universe():
                response=session.get(KAP_URL,timeout=20)
                response.raise_for_status()
                return parse_kap_bist100(response.content.decode('utf-8'),fetched_at=now)
            def request_history(symbol,tf,query):
                time.sleep(.5)
                response=session.get('https://query1.finance.yahoo.com/v8/finance/chart/'+symbol+'.IS',
                    params={'interval':tf,**query,'events':'div,splits'},timeout=20)
                response.raise_for_status()
                return response.json()
            def fetch(symbol,tf):
                return fetch_cached(Path('/tmp/bist-source-cache'),symbol,tf,
                                    now=datetime.now(timezone.utc),request=request_history)
            # Resolve membership only when execute actually starts the scan.
            def scanner(*args,**kwargs):
                return scan(universe(),**kwargs)
            result=execute(now,revision,repository,None,fetch,context.get_remaining_time_in_millis,scanner=scanner)
            print(json.dumps({'bist':result}))
            return result
    except Exception as exc:
        print(json.dumps({'bist':'error','errorType':type(exc).__name__}))
        raise RuntimeError('BIST invocation failed; inspect sanitized run status') from None
    finally:
        if client is not None:
            client.close()
