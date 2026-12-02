"""Explicit, offline-window migration. No implicit connection or config imports.

Call inspect first, review capacity/deletion counts, then apply its fingerprint.
Writers must stay stopped for the entire DDL/backfill window. DDL is not part
of the document transactions. Failed runs leave TTL disabled and can resume.
"""
from copy import deepcopy
from hashlib import sha256
from datetime import timezone

from bson import BSON, json_util
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from signal_contract import TERMINAL, require, scope_key, utc, validate_contract, validate_deferred_outcome

TTL_NAME = 'terminal_retention_by_timeframe'
TTL_FILTER = {'contract.status': {'$in': sorted(TERMINAL)}}
COLLECTIONS = ('signals', 'signal_v1', 'signal_observations_v1', 'signal_scopes_v1', 'signal_strategies_v1',
               'legacy_scan_receipts', 'legacy_scan_scopes')


def fingerprint(value):
    return sha256(json_util.dumps(value, sort_keys=True).encode()).hexdigest()


def transformed(name, doc):
    result = deepcopy(doc)
    if name == 'signals':
        require(doc.get('recordClass') in (None, 'legacy_unverified') and doc.get('contract') is None,
                'Unexpected legacy classification or embedded contract')
        result.update(recordClass='legacy_unverified', contract=None)
        # Never synthesize first_price, first_opened_at, status or endedAt.
    else:
        contract = doc['contract']
        validate_contract(contract)
        validate_deferred_outcome(doc)
        require(str(doc['_id']) == contract['signalId'], 'Document/contract identity mismatch')
        require(doc.get('scopeKey') == scope_key(contract), 'Scope identity mismatch')
        require(type(doc.get('revision')) is int and doc['revision'] > 0, 'Invalid record revision')
        result.pop('retentionUntilDate', None)
        if contract['status'] in TERMINAL:
            result['retentionUntilDate'] = utc(contract['retentionUntil'])
    return result


