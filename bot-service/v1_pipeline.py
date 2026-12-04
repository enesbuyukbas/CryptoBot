"""Explicitly activated v1 workflow; no connection or startup work on import."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from itertools import islice
from collections import Counter
import re
from contract_candidate import build_candidate, strategy_definition
from contract_repository import ContractRepository, StaleRevision, TerminalStateError
from history_provider import BinanceHistoryProvider
from futures_evidence import FuturesEvidence
from outcome_evaluator import evaluate, stamp
from signal_contract import require, utc, TERMINAL, require_fresh_analysis
from runtime_schema import validate_retention_indexes
from work_budget import checkpoint, current_budget, WorkBudget, DeadlineExceeded
from market_contract import SPOT, require_binance_market


class V1Pipeline:
    def __init__(self, database, get_json, revision, *, clock=None, market=SPOT):
        self.market = require_binance_market(market)
        require(isinstance(revision, str) and re.fullmatch('[a-f0-9]{40}', revision),
                'SIGNAL_IMPLEMENTATION_REVISION must identify the deployed source commit')
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.repo = ContractRepository(database, clock=self.clock)
        provider = BinanceHistoryProvider if market == SPOT else FuturesEvidence
        self.history = provider(get_json, market=market, clock=self.clock)
        self.get_json = get_json
        self.strategy = strategy_definition(revision, market=market)

    def initialize(self):
        self.history.clear_cache()
        validate_retention_indexes(self.repo.db)
        self.repo.initialize()
        self.repo.signals.create_index([('contract.status', 1), ('contract.timeframe', 1),
            ('contract.endedAt', -1), ('_id', -1)], name='v1_history')
        self.repo.signals.create_index([('contract.status', 1), ('contract.timeframe', 1),
            ('contract.validUntil', 1)], name='v1_active_validity')
        self.repo.signals.create_index([('contract.status', 1), ('lastEvaluationAttemptAt', 1), ('_id', 1)], name='v1_evaluation_queue')

    def resolve(self, document, *, replacement=None, verification=None, tracking_lane=None):
        contract = document['contract']
        require(contract['venue'] == 'binance' and contract['market'] == self.market, 'Pipeline market mismatch')
        if replacement is not None:
            require(replacement['venue'] == 'binance' and replacement['market'] == self.market, 'Replacement market mismatch')
        cursor = utc(contract['coverage']['checkedThrough'] or contract['entry']['observedAt'])
        now = self.clock()
        through = min(now, utc(contract['validUntil']), cursor + timedelta(minutes=500))
        if replacement:
            through = min(through, utc(replacement['entry']['observedAt']))
        # Known gaps can span a previous larger window. Never shorten that retry.
        if contract['coverage']['gaps']:
            through = max(through, utc(contract['coverage']['gaps'][-1]['to']))
        parent = current_budget()
        # Leave time to persist the verified prefix and rotate the queue.
        if parent:
            parent.check(1)
        evidence_budget = (parent.child(min(5, parent.remaining() - 1))
                           if parent else WorkBudget(5))
        with evidence_budget.activate():
            if verification is not None and self.market != SPOT:
                history, state = self.history.load_resumable(contract, through=stamp(through),
                    saved=document.get('outcomeVerification'), lane=tracking_lane)
                verification.update(state)
            else:
                history = self.history.load(contract, through=stamp(through), allow_partial_on_deadline=True)
        return evaluate(contract, history, through=stamp(through), evaluated_at=stamp(now), replacement=replacement)

    def _check_futures_outcomes(self):
        # At most four requests in flight. Each worker inherits the invocation
        # deadline/provider cooldown and retains its own five-second evidence cap.
        due = {'contract.venue': 'binance', 'contract.market': self.market, 'contract.status': 'open'}
        # Rotate started reconciliations within their reserved lane. A busy minute
        # must not indefinitely block other already-started records.
        resumable = list(self.repo.signals.find({**due,
            'outcomeVerification.progress.key': {'$exists': True}}).sort([
            ('lastEvaluationAttemptAt', 1), ('_id', 1)]).limit(5))
        resumable = [d for d in resumable if d.get('outcomeVerification', {}).get('progress')]
        self.history.reserve_tracking_weight(bool(resumable))
        # Still-valid signals retain their fresh share even after their first
        # raw checkpoint. Only overdue started work waits in the priority FIFO.
        documents = iter(self.repo.signals.find({**due, '$or': [
            {'outcomeVerification.progress.key': {'$exists': False}},
            {'contract.validUntil': {'$gt': stamp(self.clock())}}]}).sort([
            ('lastEvaluationAttemptAt', 1), ('_id', 1)]).limit(501))
        checked = pending = awaiting_close = 0
        # Like the 501st ordinary row, the fifth resume row is bounded lookahead.
        deferred_resumptions = {str(d['_id']) for d in resumable}
        resumable = resumable[:4]
        waiting_reasons = Counter()
        exhausted = False
        budget = current_budget()
        def process(document, lane='fresh'):
            try:
                checkpoint()
                target = utc(stamp(min(self.clock(), utc(document['contract']['validUntil']))))
                verification = {}
                result = self.resolve(document, verification=verification, tracking_lane=lane)
                waiting = result['coverage']['status'] == 'awaiting_close'
                incomplete = not waiting and (result['coverage']['status'] == 'gap' or
                    (result['status'] == 'open' and utc(result['coverage']['checkedThrough']) < target))
                if incomplete and verification and not verification.get('reason'):
                    verification['reason'] = 'history_window'
                # A denied attempt did no work. Keep its queue age so successful
                # consumers move behind it next run instead of renewing its wait.
                quota_unchanged = (verification.get('reason') == 'request_budget' and
                    verification == document.get('outcomeVerification') and
                    result['status'] == 'open' and
                    result['coverage']['checkedThrough'] == document['contract']['coverage']['checkedThrough'])
                if quota_unchanged:
                    return 1, int(incomplete), int(waiting), False, 'request_budget'
                self.repo.commit_evaluation(str(document['_id']), document['revision'], result,
                    verification=verification or None)
                return 1, int(incomplete), int(waiting), False, verification.get('reason') if incomplete else None
            except StaleRevision:
                return 0, 1, 0, False, 'revision_conflict'
            except DeadlineExceeded:
                return 0, 1, 0, True, 'time_budget'
        with ThreadPoolExecutor(max_workers=4) as workers:
            submitted = 0
            visited = set()
            # Sequential priority prevents four workers from each retaining a
            # fraction of the same small raw-page allowance. At most 4 * 5s,
            # and no more than one third of the remaining outcome phase.
            priority_budget = (budget.child(min(20, max(0, budget.remaining()/3)))
                               if budget else WorkBudget(20))
            for document in resumable:
                if priority_budget.remaining() <= 1:
                    break
                with priority_budget.activate():
                    done, missing, waiting, timed_out, reason = process(document, 'resume')
                visited.add(str(document['_id']))
                submitted += 1
                checked += done; pending += missing; awaiting_close += waiting
                if reason:
                    waiting_reasons[reason] += 1
                # A priority-lane timeout must not stop the fresh lane.
                if timed_out:
                    break
            self.history.release_resume_weight()
            documents = (d for d in documents if str(d['_id']) not in visited)
            while submitted < 500:
                if budget and budget.remaining() <= 1:
                    exhausted = True
                    break
                batch = list(islice(documents, min(4, 500-submitted)))
                if not batch:
                    break
                submitted += len(batch)
                visited.update(str(d['_id']) for d in batch)
                futures = [workers.submit(copy_context().run, process, doc) for doc in batch]
                # Drain every started task, including its persistence result,
                # before leaving the phase or reporting a deadline.
                for future in futures:
                    done, missing, waiting, timed_out, reason = future.result()
                    checked += done; pending += missing; awaiting_close += waiting
                    exhausted |= timed_out
                    if reason:
                        waiting_reasons[reason] += 1
                if exhausted:
                    break
            if submitted == 500 and next(documents, None) is not None:
                pending += 1
            pending += len(deferred_resumptions - visited)
        if exhausted:
            pending += 1
        delayed = None if exhausted else self.count_delayed_outcomes()
        return {'status': 'partial' if pending or delayed or exhausted else 'ok',
                'checked': checked, 'pending': pending, 'awaiting_close': awaiting_close,
                'budget_exhausted': exhausted, 'delayed_over_24h': delayed,
                'waiting_reasons': dict(waiting_reasons),
                'method': 'chronological-intervals-v1'}

    def check_outcomes(self):
        if self.market != SPOT:
            return self._check_futures_outcomes()
        as_of = stamp(self.clock())
        due = {'contract.venue': 'binance', 'contract.market': SPOT, 'contract.status': 'open', '$nor': [{
            'contract.coverage.status': 'complete', 'contract.coverage.gaps': {'$size': 0},
            'contract.coverage.checkedThrough': {'$gte': as_of}, 'contract.validUntil': {'$gt': as_of}}]}
        documents = iter(self.repo.signals.find(due).sort([
            ('lastEvaluationAttemptAt', 1), ('_id', 1)]).limit(501))
        checked = pending = submitted = 0
        exhausted = False
        budget = current_budget()

        def process(document):
            try:
                checkpoint()
                target = utc(stamp(min(self.clock(), utc(document['contract']['validUntil']))))
                result = self.resolve(document)
                self.repo.commit_evaluation(str(document['_id']), document['revision'], result)
                incomplete = result['coverage']['status'] == 'gap' or (
                    result['status'] == 'open' and utc(result['coverage']['checkedThrough']) < target)
                return 1, int(incomplete), False
            except (StaleRevision, TerminalStateError):
                return 0, 1, False
            except DeadlineExceeded:
                return 0, 1, True

        with ThreadPoolExecutor(max_workers=4) as workers:
            while submitted < 500:
                if budget and budget.remaining() <= 1:
                    exhausted = True
                    break
                batch = list(islice(documents, min(4, 500-submitted)))
                if not batch:
                    break
                submitted += len(batch)
                jobs = [workers.submit(copy_context().run, process, doc) for doc in batch]
                for job in jobs:
                    done, missing, timed_out = job.result()
                    checked += done
                    pending += missing
                    exhausted |= timed_out
                if exhausted:
                    break
            if submitted == 500 and next(documents, None) is not None:
                pending += 1
        if exhausted:
            pending += 1
        delayed = None if exhausted else self.count_delayed_outcomes()
        return {'status': 'partial' if pending or delayed or exhausted else 'ok',
                'checked': checked, 'pending': pending, 'awaiting_close': 0,
                'budget_exhausted': exhausted, 'delayed_over_24h': delayed,
                'method': 'chronological-intervals-v1'}

    def count_delayed_outcomes(self):
        """Count all unresolved old intervals, including rows beyond this run's queue limit.

        Signal age alone is not a delay: a healthy daily signal may remain open
        for two weeks. Measure the unverified prefix or overdue finalization.
        """
        now = self.clock()
        cutoff = now - timedelta(hours=24)
        cursor = {'$toDate': {'$ifNull': ['$contract.coverage.checkedThrough', '$contract.entry.observedAt']}}
        expiry = {'$toDate': '$contract.validUntil'}
        return self.repo.signals.count_documents({'contract.venue': 'binance', 'contract.market': self.market, 'contract.status': 'open', '$expr': {'$or': [
            {'$lt': [expiry, cutoff]},
            {'$and': [{'$lt': [cursor, cutoff]}, {'$lt': [cursor, {'$min': [expiry, now]}]}]}
        ]}})

    def save_analysis(self, analysis, frame):
        analyzed_at = stamp(self.clock())
        require_fresh_analysis(analysis['timeframe'], stamp(analysis['opened_at']), analyzed_at)
        quote_path = '/api/v3/ticker/price' if self.market == SPOT else '/fapi/v2/ticker/price'
        quote = self.get_json(quote_path, {'symbol': analysis['symbol']})
        require(quote.get('symbol') == analysis['symbol'], 'Quote symbol mismatch')
        quote_at = stamp(self.clock())
        candidate = build_candidate(analysis, frame.iloc[-1], self.strategy, analyzed_at=analyzed_at,
            quote_price=float(quote['price']), quote_at=quote_at, published_at=stamp(self.clock()), market=self.market)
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


def configured_pipeline(*, market=SPOT):
    require_binance_market(market)
    import os
    from config import SPOT_URL, FUTURES_URL, REQUEST_TIMEOUT, MAX_RETRIES, RETRY_DELAY
    from repository import get_db
    from http_client import get
    def get_json(path, params):
        base_url = SPOT_URL if market == SPOT else FUTURES_URL
        headers = None
        if market != SPOT and path == '/fapi/v1/historicalTrades':
            from config import BINANCE_API_KEY
            require(bool(BINANCE_API_KEY), 'Historical Futures trade verification needs an API key')
            headers = {'X-MBX-APIKEY': BINANCE_API_KEY}
        response = get(base_url + path, params=params, timeout=REQUEST_TIMEOUT,
                       attempts=MAX_RETRIES, retry_delay=RETRY_DELAY,
                       **({'headers': headers} if headers else {}))
        return response.json()
    revision = os.environ.get('SIGNAL_IMPLEMENTATION_REVISION', '')
    require(re.fullmatch('[a-f0-9]{40}', revision), 'Deployment revision is required before connection')
    return V1Pipeline(get_db(), get_json, revision, market=market)
