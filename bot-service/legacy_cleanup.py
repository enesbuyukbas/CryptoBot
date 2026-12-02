"""Explicit retirement of legacy data. No connections, config imports or startup hooks.

Only legacy-classified signals and backups whose source is `signals` are deleted.
Collections/indexes and migration audit stay intact for deployed v1 startup checks.
"""
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern
from signal_contract import require
from signal_migration import fingerprint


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
