"""Shorten only verified, terminal Binance expiry records; never delete directly."""
from copy import deepcopy
from datetime import timedelta

from outcome_evaluator import stamp
from signal_contract import EXPIRED_RETENTION_DAYS, utc, validate_contract


def shorten_expired_retention(db, *, apply=False):
    query = {'contract.venue': 'binance', 'contract.market': {'$in': ['spot', 'usdt_perpetual']},
             'contract.status': 'expired'}
    report = {'examined': 0, 'eligible': 0, 'updated': 0, 'conflicts': 0}
    for document in db.signal_v1.find(query):
        report['examined'] += 1
        current = document['contract']
        validate_contract(current)
        until = utc(current['endedAt']) + timedelta(days=EXPIRED_RETENTION_DAYS)
        if utc(current['retentionUntil']) <= until:
            continue
        report['eligible'] += 1
        if not apply:
            continue
        updated = deepcopy(current)
        updated['retentionUntil'] = stamp(until)
        validate_contract(updated)

        def write(session):
            result = db.signal_v1.update_one(
                {'_id': document['_id'], 'revision': document['revision'],
                 'contract.status': 'expired', 'contract.retentionUntil': current['retentionUntil']},
                {'$set': {'contract.retentionUntil': stamp(until), 'retentionUntilDate': until},
                 '$inc': {'revision': 1}}, session=session)
            if result.modified_count:
                db.signal_observations_v1.update_many(
                    {'signalId': str(document['_id']), 'action': {'$ne': 'ignored_stale'}},
                    {'$set': {'expireAt': until}}, session=session)
            return result.modified_count

        with db.client.start_session() as session:
            changed = session.with_transaction(write)
        report['updated' if changed else 'conflicts'] += 1
    return report
