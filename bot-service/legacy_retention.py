"""Explicit legacy TTL activation after a file backup and local restore verification.

No connection, environment configuration or startup side effect. Writers must be
stopped throughout review/apply. Unknown legacy dates are retained, never guessed.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from bson import json_util

from signal_contract import require, utc
from signal_migration import fingerprint, transformed

LEGACY_TTL_NAME = 'legacy_verified_retention'
LEGACY_TTL_FIELD = 'legacyRetentionUntilDate'
LEGACY_TTL_FILTER = {'recordClass': 'legacy_unverified'}


def is_verified_legacy_ttl(spec):
    return (spec.get('name') == LEGACY_TTL_NAME and
            dict(spec.get('key', {})) == {LEGACY_TTL_FIELD: 1} and
            spec.get('expireAfterSeconds') == 0 and
            spec.get('partialFilterExpression') == LEGACY_TTL_FILTER)


def expiration(document, indexes):
    dates = []
    for spec in indexes:
        if 'expireAfterSeconds' not in spec:
            continue
        key = dict(spec['key'])
        verified = is_verified_legacy_ttl(spec)
        require(verified or (key in ({'created_at': 1}, {'expires_at': 1}) and
                'partialFilterExpression' not in spec),
                'Unsupported original legacy TTL; review required')
        seconds = spec['expireAfterSeconds']
        require(isinstance(seconds, int) and not isinstance(seconds, bool) and seconds >= 0,
                'Invalid original legacy TTL duration')
        value = document.get(next(iter(key)))
        # Array or non-date values need explicit review; do not guess a date.
        if isinstance(value, list):
            return None
        if isinstance(value, datetime):
            dates.append(value.replace(tzinfo=timezone.utc) + timedelta(seconds=seconds))
    return min(dates) if dates else None


class LegacyRetention:
    def __init__(self, database):
        self.db = database

    def inspect(self, backup_path, restored_database, *, now):
        now_date = utc(now)
        snapshot = json_util.loads(Path(backup_path).read_text(encoding='utf-8'),
                                   json_options=json_util.CANONICAL_JSON_OPTIONS.with_options(tz_aware=True))
        require(snapshot.get('version') == 1 and
                fingerprint(snapshot['collections']) == snapshot.get('fingerprint'), 'Backup integrity mismatch')
        # Inspect actual restored bytes, not an unverified caller-supplied success flag.
        name = restored_database.name
        require(re.fullmatch(r'cryptobot_restore_test_[a-f0-9]{12}', name) and
                restored_database.client.address is not None and
                restored_database.client.address[0] == '127.0.0.1', 'Local restore rehearsal required')
        require(restored_database['__test_guard'].find_one({'_id': 'a14-restore'}) ==
                {'_id': 'a14-restore', 'runId': name.rsplit('_', 1)[1]}, 'Missing restore ownership marker')
        for collection, contents in snapshot['collections'].items():
            require(list(restored_database[collection].find().sort('_id', 1)) == contents['documents'],
                    'Restored backup data differs: ' + collection)
        require(self.db.signal_migration_a05.find_one({'state': 'completed'}) is not None and
                self.db.signal_migration_a05.find_one({'state': 'started'}) is None,
                'Completed migration and stopped legacy writer required')
        original = snapshot['collections'].get('signals', {'documents': [], 'indexes': []})
        current = list(self.db.signals.find().sort('_id', 1))
        require(len(current) == len(original['documents']), 'Legacy data changed since backup')
        updates, unknown = [], 0
        for old, actual in zip(original['documents'], current):
            expected = transformed('signals', old)
            date = expiration(old, original['indexes'])
            if LEGACY_TTL_FIELD in actual:
                require(actual[LEGACY_TTL_FIELD] == date, 'Existing legacy expiry differs from backup')
                expected[LEGACY_TTL_FIELD] = date
            require(actual == expected, 'Legacy data changed since backup')
            unknown += date is None
            updates.append((old['_id'], date))
        specs = list(self.db.signals.list_indexes()) if 'signals' in self.db.list_collection_names() else []
        require(not any('expireAfterSeconds' in s and not is_verified_legacy_ttl(s) for s in specs),
                'Unreviewed legacy TTL must be disabled by migration first')
        return dict(now=now, backupFingerprint=snapshot['fingerprint'], count=len(current),
                    unknownExpiry=unknown, immediatelyEligible=sum(date is not None and date <= now_date for _, date in updates),
                    fingerprint=fingerprint({'documents': current, 'indexes': specs}), updates=updates)

    def apply(self, plan, backup_path, restored_database, *, max_immediate_deletions, writers_paused=False):
        require(writers_paused is True, 'Legacy retention requires stopped writers')
        now = self.db.client.admin.command('hello')['localTime'].replace(tzinfo=timezone.utc)
        require(0 <= (now - utc(plan['now'])).total_seconds() <= 300, 'Legacy retention plan expired')
        fresh = self.inspect(backup_path, restored_database,
                             now=now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'))
        require(fresh['fingerprint'] == plan['fingerprint'] and
                fresh['backupFingerprint'] == plan['backupFingerprint'], 'Stale legacy retention plan')
        require(type(max_immediate_deletions) is int and max_immediate_deletions >= fresh['immediatelyEligible'],
                'Legacy deletion count exceeds reviewed budget')
        # Existing activated TTL is left alone on a no-change repeat. If records
        # have already expired, a fresh backup/rehearsal is required instead.
        for identity, date in fresh['updates']:
            if date is not None:
                self.db.signals.update_one({'_id': identity, 'recordClass': 'legacy_unverified'},
                                          {'$set': {LEGACY_TTL_FIELD: date}})
        verified = self.inspect(backup_path, restored_database,
                                now=self.db.client.admin.command('hello')['localTime'].replace(tzinfo=timezone.utc)
                                .isoformat(timespec='milliseconds').replace('+00:00', 'Z'))
        require(verified['immediatelyEligible'] <= max_immediate_deletions, 'Legacy deletion budget changed')
        self.db.signals.create_index(LEGACY_TTL_FIELD, name=LEGACY_TTL_NAME, expireAfterSeconds=0,
                                     partialFilterExpression=LEGACY_TTL_FILTER)
        return {k: verified[k] for k in ('count', 'unknownExpiry', 'immediatelyEligible', 'backupFingerprint')}
