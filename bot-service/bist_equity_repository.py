"""Injected BIST current-analysis store; no environment, client or live wiring.

One atomic document holds the complete current universe, not executed trades or
verified outcomes. Research observation history remains in its separate store.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from pymongo.errors import DuplicateKeyError

from bist_equity_analysis import build_scan_snapshot
from bist_observation import stamp

COLLECTION = 'bist_equity_current_v1'
TODAY_COLLECTION = 'bist_equity_today_v1'
ISTANBUL = ZoneInfo('Europe/Istanbul')
KEY = 'XU100:1h'
LOCK_KEY = 'XU100:1h:scan-lock'
# Longer than Lambda's hard 15-minute runtime; a killed invocation cannot
# continue scanning after another invocation takes over this lease.
SCAN_LEASE_SECONDS = 1200


class BistEquityRepository:
    def __init__(self, database, *, clock=None):
        self.database = database
        self.records = database[COLLECTION]
        self.today = database[TODAY_COLLECTION]
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def acquire_scan(self):
        now = self.clock()
        token = uuid4().hex
        try:
            self.records.update_one(
                {'_id':LOCK_KEY, 'expiresAt':{'$lte':now}},
                {'$set':{'owner':token,'expiresAt':now+timedelta(seconds=SCAN_LEASE_SECONDS)}},
                upsert=True)
        except DuplicateKeyError:
            return None
        return token

    def release_scan(self, token):
        # An expired owner must never release a newer invocation's lease.
        self.records.update_one({'_id':LOCK_KEY,'owner':token},
                                {'$set':{'expiresAt':self.clock()},'$unset':{'owner':''}})

    def save_scan(self, report):
        # Index setup is outside the transaction. Only daily documents expire.
        self.today.create_index('expiresAt', expireAfterSeconds=0, name='bist_today_expiry')
        def save(session):
            result = self._save_scan(report, session)
            if result not in ('created', 'updated'):
                return result
            now = self.clock()
            scan_at = datetime.fromisoformat(report['as_of'])
            day = scan_at.astimezone(ISTANBUL).date()
            # Replayed historical scans must not create today's signals.
            if day != now.astimezone(ISTANBUL).date():
                return result
            key = day.isoformat()
            old = self.today.find_one({'_id':key}, session=session)
            snapshot = self.records.find_one({'_id':KEY}, session=session)['snapshot']
            rows = merge_daily_rows(old['payload']['rows'] if old else [], snapshot['rows'], scan_at)
            expiry = datetime.combine(day + timedelta(days=1), datetime.min.time(), ISTANBUL)
            payload = dict(schema='bist-equity-today-v1', venue='bist', market='equity',
                           currency='TRY', day=key, generatedAt=stamp(now), rows=rows)
            self.today.replace_one({'_id':key}, dict(_id=key, expiresAt=expiry, payload=payload),
                                   upsert=True, session=session)
            return result
        for attempt in range(5):
            try:
                with self.database.client.start_session() as session:
                    return session.with_transaction(save)
            except DuplicateKeyError:
                if attempt == 4:
                    raise

    def _save_scan(self, report, session):
        now = self.clock()
        scan_at = datetime.fromisoformat(report['as_of'])
        scan_stamp = stamp(scan_at)
        if scan_at > now:
            raise ValueError('Cannot store a future scan')
        snapshot = build_scan_snapshot(report, generated_at=now)
        if any(row['analyzedAt'] and datetime.fromisoformat(row['analyzedAt']) > scan_at
               for row in snapshot['rows']):
            raise ValueError('Observation is later than the scan clock')
        content = {k:v for k,v in snapshot.items() if k != 'generatedAt'}
        digest = hashlib.sha256(json.dumps(content,sort_keys=True,allow_nan=False,
                                          separators=(',', ':')).encode()).hexdigest()
        document = dict(_id=KEY, scanAt=scan_stamp, contentHash=digest, snapshot=snapshot)
        for _ in range(5):
            current = self.records.find_one({'_id':KEY}, session=session)
            if current is None:
                try:
                    self.records.insert_one(document, session=session)
                    return 'created'
                except DuplicateKeyError:
                    raise
            previous = datetime.fromisoformat(current['scanAt'])
            if scan_at < previous:
                return 'stale'
            if scan_at == previous:
                if current['contentHash'] != digest:
                    raise ValueError('Conflicting results for the same scan clock')
                return 'duplicate'
            # A later scan cannot silently replace known candles with older ones.
            old_rows = {row['symbol']:row for row in current['snapshot']['rows']}
            for row in snapshot['rows']:
                old = old_rows.get(row['symbol'])
                if old and old['candleClosedAt'] and row['candleClosedAt'] and (
                        datetime.fromisoformat(row['candleClosedAt']) < datetime.fromisoformat(old['candleClosedAt'])):
                    raise ValueError('Source candle cannot rewind')
            result = self.records.replace_one(
                {'_id':KEY, 'scanAt':current['scanAt'], 'contentHash':current['contentHash']}, document, session=session)
            if result.matched_count == 1:
                return 'updated'
        raise RuntimeError('Concurrent BIST update; retry the complete scan')

    def get_snapshot(self):
        stored = self.records.find_one({'_id':KEY})
        return deepcopy(stored['snapshot']) if stored else None

    def last_scan_at(self):
        stored = self.records.find_one({'_id':KEY}, {'scanAt':1})
        return datetime.fromisoformat(stored['scanAt']) if stored else None


def merge_daily_rows(previous, current, scan_at):
    """One entry per symbol/direction; retain the first observed analysis intact."""
    rows = {row['todayKey']:deepcopy(row) for row in previous}
    latest = {row['symbol']:row for row in current}
    for row in rows.values():
        observed = latest.get(row['symbol'])
        row['lastCheckedAt'] = stamp(scan_at)
        row['latestStatus'] = ('unavailable' if not observed or observed['decision']=='unavailable'
            else 'continuing' if observed['candidate'] and observed['candidate']['direction']==row['candidate']['direction']
            else 'not_present')
    for row in current:
        if row['decision'] != 'signal' or not row['candidate']:
            continue
        key = row['symbol'] + ':' + row['candidate']['direction']
        if key not in rows:
            rows[key] = dict(deepcopy(row), todayKey=key, firstSeenAt=stamp(scan_at),
                             lastCheckedAt=stamp(scan_at), latestStatus='continuing')
    return sorted(rows.values(), key=lambda row:(row['firstSeenAt'],row['todayKey']))
