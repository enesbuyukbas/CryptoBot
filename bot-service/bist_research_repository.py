"""Explicitly injected Mongo research store, separate from all live signals.

No config/env/client creation, scheduler registration, TTL, or legacy access.
One immutable observation per fingerprint; tracking uses optimistic revisions.
This is not an active-signal publication/replacement repository.
"""
from copy import deepcopy
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from bist_observation import validate_observation, stamp, identifier
from bist_research_tracking import evaluate_research

COLLECTION = 'bist_research_observations_v1'


class StaleResearchRevision(ValueError):
    pass


class BistResearchRepository:
    def __init__(self, database, *, clock=None):
        self.records = database[COLLECTION]
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.initialized = False

    def initialize(self):
        self.records.create_index([('scopeKey', 1), ('candleClosedAt', 1)], name='bist_research_scope_candle')
        self.initialized = True

    def record(self, observation):
        if not self.initialized:
            raise RuntimeError('Initialize research storage explicitly')
        validate_observation(observation)
        doc = {'_id': observation['observationId'], 'scopeKey': observation['scopeKey'],
               'candleClosedAt': observation['candleClosedAt'], 'recordedAt': stamp(self.clock()),
               'observation': deepcopy(observation), 'revision': 0, 'tracking': None}
        try:
            self.records.insert_one(doc)
            return 'created'
        except DuplicateKeyError:
            existing = self.records.find_one({'_id': doc['_id']})
            if existing is None or identifier(existing['observation']) != doc['_id']:
                raise ValueError('Conflicting research observation identity')
            return 'duplicate'

    def get(self, observation_id):
        return self.records.find_one({'_id': observation_id})

    def evaluate(self, observation_id, expected_revision, evidence, *, through, evaluated_at):
        if not self.initialized:
            raise RuntimeError('Initialize research storage explicitly')
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError('Invalid research revision')
        stored = self.get(observation_id)
        if stored is None:
            raise ValueError('Unknown research observation')
        if stored['revision'] != expected_revision:
            raise StaleResearchRevision('Reload research observation before evaluation')
        result = evaluate_research(stored['observation'], evidence, through=through, evaluated_at=evaluated_at)
        old = stored['tracking']
        if old is not None:
            refined_touch = False
            touches = ('target_range_touch', 'stop_range_touch', 'ambiguous_range_touch')
            if old['phase'] in touches:
                if result['phase'] not in touches or (old['phase'] != 'ambiguous_range_touch' and result['phase'] != old['phase']):
                    raise ValueError('Cannot discard or contradict a recorded range touch')
                before, after = old['uncertainInterval'], result['uncertainInterval']
                refined_touch = (datetime.fromisoformat(before['from']) <= datetime.fromisoformat(after['from'])
                                 < datetime.fromisoformat(after['to']) <= datetime.fromisoformat(before['to']))
                if not refined_touch:
                    raise ValueError('Refined touch must stay inside its recorded interval')
            for field in ('through', 'evaluatedAt', *(() if refined_touch else ('checkedThrough',))):
                if datetime.fromisoformat(result[field]) < datetime.fromisoformat(old[field]):
                    raise ValueError('Research tracking cannot rewind or discard earlier coverage')
        # Full evidence from analyzedAt is required; no implicit reuse of stale bars.
        changed = self.records.update_one({'_id': observation_id, 'revision': expected_revision},
            {'$set': {'tracking': result}, '$inc': {'revision': 1}})
        if changed.modified_count != 1:
            raise StaleResearchRevision('Concurrent research evaluation; reload')
        return deepcopy(result)
