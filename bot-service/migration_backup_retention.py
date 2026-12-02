"""Explicit 14-day migration-backup TTL activation after a verified local restore.

No startup hooks, connections or automatic approval of an unverified backup.
Legacy migration completion times must be reviewed explicitly, never inferred
from migration start time or from the date retention is activated.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from bson import json_util
from signal_contract import require, utc
from signal_migration import fingerprint

COLLECTION = 'signal_migration_a05_backups'
TTL_NAME = 'verified_migration_backup_retention'
TTL_FIELD = 'backupExpireAt'
RETENTION_DAYS = 14


def original(document):
    return {k: v for k, v in document.items() if k not in (TTL_FIELD, 'verifiedSnapshotFingerprint')}


class MigrationBackupRetention:
    def __init__(self, database):
        self.db = database

    def inspect(self, backup_path, restored_database, *, now, reviewed_completion_times=None):
        now_date = utc(now)
        reviewed = reviewed_completion_times or {}
        snapshot = json_util.loads(Path(backup_path).read_text(encoding='utf-8'),
            json_options=json_util.CANONICAL_JSON_OPTIONS.with_options(tz_aware=True))
        require(snapshot.get('version') == 1 and fingerprint(snapshot['collections']) == snapshot.get('fingerprint'),
                'Backup integrity mismatch')
        name = restored_database.name
        require(re.fullmatch(r'cryptobot_restore_test_[a-f0-9]{12}', name) and
                restored_database.client.address is not None and restored_database.client.address[0] == '127.0.0.1',
                'Local restore rehearsal required')
        require(restored_database['__test_guard'].find_one({'_id': 'a14-restore'}) ==
                {'_id': 'a14-restore', 'runId': name.rsplit('_', 1)[1]}, 'Missing restore ownership marker')
        for collection, contents in snapshot['collections'].items():
            require(list(restored_database[collection].find().sort('_id', 1)) == contents['documents'],
                    'Restored backup data differs: ' + collection)
        require(COLLECTION in snapshot['collections'] and 'signal_migration_a05' in snapshot['collections'],
                'Snapshot must include migration backups and audit')
        audits = list(self.db.signal_migration_a05.find().sort('_id', 1))
        require(audits and all(a['state'] == 'completed' for a in audits), 'All migrations must be completed')
        require(audits == snapshot['collections']['signal_migration_a05']['documents'], 'Migration audit changed since backup')
        dates = {}
        for audit in audits:
            value = audit.get('completedAt')
            if value is None:
                value = reviewed.get(audit['_id'])
            require(value is not None, 'Missing completion timestamp; explicit historical review required')
            date = value if isinstance(value, datetime) else utc(value)
            require(date.tzinfo is not None and utc(audit['plan']['now']) <= date <= now_date,
                    'Invalid migration completion timestamp')
            dates[audit['_id']] = date
        expected = snapshot['collections'][COLLECTION]['documents']
        current = list(self.db[COLLECTION].find().sort('_id', 1))
        require([original(d) for d in current] == [original(d) for d in expected], 'Backup records changed since snapshot')
        updates = []
        for doc in current:
            migration = doc.get('migrationId')
            require(migration is None or migration in dates, 'Unknown backup migration')
            # Old backups lack a migration ID. The latest completed migration
            # is a conservative anchor: never delete earlier than any of them.
            expires = (dates[migration] if migration else max(dates.values())) + timedelta(days=RETENTION_DAYS)
            require(TTL_FIELD not in doc or doc[TTL_FIELD] == expires, 'Existing expiry differs')
            updates.append((doc['_id'], expires))
        specs = list(self.db[COLLECTION].list_indexes())
        for spec in specs:
            if 'expireAfterSeconds' in spec or spec['name'] == TTL_NAME:
                require(spec['name'] == TTL_NAME and dict(spec['key']) == {TTL_FIELD: 1} and
                        spec.get('expireAfterSeconds') == 0 and 'partialFilterExpression' not in spec,
                        'Unexpected migration backup TTL')
        return dict(now=now, backupFingerprint=snapshot['fingerprint'],
            fingerprint=fingerprint({'documents': current, 'indexes': specs, 'audits': audits}),
            reviewedCompletionTimes=reviewed, updates=updates, count=len(current),
            immediatelyEligible=sum(date <= now_date for _, date in updates))

    def apply(self, plan, backup_path, restored_database, *, max_immediate_deletions, writers_paused=False):
        require(writers_paused is True, 'Backup retention activation requires stopped writers')
        now = self.db.client.admin.command('hello')['localTime'].replace(tzinfo=timezone.utc)
        require(0 <= (now - utc(plan['now'])).total_seconds() <= 300, 'Backup retention plan expired')
        fresh = self.inspect(backup_path, restored_database, now=now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                             reviewed_completion_times=plan['reviewedCompletionTimes'])
        require(fresh['fingerprint'] == plan['fingerprint'] and fresh['backupFingerprint'] == plan['backupFingerprint'],
                'Stale backup retention plan')
        require(type(max_immediate_deletions) is int and max_immediate_deletions >= fresh['immediatelyEligible'],
                'Backup deletion count exceeds reviewed budget')
        for identity, date in fresh['updates']:
            self.db[COLLECTION].update_one({'_id': identity}, {'$set': {
                TTL_FIELD: date, 'verifiedSnapshotFingerprint': fresh['backupFingerprint']}})
        self.db[COLLECTION].create_index(TTL_FIELD, name=TTL_NAME, expireAfterSeconds=0)
        return {k: fresh[k] for k in ('count', 'immediatelyEligible', 'backupFingerprint')}
