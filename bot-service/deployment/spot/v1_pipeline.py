"""Spot-only deployment compatibility pipeline.

Keep the legacy Spot analysis/runtime boundary while sharing bounded
closed-minute reconciliation with the current Spot/Futures pipeline.
"""
from datetime import datetime, timedelta, timezone
import re
from contract_candidate import build_candidate, strategy_definition
from contract_repository import ContractRepository, StaleRevision
from minute_history import MinuteHistoryProvider
from outcome_queue import check_minute_outcomes
from outcome_evaluator import evaluate, stamp
from signal_contract import require, utc, TERMINAL, require_fresh_analysis
from runtime_schema import validate_retention_indexes
from work_budget import checkpoint, current_budget, WorkBudget


class V1Pipeline:
    def __init__(self, database, get_json, revision, *, clock=None):
        require(isinstance(revision, str) and re.fullmatch('[a-f0-9]{40}', revision),
                'SIGNAL_IMPLEMENTATION_REVISION must identify the deployed source commit')
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.repo = ContractRepository(database, clock=self.clock)
        self.market = "spot"
        self.history = MinuteHistoryProvider(get_json, clock=self.clock)
        self.get_json = get_json
        self.strategy = strategy_definition(revision)

    def initialize(self):
        self.history.clear_cache()
        validate_retention_indexes(self.repo.db)
        self.repo.initialize()
        self.repo.signals.create_index([('contract.status', 1), ('contract.timeframe', 1),
            ('contract.endedAt', -1), ('_id', -1)], name='v1_history')
        self.repo.signals.create_index([('contract.status', 1), ('contract.timeframe', 1),
            ('contract.validUntil', 1)], name='v1_active_validity')
        self.repo.signals.create_index([('contract.status', 1), ('lastEvaluationAttemptAt', 1), ('_id', 1)], name='v1_evaluation_queue')

    def resolve(self, document, *, replacement=None, verification=None, as_of=None):
        contract = document['contract']
        require(contract.get('venue') == 'binance' and contract.get('market') == 'spot',
                'Spot pipeline cannot process another market')
        if replacement is not None:
            require(replacement.get('venue') == 'binance' and replacement.get('market') == 'spot',
                    'Spot replacement cannot use another market')
        cursor = utc(contract['coverage']['checkedThrough'] or contract['entry']['observedAt'])
        now = min(self.clock(), utc(as_of)) if as_of else self.clock()
        through = min(now, utc(contract['validUntil']), cursor + timedelta(minutes=500))
        if replacement:
            through = min(through, utc(replacement['entry']['observedAt']))
        # Known gaps can span a previous larger window. Never shorten that retry.
        if contract['coverage']['gaps']:
            through = max(through, utc(contract['coverage']['gaps'][-1]['to']))
        parent = current_budget()
        if parent:
            parent.check(1)
        evidence = parent.child(min(5, parent.remaining() - 1)) if parent else WorkBudget(5)
        with evidence.activate():
            history = self.history.load(contract, through=stamp(through), allow_partial_on_deadline=True, as_of=stamp(now))
        if verification is not None:
            verification.update(reason=history.failure_reason, progress=None)
        return evaluate(contract, history, through=stamp(through), evaluated_at=stamp(now), replacement=replacement)

    def check_outcomes(self, *, followup=False):
        return (check_minute_outcomes(self, followup=True) if followup
                else check_minute_outcomes(self))

    def count_delayed_outcomes(self):
        """Count all unresolved old intervals, including rows beyond this run's queue limit.

        Signal age alone is not a delay: a healthy daily signal may remain open
        for two weeks. Measure the unverified prefix or overdue finalization.
        """
        now = self.clock()
        cutoff = now - timedelta(hours=24)
        cursor = {'$toDate': {'$ifNull': ['$contract.coverage.checkedThrough', '$contract.entry.observedAt']}}
        expiry = {'$toDate': '$contract.validUntil'}
        return self.repo.signals.count_documents({'contract.venue': 'binance', 'contract.market': 'spot', 'contract.status': 'open', '$expr': {'$or': [
            {'$lt': [expiry, cutoff]},
            {'$and': [{'$lt': [cursor, cutoff]}, {'$lt': [cursor, {'$min': [expiry, now]}]}]}
        ]}})

    def save_analysis(self, analysis, frame):
        analyzed_at = stamp(self.clock())
        require_fresh_analysis(analysis['timeframe'], stamp(analysis['opened_at']), analyzed_at)
        quote = self.get_json('/api/v3/ticker/price', {'symbol': analysis['symbol']})
        require(quote.get('symbol') == analysis['symbol'], 'Quote symbol mismatch')
        quote_at = stamp(self.clock())
        candidate = build_candidate(analysis, frame.iloc[-1], self.strategy, analyzed_at=analyzed_at,
            quote_price=float(quote['price']), quote_at=quote_at, published_at=stamp(self.clock()))
        for _ in range(3):
            checkpoint()
            active = self.repo.get_active(candidate)
            resolution = None
            defer_expired = False
            if active:
                c = active['contract']
                incompatible = c['direction'] != candidate['direction'] or c['strategy']['version'] != candidate['strategy']['version']
                if incompatible or self.clock() >= utc(c['validUntil']):
                    resolution = self.resolve(active, replacement=candidate if incompatible else None)
                    if resolution['status'] not in TERMINAL:
                        defer_expired = (self.clock() >= utc(c['validUntil']) and
                            candidate['latestObservation']['candleClosedAt'] > c['latestObservation']['candleClosedAt'])
                        if not defer_expired:
                            self.repo.commit_evaluation(str(active['_id']), active['revision'], resolution)
                            return 'history_pending'
            try:
                self.repo.record_observation(candidate, resolved_active=resolution,
                    expected_active_revision=active['revision'] if resolution else None, defer_expired=defer_expired)
                return 'signal'
            except StaleRevision:
                continue
        return 'persistence_error'


def configured_pipeline():
    import os
    from config import SPOT_URL, REQUEST_TIMEOUT, MAX_RETRIES, RETRY_DELAY
    from repository import get_db
    from http_client import get
    def get_json(path, params):
        response = get(SPOT_URL + path, params=params, timeout=REQUEST_TIMEOUT,
                       attempts=MAX_RETRIES, retry_delay=RETRY_DELAY)
        return response.json()
    revision = os.environ.get('SIGNAL_IMPLEMENTATION_REVISION', '')
    require(re.fullmatch('[a-f0-9]{40}', revision), 'Deployment revision is required before connection')
    return V1Pipeline(get_db(), get_json, revision)
