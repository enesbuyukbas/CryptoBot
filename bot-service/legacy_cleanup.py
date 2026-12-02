"""Explicit retirement of legacy data. No connections, config imports or startup hooks.

Only legacy-classified signals and backups whose source is `signals` are deleted.
Collections/indexes and migration audit stay intact for deployed v1 startup checks.
"""
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern
from signal_contract import require
from signal_migration import fingerprint
from runtime_schema import validate_retention_indexes

RETIRED_COLLECTIONS = ('signals', 'signal_migration_a05_backups', 'signal_migration_a05')


def drop_retired_collections(db, *, writers_paused=False, independent_runtime_verified=False):
    """Explicit maintenance DDL, safe to resume; all preconditions precede any drop.

    Caller must drain writers and verify the deployed migration-independent runtime.
    Nonempty signal/backup collections are never dropped by this operation.
    """
    require(writers_paused is True and independent_runtime_verified is True,
            'Pause writers and verify the deployed independent runtime first')
    validate_retention_indexes(db)
    for name in RETIRED_COLLECTIONS[:2]:
        require(db[name].find_one() is None, 'Retired signal/backup collection must be empty')
    require(all(d.get('state') == 'completed' for d in db.signal_migration_a05.find()),
            'Incomplete migration blocks removal')
    existing = set(db.list_collection_names())
    removed = []
    for name in RETIRED_COLLECTIONS:
        if name in existing:
            db.drop_collection(name)
            removed.append(name)
    require(not set(RETIRED_COLLECTIONS) & set(db.list_collection_names()), 'Retired collections remain')
    return removed


def inspect_legacy_cleanup(db, *, session=None):
    audits = list(db.signal_migration_a05.find({}, session=session))
    require(audits and all(a.get('state') == 'completed' for a in audits),
            'Completed migration required')
    signals = list(db.signals.find({}, session=session).sort('_id', 1))
    require(all(d.get('recordClass') == 'legacy_unverified' and d.get('contract') is None
                for d in signals), 'Unexpected non-legacy signal; refusing cleanup')
    backups = list(db.signal_migration_a05_backups.find(
        {'collection': 'signals'}, session=session).sort('_id', 1))
    require(all(isinstance(d.get('before'), dict) and d['before'].get('contract') is None
                and d['before'].get('recordClass') in (None, 'legacy_unverified')
                for d in backups), 'Unexpected non-legacy backup; refusing cleanup')
    return {'signals': len(signals), 'backups': len(backups),
            'fingerprint': fingerprint({'signals': signals, 'backups': backups})}


def delete_legacy_data(db, plan, *, legacy_writer_disabled=False):
    require(legacy_writer_disabled is True, 'Legacy writer must be disabled')
    def write(session):
        require(inspect_legacy_cleanup(db, session=session) == plan,
                'Legacy data changed since review')
        signals = db.signals.delete_many(
            {'recordClass': 'legacy_unverified', 'contract': None}, session=session)
        backups = db.signal_migration_a05_backups.delete_many(
            {'collection': 'signals'}, session=session)
        require(signals.deleted_count == plan['signals'] and backups.deleted_count == plan['backups'],
                'Deletion count differs from review')
        return {'deletedSignals': signals.deleted_count, 'deletedBackups': backups.deleted_count}
    with db.client.start_session() as session:
        return session.with_transaction(write, read_concern=ReadConcern('snapshot'),
                                        write_concern=WriteConcern('majority'))
