"""Injected BIST current-analysis store; no environment, client or live wiring.

One atomic document holds the complete current universe, not executed trades or
verified outcomes. Research observation history remains in its separate store.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from bist_equity_analysis import build_scan_snapshot
from bist_observation import stamp

COLLECTION = 'bist_equity_current_v1'
KEY = 'XU100:1h'
LOCK_KEY = 'XU100:1h:scan-lock'
# Longer than Lambda's hard 15-minute runtime; a killed invocation cannot
# continue scanning after another invocation takes over this lease.
SCAN_LEASE_SECONDS = 1200


class BistEquityRepository:
    def __init__(self, database, *, clock=None):
        self.records = database[COLLECTION]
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
            current = self.records.find_one({'_id':KEY})
            if current is None:
                try:
                    self.records.insert_one(document)
                    return 'created'
                except DuplicateKeyError:
                    continue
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
                {'_id':KEY, 'scanAt':current['scanAt'], 'contentHash':current['contentHash']}, document)
            if result.matched_count == 1:
                return 'updated'
        raise RuntimeError('Concurrent BIST update; retry the complete scan')

    def get_snapshot(self):
        stored = self.records.find_one({'_id':KEY})
        return deepcopy(stored['snapshot']) if stored else None

    def last_scan_at(self):
        stored = self.records.find_one({'_id':KEY}, {'scanAt':1})
        return datetime.fromisoformat(stored['scanAt']) if stored else None
