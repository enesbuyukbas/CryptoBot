"""Fair bounded reconciliation for Spot and Futures, independent of BIST."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from itertools import islice, zip_longest

MAX_RECORDS = 2000
WORKERS = 8

from contract_repository import StaleRevision, TerminalStateError
from outcome_evaluator import stamp
from signal_contract import utc
from work_budget import checkpoint, current_budget, DeadlineExceeded


def check_minute_outcomes(pipeline, *, followup=False):
    if not followup or pipeline.history.queue_as_of is None:
        pipeline.history.completed_signals.clear()
        pipeline.history.queue_as_of = stamp(pipeline.clock())
    # Keep a bounded allowance for discovery and the post-scan pass.
    with pipeline.history.phase(pipeline.history.max_requests if followup else None):
        return _check_minute_outcomes(pipeline, followup=followup)


def _check_minute_outcomes(pipeline, *, followup=False):
    as_of = stamp(pipeline.clock())
    due = {'contract.venue': 'binance', 'contract.market': pipeline.market,
           'contract.status': 'open', '$nor': [{
               'contract.coverage.status': 'complete',
               'contract.coverage.gaps': {'$size': 0},
               'contract.coverage.checkedThrough': {'$gte': as_of},
               'contract.validUntil': {'$gt': as_of}}, {
               'contract.coverage.status': 'awaiting_close',
               'contract.coverage.gaps': {'$size': 0},
               'contract.coverage.checkedThrough': {'$gte': stamp(pipeline.clock().replace(second=0,microsecond=0))}}]}
    if pipeline.history.completed_signals:
        due['$nor'].append({'_id': {'$in': list(pipeline.history.completed_signals)},
                            'contract.validUntil': {'$gt': as_of}})
    sort = [('lastEvaluationAttemptAt', 1), ('_id', 1)]
    new = []
    if followup:
        new = list(pipeline.repo.signals.find({**due,
            'contract.validUntil': {'$gt': as_of},
            'contract.publishedAt': {'$gte': pipeline.history.queue_as_of}}).sort(sort).limit(MAX_RECORDS + 1))
        if new:
            due['_id'] = {'$nin': [d['_id'] for d in new]}
    # Alternation guarantees both still-valid work and expired backlog get turns.
    # Either lane can borrow all remaining slots when the other lane is empty.
    old = list(pipeline.repo.signals.find({**due, 'contract.validUntil': {'$lte': as_of}}).sort(sort).limit(MAX_RECORDS + 1))
    fresh = list(pipeline.repo.signals.find({**due, 'contract.validUntil': {'$gt': as_of}}).sort(sort).limit(MAX_RECORDS + 1))
    documents = (doc for pair in zip_longest(fresh, old) for doc in pair if doc is not None)
    if new:
        documents = (doc for pair in zip_longest(new, documents) for doc in pair if doc is not None)
    candidates = len(old) + len(fresh) + len(new)
    checked = pending = awaiting = submitted = 0
    reasons = Counter()
    exhausted = False
    budget = current_budget()
    requests_before = pipeline.history.requests

    def process(document):
        try:
            checkpoint()
            state = {}
            # Existing work shares one closed-candle horizon across both passes.
            # Only signals created by this scan need the newer horizon.
            horizon = as_of if document['contract']['publishedAt'] >= pipeline.history.queue_as_of else pipeline.history.queue_as_of
            c = document['contract']
            coverage = c['coverage']
            if (not coverage['gaps'] and coverage['checkedThrough'] and
                    coverage['checkedThrough'] >= horizon and c['validUntil'] > horizon):
                pipeline.history.completed_signals.add(document['_id'])
                return 0, 0, 0, False, None
            # Another invocation may already have recorded a later gap. Respect
            # that prefix without ever asking the evaluator to move backwards.
            if coverage['gaps']:
                horizon = max(horizon, min(stamp(pipeline.clock()), coverage['gaps'][-1]['to']))
            result = pipeline.resolve(document, verification=state, as_of=horizon)
            waiting = result['coverage']['status'] == 'awaiting_close'
            target = utc(stamp(min(utc(horizon), utc(document['contract']['validUntil']))))
            incomplete = not waiting and (result['coverage']['status'] == 'gap' or
                (result['status'] == 'open' and utc(result['coverage']['checkedThrough']) < target))
            # Raw-trade checkpoints are obsolete. Keep the contract prefix, remove
            # raw accumulators even when a later candle is still missing.
            kwargs = {'verification': {'reason': state.get('reason'), 'progress': None}} if pipeline.market != 'spot' else {}
            pipeline.repo.commit_evaluation(str(document['_id']), document['revision'], result, **kwargs)
            if not incomplete:
                pipeline.history.completed_signals.add(document['_id'])
            return 1, int(incomplete), int(waiting), False, state.get("reason")
        except (StaleRevision, TerminalStateError):
            return 0, 1, 0, False, "revision_conflict"
        except DeadlineExceeded:
            return 0, 1, 0, True, "time_budget"

    with ThreadPoolExecutor(max_workers=WORKERS) as workers:
        while submitted < min(MAX_RECORDS, candidates):
            if budget and budget.remaining() <= 6:
                exhausted = True
                break
            if pipeline.history.requests >= pipeline.history._phase_limit:
                reasons['request_budget'] += candidates - submitted
                break
            batch = list(islice(documents, min(WORKERS, MAX_RECORDS-submitted)))
            if not batch:
                break
            submitted += len(batch)
            jobs = [workers.submit(copy_context().run, process, doc) for doc in batch]
            for job in jobs:
                done, missing, waiting, timed_out, reason = job.result()
                if reason: reasons[reason] += 1
                checked += done
                pending += missing
                awaiting += waiting
                exhausted |= timed_out
            if exhausted:
                break
    deferred = candidates - submitted
    pending += deferred
    if exhausted:
        reasons["time_budget"] += deferred
    delayed = None if exhausted else pipeline.count_delayed_outcomes()
    return {'status': 'partial' if pending or delayed or exhausted else 'ok',
            'checked': checked, 'pending': pending, 'awaiting_close': awaiting,
            'deferred': deferred, 'candidates_truncated': max(len(old), len(fresh), len(new)) > MAX_RECORDS,
            'budget_exhausted': exhausted, 'delayed_over_24h': delayed,
            'candle_requests': pipeline.history.requests-requests_before,
            'waiting_reasons': dict(reasons),
            'method': 'closed-minute-ohlc-v1'}
