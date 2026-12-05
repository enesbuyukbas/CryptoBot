"""Shared CLI/Lambda lifecycle. No connection or execution on import."""
import os
import json
from datetime import datetime, timezone
import logging
from uuid import uuid4

import pymongo
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from config import TIMEFRAMES
from jobs import check_signal_outcomes, run_job_for_all_timeframes
from repository import init_indexes, get_db
from work_budget import WorkBudget, DeadlineExceeded
from market_contract import SPOT, run_slot, require_market, require_binance_market

logger = logging.getLogger(__name__)
# Lambda already configures a root handler; basicConfig alone may leave INFO hidden.
logger.setLevel(logging.INFO)
# Leave ten seconds below the deployed Futures 300-second Lambda ceiling.
# The handler still clips this to the actual remaining invocation time.
DEFAULT_RUN_SECONDS = 290
FINALIZE_RESERVE_SECONDS = 5


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def persist_run(report):
    """Keep per-timeframe last success monotonic across overlapping runs."""
    market = require_market(report.get('market', SPOT))
    slot = run_slot(market, report.get('timeframe', 'all'))
    state_slots = {tf: run_slot(market, tf) for tf in report['timeframes']}
    db = get_db()
    def write(session):
        # Five fixed slots per market: all, 15m, 1h, 4h, 1d. Late completion
        # of an older invocation must not replace a newer attempt's summary.
        summary = {**report, 'market': market, '_id': slot}
        newer = {'$gte': [
            {'$literal': [report['started_at'], report['run_id']]},
            [{'$ifNull': ['$started_at', '']}, {'$ifNull': ['$run_id', '']}]]}
        db.bot_runs.update_one({'_id': slot}, [{'$replaceWith': {
            '$cond': [newer, {'$literal': summary}, '$$ROOT']}}], upsert=True, session=session)
        for timeframe, stats in report['timeframes'].items():
            update = {'$max': {'last_attempt_at': report['started_at']}}
            if stats.get('status') == 'ok' and report['outcomes'].get('status') == 'ok':
                update['$max']['last_successful_scan_at'] = report['finished_at']
                if stats.get('oldest_candle_closed_at'):
                    update['$max']['data_complete_through'] = stats['oldest_candle_closed_at']
            db.bot_scan_state.update_one({'_id': state_slots[timeframe]}, update, upsert=True, session=session)
    for attempt in range(3):
        try:
            with db.client.start_session() as session:
                session.with_transaction(write, read_concern=ReadConcern('snapshot'), write_concern=WriteConcern('majority'))
            return
        except DuplicateKeyError:
            if attempt == 2:
                raise


def execute_run(timeframe, *, seconds=DEFAULT_RUN_SECONDS, show_top=None, mode=None, pipeline=None, market=SPOT):
    try:
        require_binance_market(market)
    except ValueError:
        return {'status': 'error', 'reason': 'invalid_market'}
    mode = mode or os.environ.get('SIGNAL_PIPELINE_MODE', 'disabled')
    if mode not in ('legacy', 'v1'):
        return {'status': 'error', 'reason': 'pipeline_disabled'}
    if market != SPOT and mode != 'v1':
        return {'status': 'error', 'reason': 'futures_requires_v1'}
    if not isinstance(timeframe, str) or timeframe not in (*TIMEFRAMES, 'all'):
        return {'status': 'error', 'reason': 'invalid_timeframe'}
    if pipeline is not None and getattr(pipeline, 'market', SPOT) != market:
        raise ValueError('Pipeline market mismatch')
    options = {} if market == SPOT else {'market': market}
    if mode == 'v1' and pipeline is None:
        from v1_pipeline import configured_pipeline
        pipeline = configured_pipeline(**options)
    if mode == 'legacy' and pipeline is not None:
        raise ValueError('Legacy mode cannot accept a v1 pipeline')
    report = dict(run_id=uuid4().hex, market=market, timeframe=timeframe, started_at=utc_now(),
                  outcomes={'status': 'not_run'}, timeframes={}, status='error')
    budget = WorkBudget(max(0, seconds - FINALIZE_RESERVE_SECONDS))
    started = budget.clock()
    try:
        with budget.activate():
            pipeline.initialize() if pipeline else init_indexes()
            try:
                if pipeline:
                    # Reserve most of the invocation for new analysis. A backlog
                    # of expensive trade reconciliation must not starve scans.
                    with budget.child(min(60, budget.remaining() / 3)).activate():
                        report['outcomes'] = pipeline.check_outcomes()
                else:
                    report['outcomes'] = pipeline.check_outcomes() if pipeline else check_signal_outcomes()
            except DeadlineExceeded:
                report['outcomes'] = {'status': 'partial', 'reason': 'outcome_budget', 'budget_exhausted': True}
            except Exception as exc:
                report['outcomes'] = {'status': 'error', 'reason': type(exc).__name__}
            selected = TIMEFRAMES if timeframe == 'all' else [timeframe]
            report['timeframes'] = (run_job_for_all_timeframes(selected, budget=budget, writer=pipeline.save_analysis, **options)
                                    if pipeline else run_job_for_all_timeframes(selected, budget=budget))
            # Discovery has already completed. Spend only spare invocation time
            # on the rotating verification queue; never borrow from the next scan
            # or reset evidence/quota caches between the two passes.
            first = report['outcomes']
            if pipeline and budget.remaining() > 10:
                try:
                    with budget.child(budget.remaining() - 2).activate():
                        followup = pipeline.check_outcomes(followup=True)
                    report['outcomes'] = {**followup,
                        'checked': first.get('checked', 0) + followup.get('checked', 0),
                        'passes': 2, 'initial_pending': first.get('pending'),
                        'initial_budget_exhausted': first.get('budget_exhausted', False)}
                    if 'candle_requests' in first:
                        report['outcomes']['candle_requests'] = (
                            first['candle_requests'] + followup.get('candle_requests', 0))
                except DeadlineExceeded:
                    first['followup_reason'] = 'time_budget'
                except Exception as exc:
                    first['followup_reason'] = type(exc).__name__
            scans = list(report['timeframes'].values())
            all_ok = scans and all(s.get('status') == 'ok' for s in scans)
            some_ok = any(s.get('successful', 0) > 0 for s in scans)
            report['status'] = ('ok' if all_ok and report['outcomes'].get('status') == 'ok'
                                else 'partial' if some_ok else 'error')
            if pipeline is None and show_top is not None and budget.remaining() > 1:
                show_top()
    except DeadlineExceeded:
        report['reason'] = 'deadline'
        report['status'] = 'partial' if report['status'] == 'ok' else report['status']
    except Exception as exc:
        report['reason'] = type(exc).__name__
        report['status'] = 'partial' if report['status'] == 'ok' else report['status']
    report['finished_at'] = utc_now()
    report['duration_seconds'] = round(budget.clock() - started, 3)
    # Separate small finalization budget, reserved from the invocation limit.
    # Do not claim persisted telemetry if the DB is unavailable.
    try:
        remaining = max(0, seconds - (budget.clock() - started))
        if remaining <= 0:
            raise DeadlineExceeded()
        with pymongo.timeout(min(FINALIZE_RESERVE_SECONDS, remaining)):
            persist_run(report)
        report['telemetry_persisted'] = True
    except Exception as exc:
        report['telemetry_persisted'] = False
        report['telemetry_error'] = type(exc).__name__
        if report['status'] == 'ok':
            report['status'] = 'partial'
    logger.info('Run summary: %s', json.dumps(report, separators=(',', ':')))
    return report
