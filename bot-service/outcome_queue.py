"""Fair bounded reconciliation for Spot and Futures, independent of BIST."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from itertools import islice, zip_longest

from contract_repository import StaleRevision, TerminalStateError
from outcome_evaluator import stamp
from signal_contract import utc
from work_budget import checkpoint, current_budget, DeadlineExceeded


def check_minute_outcomes(pipeline):
    # Preserve half the invocation allowance for discovery/reconciliation after it.
    with pipeline.history.phase():
        return _check_minute_outcomes(pipeline)


def _check_minute_outcomes(pipeline):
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
    sort = [('lastEvaluationAttemptAt', 1), ('_id', 1)]
    # Alternation guarantees both still-valid work and expired backlog get turns.
    # Either lane can borrow all remaining slots when the other lane is empty.
    old = pipeline.repo.signals.find({**due, 'contract.validUntil': {'$lte': as_of}}).sort(sort).limit(501)
    fresh = pipeline.repo.signals.find({**due, 'contract.validUntil': {'$gt': as_of}}).sort(sort).limit(501)
    documents = (doc for pair in zip_longest(fresh, old) for doc in pair if doc is not None)
    checked = pending = awaiting = submitted = 0
    reasons = Counter()
    exhausted = False
    budget = current_budget()
    requests_before = pipeline.history.requests

    def process(document):
        try:
            checkpoint()
            state = {}
            result = pipeline.resolve(document, verification=state)
            waiting = result['coverage']['status'] == 'awaiting_close'
            target = utc(stamp(min(pipeline.clock(), utc(document['contract']['validUntil']))))
            incomplete = not waiting and (result['coverage']['status'] == 'gap' or
                (result['status'] == 'open' and utc(result['coverage']['checkedThrough']) < target))
            # Raw-trade checkpoints are obsolete. Keep the contract prefix, remove
            # raw accumulators even when a later candle is still missing.
            kwargs = {'verification': {'reason': state.get('reason'), 'progress': None}} if pipeline.market != 'spot' else {}
            pipeline.repo.commit_evaluation(str(document['_id']), document['revision'], result, **kwargs)
            return 1, int(incomplete), int(waiting), False, state.get("reason")
        except (StaleRevision, TerminalStateError):
            return 0, 1, 0, False, "revision_conflict"
        except DeadlineExceeded:
            return 0, 1, 0, True, "time_budget"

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
                done, missing, waiting, timed_out, reason = job.result()
                if reason: reasons[reason] += 1
                checked += done
                pending += missing
                awaiting += waiting
                exhausted |= timed_out
            if exhausted:
                break
        if submitted == 500 and next(documents, None) is not None:
            pending += 1
    if exhausted:
        pending += 1
    delayed = None if exhausted else pipeline.count_delayed_outcomes()
    return {'status': 'partial' if pending or delayed or exhausted else 'ok',
            'checked': checked, 'pending': pending, 'awaiting_close': awaiting,
            'budget_exhausted': exhausted, 'delayed_over_24h': delayed,
            'candle_requests': pipeline.history.requests-requests_before,
            'waiting_reasons': dict(reasons),
            'method': 'closed-minute-ohlc-v1'}