class SignalMigration:
    def __init__(self, database):
        self.db = database

    def inspect(self, *, now):
        """Read-only inventory; bytes are logical BSON, not disk/free-space estimates."""
        utc(now)
        snapshot, indexes, blockers = {}, {}, []
        report = dict(counts={}, logicalBytes=0, backupBytes=0, changes=0,
                      terminal=0, open=0, immediatelyEligible=0, legacy=0)
        for name in COLLECTIONS:
            docs = list(self.db[name].find().sort('_id', 1))
            snapshot[name] = docs
            indexes[name] = list(self.db[name].list_indexes()) if name in self.db.list_collection_names() else []
            report['counts'][name] = len(docs)
            report['logicalBytes'] += sum(len(BSON.encode(doc)) for doc in docs)
            if name not in ('signals', 'signal_v1'):
                continue
            for doc in docs:
                try:
                    changed = transformed(name, doc)
                    report['backupBytes'] += len(BSON.encode(doc))
                    if changed != doc:
                        report['changes'] += 1
                    if name == 'signals':
                        report['legacy'] += 1
                    elif doc['contract']['status'] == 'open':
                        report['open'] += 1
                    else:
                        report['terminal'] += 1
                        if utc(doc['contract']['retentionUntil']) <= utc(now):
                            report['immediatelyEligible'] += 1
                except (ValueError, KeyError, TypeError) as exc:
                    blockers.append(f'{name}/{doc["_id"]}: {exc}')
        active = {}
        for doc in snapshot['signal_v1']:
            if doc.get('contract', {}).get('status') == 'open' and not doc.get('deferredOutcome'):
                key = doc.get('scopeKey')
                if key in active:
                    blockers.append('Duplicate active scope')
                active[key] = str(doc['_id'])
        reservations = {s['_id']: s.get('activeSignalId') for s in snapshot['signal_scopes_v1']}
        if any(reservations.get(k) != v for k, v in active.items()) or any(
                v is not None and active.get(k) != v for k, v in reservations.items()):
            blockers.append('Active reservation mismatch')
        for name, specs in indexes.items():
            for spec in specs:
                if 'expireAfterSeconds' not in spec:
                    continue
                if name == 'signals' and dict(spec['key']) in ({'created_at': 1}, {'expires_at': 1}):
                    continue
                if (name == 'signal_v1' and spec['name'] == TTL_NAME and
                    dict(spec['key']) == {'retentionUntilDate': 1} and spec['expireAfterSeconds'] == 0 and
                    spec.get('partialFilterExpression') == TTL_FILTER):
                    continue
                blockers.append(f'Unexpected TTL index: {name}/{spec["name"]}')
        report.update(blockers=blockers, indexes=indexes,
                      fingerprint=fingerprint({'documents': snapshot, 'indexes': indexes}), now=now)
        return report

    def apply(self, plan, *, max_logical_bytes, max_immediate_deletions, writers_paused=False):
        require(writers_paused is True, 'Migration requires a stopped-writer maintenance window')
        server_now = self.db.client.admin.command('hello')['localTime'].replace(tzinfo=timezone.utc)
        require(0 <= (server_now - utc(plan['now'])).total_seconds() <= 300, 'Plan expired or dated in the future')
        fresh = self.inspect(now=server_now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'))
        require(fresh['fingerprint'] == plan['fingerprint'], 'Stale migration plan; inspect again')
        require(not fresh['blockers'], 'Migration blocked: ' + '; '.join(fresh['blockers']))
        require(type(max_logical_bytes) is int and max_logical_bytes >= fresh['logicalBytes'] + fresh['backupBytes'],
                'Logical data plus backup exceeds reviewed capacity budget')
        require(type(max_immediate_deletions) is int and max_immediate_deletions >= fresh['immediatelyEligible'],
                'Immediate deletion count exceeds reviewed budget')
        require(self.db.client.admin.command('hello').get('setName'), 'Replica set required')
        audit = self.db['signal_migration_a05']
        backups = self.db['signal_migration_a05_backups']
        for name in (audit.name, backups.name):
            if name not in self.db.list_collection_names():
                self.db.create_collection(name)
        audit.update_one({'_id': plan['fingerprint']}, {'$setOnInsert': {
            'plan': fresh, 'state': 'started'}}, upsert=True)
        # Save index definitions before disabling destructive legacy policies.
        for name in ('signals', 'signal_v1'):
            for spec in fresh['indexes'][name]:
                if 'expireAfterSeconds' in spec:
                    self.db[name].drop_index(spec['name'])
        count = 0
        for name in ('signals', 'signal_v1'):
            for original in self.db[name].find().sort('_id', 1):
                updated = transformed(name, original)
                def write(session):
                    current = self.db[name].find_one({'_id': original['_id']}, session=session)
                    require(current == original, 'Record changed during migration; stop writers and re-inspect')
                    backup_id = fingerprint([name, original])
                    backups.update_one({'_id': backup_id}, {'$setOnInsert': {
                        'collection': name, 'before': original, 'afterHash': fingerprint(updated)}},
                        upsert=True, session=session)
                    self.db[name].replace_one({'_id': original['_id']}, updated, session=session)
                with self.db.client.start_session() as session:
                    session.with_transaction(write, read_concern=ReadConcern('snapshot'), write_concern=WriteConcern('majority'))
                count += int(original != updated)
        final_now = self.db.client.admin.command('hello')['localTime'].replace(tzinfo=timezone.utc)
        verified = self.inspect(now=final_now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'))
        require(not verified['blockers'] and verified['changes'] == 0, 'Post-migration validation failed; TTL remains disabled')
        require(verified['immediatelyEligible'] <= max_immediate_deletions,
                'Deletion budget changed during migration; TTL remains disabled')
        self.db.signal_v1.create_index([('retentionUntilDate', 1)], name=TTL_NAME,
                                      expireAfterSeconds=0, partialFilterExpression=TTL_FILTER)
        audit.update_one({'_id': plan['fingerprint']}, {'$set': {'state': 'completed', 'changed': count}})
        return {'changed': count, 'ttlIndex': TTL_NAME}
