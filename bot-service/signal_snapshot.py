"""Maintenance snapshot and restore rehearsal. Never opens an implicit connection.

Restore is restricted to a new, explicitly marked local test database. TTL indexes
are quarantined so a successful restore cannot immediately delete recovered data.
Writers must remain stopped for the snapshot; this is not an online backup tool.
"""
import re
from copy import deepcopy
from bson import BSON
from signal_contract import require
from signal_migration import COLLECTIONS, fingerprint

SNAPSHOT_COLLECTIONS = COLLECTIONS + ('bot_runs', 'bot_scan_state',
    'signal_migration_a05', 'signal_migration_a05_backups')


def capture(database, *, writers_paused=False):
    require(writers_paused is True, 'Snapshot requires stopped writers')
    names = set(database.list_collection_names())
    data = {}
    for name in SNAPSHOT_COLLECTIONS:
        if name in names:
            data[name] = {'documents': list(database[name].find().sort('_id', 1)),
                          'indexes': list(database[name].list_indexes())}
    return {'version': 1, 'collections': data, 'fingerprint': fingerprint(data),
            'logicalBytes': sum(len(BSON.encode(d)) for c in data.values() for d in c['documents'])}


def restore_test(database, snapshot, *, max_logical_bytes):
    # Validate ownership before the first mutation. No URI, settings, or Atlas fallback.
    require(re.fullmatch(r'cryptobot_restore_test_[a-f0-9]{12}', database.name), 'Test restore database required')
    require(database.client.address is not None and database.client.address[0] == '127.0.0.1',
            'Restore rehearsal must use loopback')
    marker = database['__test_guard'].find_one({'_id': 'a14-restore'})
    require(marker == {'_id': 'a14-restore', 'runId': database.name.rsplit('_', 1)[1]}, 'Missing restore ownership marker')
    require(set(database.list_collection_names()) == {'__test_guard'}, 'Restore target must be empty')
    require(snapshot.get('version') == 1 and fingerprint(snapshot['collections']) == snapshot['fingerprint'],
            'Snapshot integrity mismatch')
    require(set(snapshot['collections']).issubset(SNAPSHOT_COLLECTIONS), 'Unknown snapshot collection')
    size = sum(len(BSON.encode(d)) for c in snapshot['collections'].values() for d in c['documents'])
    require(type(max_logical_bytes) is int and size <= max_logical_bytes, 'Restore capacity budget exceeded')
    quarantined = []
    for name, contents in snapshot['collections'].items():
        database.create_collection(name)
        if contents['documents']:
            database[name].insert_many(deepcopy(contents['documents']))
        for original in contents['indexes']:
            spec = dict(original)
            if spec['name'] == '_id_':
                continue
            if 'expireAfterSeconds' in spec:
                quarantined.append({'collection': name, 'index': deepcopy(spec)})
                continue
            keys = list(spec.pop('key').items())
            spec.pop('v', None)
            spec.pop('ns', None)
            database[name].create_index(keys, **spec)
        require(list(database[name].find().sort('_id', 1)) == contents['documents'], 'Restored documents differ')
    return {'restoredCollections': len(snapshot['collections']), 'logicalBytes': size,
            'quarantinedTtlIndexes': quarantined}
