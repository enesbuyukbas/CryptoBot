"""Live v1 schema checks independent of historical migration records."""
from signal_contract import TERMINAL, require

TTL_NAME = 'terminal_retention_by_timeframe'
TTL_FILTER = {'contract.status': {'$in': sorted(TERMINAL)}}
RECEIPT_TTL_NAME = 'receipt_retention_by_timeframe'
V1_COLLECTIONS = ('signal_v1', 'signal_observations_v1', 'signal_scopes_v1', 'signal_strategies_v1')


def validate_retention_indexes(db):
    """Fail closed before writes; never create or repair deletion indexes."""
    require({'signal_v1', 'signal_observations_v1'} <= set(db.list_collection_names()), 'Reviewed v1 collections are missing')
    ttl = db.signal_v1.index_information().get(TTL_NAME, {})
    require(ttl.get('key') == [('retentionUntilDate', 1)] and ttl.get('expireAfterSeconds') == 0
            and ttl.get('partialFilterExpression') == TTL_FILTER, 'Reviewed retention index is missing or changed')
    receipt = db.signal_observations_v1.index_information().get(RECEIPT_TTL_NAME, {})
    require(receipt.get('key') == [('expireAt', 1)] and receipt.get('expireAfterSeconds') == 0
            and 'partialFilterExpression' not in receipt, 'Reviewed receipt retention index is missing or changed')


def legacy_writes_blocked(db):
    # A v1 database remains protected even after its migration audit is removed.
    # An old migration marker also blocks legacy writes during historical upgrades.
    return bool(set(db.list_collection_names()) & {*V1_COLLECTIONS, 'signal_migration_a05'})
