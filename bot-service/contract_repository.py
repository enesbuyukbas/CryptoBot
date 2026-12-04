"""Transactional v1 writer with compact replay receipts.

Requires an explicitly injected replica-set database and explicit initialize().
No .env/config imports, implicit connection, legacy collection, or TTL changes.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import time

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import CollectionInvalid, DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from signal_contract import (ContractError, RETENTION_DAYS, EXPIRED_REPLAY_RETENTION_DAYS, TERMINAL, canonical, digest, evidence_fingerprint,
                             require, require_fresh_analysis, scope_key, utc, validate_contract, validate_evaluation, validate_deferred_outcome)


class ObservationConflict(ContractError):
    pass


class ResolutionRequired(ContractError):
    pass


class StaleRevision(ContractError):
    pass


class TerminalStateError(ContractError):
    pass


@dataclass(frozen=True)
class WriteResult:
    action: str
    signal_id: str | None
    revision: int | None


class ContractRepository:
    def __init__(self, database, *, clock=None):
        self.db = database
        self.client = database.client
        self.signals = database["signal_v1"]
        self.observations = database["signal_observations_v1"]
        self.scopes = database["signal_scopes_v1"]
        self.strategies = database["signal_strategies_v1"]
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._initialized = False

    def initialize(self):
        hello = self.client.admin.command("hello")
        if not hello.get("setName"):
            raise RuntimeError("The v1 writer requires a replica set; no standalone fallback")
        for collection in (self.signals, self.observations, self.scopes, self.strategies):
            try:
                self.db.create_collection(collection.name)
            except CollectionInvalid:
                pass
        # Mongo's unique _id indexes protect signal identities, observation
        # receipts, scope reservations and strategy-version definitions.
        self.signals.create_index(
            [("scopeKey", 1), ("contract.entry.analysis.observationId", 1)],
            unique=True, name="unique_opening_observation")
        self.signals.create_index([("scopeKey", 1), ("contract.status", 1)], name="scope_status")
        self.observations.create_index([("scopeKey", 1), ("candleClosedAt", 1)], name="scope_candle_compact")
        self.observations.create_index('signalId', name='receipt_signal')
        self._initialized = True

    def _transaction(self, callback):
        if not self._initialized:
            raise RuntimeError("Call initialize explicitly before writing v1 records")
        # Initial concurrent upserts can lose a unique-key race without a
        # TransientTransactionError label. Retry the whole aborted transaction.
        for attempt in range(5):
            try:
                with self.client.start_session() as session:
                    return session.with_transaction(callback,
                        read_concern=ReadConcern("snapshot"),
                        write_concern=WriteConcern("majority"), max_commit_time_ms=10000)
            except DuplicateKeyError:
                if attempt == 4:
                    raise
                time.sleep(0.01 * (attempt + 1))

    def _lock_scope(self, key, session):
        # A real write serializes all writers/evaluators for this scope, even
        # when they otherwise touch different signals (prevents write skew).
        existing = self.scopes.find_one({'_id': key}, session=session)
        if existing is None:
            require(not self.signals.find_one({'scopeKey': key}, session=session) and
                    not self.observations.find_one({'scopeKey': key}, session=session),
                    'Missing replay boundary; explicit repair required')
        else:
            require(isinstance(existing.get('strategyVersion'), str), 'Missing replay strategy')
            utc(existing.get('lastCandleClosedAt'))
            require(isinstance(existing.get('retiredStrategyVersions'), list), 'Invalid replay boundary')
        return self.scopes.find_one_and_update({"_id": key}, {
            "$setOnInsert": {"activeSignalId": None, "lastCandleClosedAt": None,
                             "lastEndedAt": None,
                             "strategyVersion": None, "retiredStrategyVersions": []},
            "$inc": {"lockRevision": 1}}, upsert=True,
            return_document=ReturnDocument.AFTER, session=session)

    def _register_strategy(self, definition, session):
        key = digest([definition["id"], definition["version"]])
        stored = self.strategies.find_one({"_id": key}, session=session)
        if stored is None:
            self.strategies.insert_one({"_id": key, "definition": definition}, session=session)
        elif canonical(stored["definition"]) != canonical(definition):
            raise ObservationConflict("A strategy version cannot change its definition")

    def get_signal(self, signal_id):
        return self.signals.find_one({"_id": ObjectId(signal_id)})

    def get_active(self, contract_scope):
        reservation = self.scopes.find_one({"_id": scope_key(contract_scope)})
        if not reservation or reservation["activeSignalId"] is None:
            return None
        return self.signals.find_one({"_id": ObjectId(reservation["activeSignalId"]), "contract.status": "open"})

    def _receipt(self, candidate, key, result, session):
        # Replay compares identity and canonical evidence hash, not the full
        # observation. Entry/latest analyses remain in the signal contract.
        observation = candidate["latestObservation"]
        receipt = {
            "_id": observation["observationId"], "scopeKey": key,
            "evidenceHash": evidence_fingerprint(observation),
            "candleClosedAt": observation["candleClosedAt"],
            "signalId": result.signal_id, "action": result.action,
            "timeframe": candidate['timeframe']}
        if result.action == 'ignored_stale':
            receipt['expireAt'] = self.clock() + timedelta(days=RETENTION_DAYS[candidate['timeframe']])
        self.observations.insert_one(receipt, session=session)

    def _apply_evaluation(self, current, expected_revision, updated, session, now, verification=None):
        require(type(expected_revision) is int and expected_revision > 0, "Expected a positive integer revision")
        if current["contract"]["status"] in TERMINAL:
            if canonical(current["contract"]) == canonical(updated):
                return WriteResult("duplicate", str(current["_id"]), current["revision"])
            raise TerminalStateError("Terminal state cannot be overwritten or reopened")
        if current["revision"] != expected_revision:
            raise StaleRevision("Reload the signal and re-evaluate; snapshot is stale")
        validate_evaluation(current["contract"], updated)
        if updated["resolvedAt"] is not None:
            require(utc(updated["resolvedAt"]) <= now, "Cannot commit a future resolution")
        through = updated["coverage"]["checkedThrough"]
        require(through is None or utc(through) <= now, "Cannot checkpoint future history")
        change = {"$set": {"contract": updated, "lastEvaluationAttemptAt": now}, "$inc": {"revision": 1}}
        if updated['status'] in TERMINAL:
            change['$set']['retentionUntilDate'] = utc(updated['retentionUntil'])
        else:
            change['$unset'] = {'retentionUntilDate': ''}
        if updated['market'] == 'usdt_perpetual':
            if updated['status'] in TERMINAL or (verification is not None and
                    verification.get('reason') in (None, 'awaiting_close')):
                change.setdefault('$unset', {})['outcomeVerification'] = ''
            elif verification is not None:
                change['$set']['outcomeVerification'] = deepcopy(verification)
        result = self.signals.update_one({"_id": current["_id"], "revision": expected_revision,
            "contract.status": "open"}, change, session=session)
        if result.matched_count != 1:
            raise StaleRevision("Conditional signal update lost its revision")
        if updated['status'] in TERMINAL:
            receipt_until = (utc(updated['endedAt']) + timedelta(days=EXPIRED_REPLAY_RETENTION_DAYS)
                             if updated['status'] == 'expired' else utc(updated['retentionUntil']))
            self.observations.update_many({'signalId': str(current['_id']),
                'action': {'$ne': 'ignored_stale'}},
                {'$set': {'expireAt': receipt_until}}, session=session)
        return WriteResult("evaluated", str(current["_id"]), expected_revision + 1)

    def record_observation(self, candidate, *, resolved_active=None, expected_active_revision=None, defer_expired=False):
        """Accept a fresh, complete open candidate; preserve the current entry on refresh.

        A replacement requires the evaluator's final snapshot and expected
        revision. No TP/SL inference, auto-expiry or quote fetching occurs here.
        """
        candidate = deepcopy(candidate)
        resolved_active = deepcopy(resolved_active)
        validate_contract(candidate)
        require(candidate["status"] == "open", "Opening candidate must be open")
        require(candidate["entry"]["analysis"] == candidate["latestObservation"], "Opening candidate must describe one observation")
        require(candidate["coverage"]["status"] == "pending", "Opening candidate must not contain evaluation history")
        require((resolved_active is None) == (expected_active_revision is None), "Resolution and expected revision must be supplied together")
        require(type(defer_expired) is bool, "Invalid deferred expiry flag")
        if defer_expired:
            require(resolved_active is not None and resolved_active['status'] == 'open',
                    "Deferral needs an unresolved evaluation")
        key = scope_key(candidate)
        observation = candidate["latestObservation"]

        def write(session):
            now = self.clock()
            reservation = self._lock_scope(key, session)
            self._register_strategy(candidate["strategy"], session)
            prior = self.observations.find_one({"_id": observation["observationId"]}, session=session)
            if prior:
                if prior["evidenceHash"] != evidence_fingerprint(observation):
                    raise ObservationConflict("Repeated observation has different market evidence")
                existing = self.signals.find_one({"_id": ObjectId(prior["signalId"])}, session=session) if prior["signalId"] else None
                return WriteResult("duplicate", prior["signalId"], existing["revision"] if existing else None)

            version = candidate["strategy"]["version"]
            stale = (reservation["lastCandleClosedAt"] is not None and
                     observation["candleClosedAt"] < reservation["lastCandleClosedAt"])
            # Receipts may have expired. The durable scope boundary still rejects
            # the same accepted candle, while a new strategy may use that candle.
            stale = stale or (version == reservation['strategyVersion'] and
                             observation['candleClosedAt'] == reservation['lastCandleClosedAt'])
            stale = stale or (reservation.get("lastEndedAt") is not None and
                             candidate["entry"]["observedAt"] <= reservation["lastEndedAt"])
            if stale or version in reservation["retiredStrategyVersions"]:
                result = WriteResult("ignored_stale", reservation["activeSignalId"], None)
                self._receipt(candidate, key, result, session)
                return result
            require_fresh_analysis(candidate["timeframe"], observation["candleClosedAt"], candidate["publishedAt"])
            require(utc(candidate["publishedAt"]) <= now < utc(candidate["validUntil"]), "Candidate is not currently valid")
            active_id = reservation["activeSignalId"]
            active = self.signals.find_one({"_id": ObjectId(active_id)}, session=session) if active_id else None
            if active_id and (not active or active["contract"]["status"] != "open"):
                raise RuntimeError("Invalid active reservation; explicit repair required")
            if resolved_active is not None and (active is None or
                    active['contract']['signalId'] != resolved_active['signalId']):
                raise StaleRevision('Active lifecycle changed during evaluation')
            if active:
                contract = active["contract"]
                compatible = (contract["direction"] == candidate["direction"] and
                              contract["strategy"]["version"] == version)
                overdue = now >= utc(contract["validUntil"])
                if compatible and not overdue and resolved_active is None:
                    require(contract["evaluationVersion"] == candidate["evaluationVersion"], "Cannot silently switch evaluator")
                    updated = deepcopy(contract)
                    updated["latestObservation"] = observation
                    validate_contract(updated)
                    result = self.signals.update_one({"_id": active["_id"], "revision": active["revision"],
                        "contract.status": "open"}, {"$set": {"contract.latestObservation": observation},
                        "$inc": {"revision": 1}}, session=session)
                    if result.matched_count != 1:
                        raise StaleRevision("Refresh lost its revision")
                    saved = WriteResult("refreshed", active_id, active["revision"] + 1)
                elif defer_expired:
                    require(overdue and utc(candidate['entry']['observedAt']) >= utc(contract['validUntil']),
                            "Replacement must start after validity ends")
                    require(observation['candleClosedAt'] > contract['latestObservation']['candleClosedAt'],
                            "Deferred replacement needs a newer analysis candle")
                    self._apply_evaluation(active, expected_active_revision, resolved_active, session, now)
                    marker = dict(detachedAt=now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                                  replacementSignalId=candidate['signalId'])
                    self.signals.update_one({'_id': active['_id']}, {'$set': {'deferredOutcome': marker}}, session=session)
                    saved = self._insert(candidate, key, session)
                else:
                    if resolved_active is None:
                        raise ResolutionRequired("Resolve earlier history before replacement or expiry")
                    require(resolved_active["status"] in TERMINAL, "Replacement needs a terminal resolution")
                    require(resolved_active["endedAt"] <= candidate["entry"]["observedAt"], "Replacement predates resolution")
                    if resolved_active["status"] == "superseded":
                        require(not compatible, "Same direction/version cannot supersede itself")
                        require(resolved_active["outcome"]["supersededBySignalId"] == candidate["signalId"], "Replacement ID mismatch")
                        expected_reason = "strategy_changed" if contract["strategy"]["version"] != version else "direction_changed"
                        require(resolved_active["outcome"]["reason"] == expected_reason, "Replacement reason mismatch")
                    self._apply_evaluation(active, expected_active_revision, resolved_active, session, now)
                    saved = self._insert(candidate, key, session)
            else:
                if resolved_active is not None:
                    raise StaleRevision("Active reservation changed; reload before replacing")
                saved = self._insert(candidate, key, session)

            updates = {"activeSignalId": saved.signal_id, "lastCandleClosedAt": observation["candleClosedAt"], "strategyVersion": version}
            if resolved_active is not None and resolved_active["status"] in TERMINAL:
                updates["lastEndedAt"] = resolved_active["endedAt"]
            update = {"$set": updates}
            if reservation["strategyVersion"] is not None and reservation["strategyVersion"] != version:
                update["$addToSet"] = {"retiredStrategyVersions": reservation["strategyVersion"]}
            self.scopes.update_one({"_id": key}, update, session=session)
            self._receipt(candidate, key, saved, session)
            return saved
        return self._transaction(write)

    def _insert(self, candidate, key, session):
        self.signals.insert_one({"_id": ObjectId(candidate["signalId"]), "scopeKey": key,
                                 "revision": 1, "contract": candidate}, session=session)
        return WriteResult("created", candidate["signalId"], 1)

    def commit_evaluation(self, signal_id, expected_revision, updated, *, verification=None):
        """CAS commit of coverage and outcome together; evaluator belongs to A04."""
        updated = deepcopy(updated)
        validate_contract(updated)
        if verification is not None:
            import json
            require(updated['market'] == 'usdt_perpetual', 'Verification progress is Futures-only')
            require(isinstance(verification, dict) and set(verification) == {'reason', 'progress'} and
                    verification['reason'] in (None, 'awaiting_close', 'time_budget', 'request_budget',
                        'page_budget', 'provider_rate_limit', 'provider_timeout', 'provider_error',
                        'count_mismatch', 'missing_history', 'invalid_evidence', 'history_window') and
                    len(json.dumps(verification, allow_nan=False)) <= 4096, 'Invalid verification metadata')
            verification = deepcopy(verification)
        require(updated["signalId"] == signal_id, "Signal identity mismatch")
        # Supersession must create its replacement in the same transaction.
        require(updated["status"] != "superseded", "Use record_observation for atomic supersession")
        key = scope_key(updated)

        def write(session):
            reservation = self._lock_scope(key, session)
            current = self.signals.find_one({"_id": ObjectId(signal_id)}, session=session)
            if current is None:
                raise StaleRevision("Signal no longer exists")
            if current["contract"]["status"] == "open":
                if validate_deferred_outcome(current):
                    require(reservation['activeSignalId'] != signal_id and
                            utc(current['deferredOutcome']['detachedAt']) <= self.clock(),
                            'Invalid deferred reservation')
                else:
                    require(reservation["activeSignalId"] == signal_id, "Signal is not the active reservation")
            result = self._apply_evaluation(current, expected_revision, updated, session, self.clock(), verification)
            if updated["status"] in TERMINAL and reservation["activeSignalId"] == signal_id:
                self.scopes.update_one({"_id": key}, {"$set": {
                    "activeSignalId": None, "lastEndedAt": updated["endedAt"]}}, session=session)
            return result
        return self._transaction(write)
