from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a07_no_database'}):
    import jobs
    import main
    import repository
    import runner
from http_client import get, UpstreamError, retry_after
from work_budget import WorkBudget, DeadlineExceeded, checkpoint


def response(code, retry=None):
    return Mock(status_code=code, headers={'Retry-After': retry} if retry else {},
                raise_for_status=Mock(), json=Mock(return_value={}))


@patch.dict(os.environ, {'SIGNAL_PIPELINE_MODE': 'legacy'})
class HttpBudgetTests(unittest.TestCase):
    def setUp(self):
        self.clock = [0.]
        self.sleeps = []
        def sleep(seconds):
            self.sleeps.append(seconds)
            self.clock[0] += seconds
        self.budget = WorkBudget(20, clock=lambda: self.clock[0], sleep=sleep)

    def test_retry_after_is_respected_and_timeout_fits_budget(self):
        with self.budget.activate(), patch('http_client.requests.get', side_effect=[response(429, '7'), response(200)]) as call:
            get('https://unit.invalid', timeout=10)
        self.assertEqual(self.sleeps, [7])
        self.assertEqual(call.call_count, 2)
        self.assertLessEqual(sum(call.call_args.kwargs['timeout']), 13)

    def test_retry_after_larger_than_remaining_stops_without_retry(self):
        with self.budget.activate(), patch('http_client.requests.get', return_value=response(418, '60')) as call:
            with self.assertRaises(DeadlineExceeded):
                get('https://unit.invalid')
        self.assertEqual(call.call_count, 1)
        self.assertEqual(self.sleeps, [])

    def test_provider_cooldown_is_shared_between_requests(self):
        with self.budget.activate(), patch('http_client.requests.get', side_effect=[response(429, '4'), response(200)]):
            with self.assertRaises(UpstreamError):
                get('https://unit.invalid', attempts=1)
            get('https://unit.invalid/next')
        self.assertEqual(self.sleeps, [4])

    def test_network_and_5xx_retry_but_regular_4xx_does_not(self):
        with self.budget.activate(), patch('http_client.requests.get', side_effect=[requests.Timeout(), response(503), response(200)]) as call:
            get('https://unit.invalid')
        self.assertEqual(call.call_count, 3)
        self.assertEqual(self.sleeps, [2, 4])
        with self.budget.activate(), patch('http_client.requests.get', return_value=response(400)) as call:
            with self.assertRaises(UpstreamError):
                get('https://unit.invalid')
            self.assertEqual(call.call_count, 1)

    def test_expired_budget_never_starts_http(self):
        self.clock[0] = 21
        with patch('http_client.requests.get') as call:
            with self.assertRaises(DeadlineExceeded), self.budget.activate():
                get('https://unit.invalid')
            call.assert_not_called()
        self.assertEqual(retry_after('NaN', 2), 2)
        self.assertEqual(retry_after('bad', 2), 2)

    def test_network_timeout_keeps_safe_machine_readable_reason(self):
        with self.budget.activate(), patch('http_client.requests.get', side_effect=requests.Timeout('secret-url')):
            with self.assertRaises(UpstreamError) as caught:
                get('https://unit.invalid', attempts=1)
        self.assertEqual(caught.exception.reason, 'provider_timeout')
        self.assertNotIn('secret', str(caught.exception))


@patch.dict(os.environ, {'SIGNAL_PIPELINE_MODE': 'legacy'})
class WorkflowTests(unittest.TestCase):
    def test_history_gap_is_distinct_and_never_calculates_or_writes(self):
        from binance_client import HistoryGapError
        with patch.object(jobs, 'get_spot_symbols', return_value=['GAPUSDT']), patch.object(
                jobs, 'fetch_klines', side_effect=HistoryGapError('missing_closed_candles count=56')), patch.object(
                jobs, 'add_indicators') as calculate, patch.object(jobs, 'save_signal_if_new') as save:
            stats = jobs.run_job_for_timeframe('15m')
        self.assertEqual(stats['counts'], {'history_gap': 1})
        self.assertEqual(stats['successful'], 0)
        self.assertEqual(stats['status'], 'error')
        calculate.assert_not_called()
        save.assert_not_called()

    def test_summary_reaches_existing_lambda_root_handler_at_warning_root_level(self):
        import io, json, logging
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            scans = {'15m': {'status': 'partial', 'successful': 2,
                            'counts': {'no_signal': 2, 'history_gap': 1, 'insufficient_history': 1}}}
            with patch.object(root, 'level', logging.WARNING), patch.object(runner, 'init_indexes'), patch.object(
                    runner, 'check_signal_outcomes', return_value={'status': 'ok'}), patch.object(
                    runner, 'run_job_for_all_timeframes', return_value=scans), patch.object(runner, 'persist_run'):
                report = runner.execute_run('15m')
            lines = [line for line in stream.getvalue().splitlines() if line.startswith('Run summary: ')]
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0].split('Run summary: ', 1)[1]), report)
            self.assertTrue(report['telemetry_persisted'])
            self.assertEqual(report['status'], 'partial')
        finally:
            root.removeHandler(handler)
            handler.close()

    def test_ten_failed_fetches_cannot_be_successful_scan(self):
        with patch.object(jobs, 'get_spot_symbols', return_value=[f'S{i}' for i in range(10)]), patch.object(
                jobs, 'fetch_klines', return_value=None):
            stats = jobs.run_job_for_timeframe('1h')
        self.assertEqual(stats['status'], 'error')
        self.assertEqual(stats['successful'], 0)
        self.assertEqual(stats['counts']['upstream_error'], 10)

    def test_insufficient_history_calculation_and_persistence_are_distinct(self):
        full = pd.DataFrame({'close_time': [pd.Timestamp('2026-01-01', tz='UTC')] * 2000})
        with patch.object(jobs, 'fetch_klines', return_value=full.iloc[:10]):
            self.assertEqual(jobs.process_single_symbol('S', '1h').status, 'insufficient_history')
        with patch.object(jobs, 'fetch_klines', return_value=full), patch.object(jobs, 'add_indicators', return_value=None):
            self.assertEqual(jobs.process_single_symbol('S', '1h').status, 'calculation_error')
        with patch.object(jobs, 'fetch_klines', return_value=full), patch.object(jobs, 'add_indicators', return_value=full), patch.object(
                jobs, 'generate_signal', return_value={'symbol': 'S'}), patch.object(jobs, 'save_signal_if_new', return_value=False):
            self.assertEqual(jobs.process_single_symbol('S', '1h').status, 'persistence_error')

    def test_invalid_calculated_fields_are_not_reported_as_no_signal(self):
        full = pd.DataFrame({'close_time': [pd.Timestamp('2026-01-01', tz='UTC')] * 2000})
        with patch.object(jobs, 'fetch_klines', return_value=full), patch.object(jobs, 'add_indicators', return_value=full):
            self.assertEqual(jobs.process_single_symbol('S', '1h').status, 'calculation_error')

    def test_expiry_after_fetch_prevents_calculation_and_save(self):
        budget = WorkBudget(20)
        def fetch(*args, **kwargs):
            budget.cancelled.set()
            return pd.DataFrame({'x': range(2000)})
        with budget.activate(), patch.object(jobs, 'fetch_klines', side_effect=fetch), patch.object(
                jobs, 'add_indicators') as calculate, patch.object(jobs, 'save_signal_if_new') as save:
            self.assertEqual(jobs.process_single_symbol('S', '1h').status, 'deadline')
        calculate.assert_not_called()
        save.assert_not_called()

    def test_budget_stops_admitting_new_symbols(self):
        clock = [0.]
        budget = WorkBudget(5, clock=lambda: clock[0])
        def work(*args):
            clock[0] = 10
            return jobs.SymbolResult('deadline')
        with patch.object(jobs, 'MAX_WORKERS', 1), patch.object(jobs, 'get_spot_symbols', return_value=list('abcdefghij')), patch.object(
                jobs, 'process_single_symbol', side_effect=work) as process:
            result = jobs.run_job_for_timeframe('1h', budget=budget)
        self.assertEqual(process.call_count, 1)
        self.assertEqual(result['skipped'], 9)

    def test_timeout_drains_running_worker_instead_of_returning_background_writer(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def work(*args):
            entered.set()
            release.wait(3)
            try:
                checkpoint()
            except DeadlineExceeded:
                return jobs.SymbolResult('deadline')
            return jobs.SymbolResult('signal')
        with patch.object(jobs, 'MAX_WORKERS', 1), patch.object(jobs, 'get_spot_symbols', return_value=['S']), patch.object(
                jobs, 'process_single_symbol', side_effect=work):
            def run():
                jobs.run_job_for_timeframe('1h', budget=WorkBudget(1.1))
                finished.set()
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                time.sleep(1.2)
                self.assertFalse(finished.is_set())
            finally:
                release.set()
                thread.join(3)
            self.assertTrue(finished.is_set())

    def test_cli_lambda_use_same_outcome_and_scan_lifecycle(self):
        scans = {'1h': {'status': 'ok', 'successful': 1}}
        with patch.object(runner, 'init_indexes'), patch.object(runner, 'check_signal_outcomes', return_value={'status': 'ok'}) as outcome, patch.object(
                runner, 'run_job_for_all_timeframes', return_value=scans) as scan, patch.object(runner, 'persist_run'), patch.object(
                main, 'parse_arguments', return_value=SimpleNamespace(timeframe='1h', show_top=0, market='spot')):
            self.assertEqual(main.main(), 0)
            self.assertEqual(main.handler({'timeframe': '1h'}, None)['status'], 'ok')
        self.assertEqual(outcome.call_count, 2)
        self.assertEqual(scan.call_count, 2)
        self.assertTrue(all(c.args[0] == ['1h'] for c in scan.call_args_list))

    def test_all_timeframes_checks_outcomes_once_and_all_errors_return_error(self):
        with patch.object(runner, 'init_indexes'), patch.object(runner, 'check_signal_outcomes', return_value={'status': 'ok'}) as outcome, patch.object(
                jobs, 'run_job_for_timeframe', return_value={'status': 'error', 'successful': 0}), patch.object(runner, 'persist_run'):
            self.assertEqual(main.handler({'timeframe': 'all'}, None)['status'], 'error')
        outcome.assert_called_once()

    def test_outcome_failure_prevents_ok_and_telemetry_failure_is_visible(self):
        with patch.object(runner, 'init_indexes'), patch.object(runner, 'check_signal_outcomes', side_effect=UpstreamError()), patch.object(
                runner, 'run_job_for_all_timeframes', return_value={'1h': {'status': 'ok', 'successful': 2}}), patch.object(
                runner, 'persist_run', side_effect=RuntimeError()):
            result = main.handler({'timeframe': '1h'}, None)
        self.assertEqual(result['status'], 'partial')
        self.assertFalse(result['telemetry_persisted'])

    def test_invalid_event_and_lambda_remaining_time(self):
        with patch.object(runner, 'init_indexes') as init:
            for event in (None, {'timeframe': None}, {'timeframe': 1}, {'timeframe': 'bad'}):
                self.assertEqual(main.handler(event, None)['status'], 'error')
            init.assert_not_called()
        with patch.object(main, 'execute_run', return_value={}) as run:
            main.handler({'timeframe': '1h'}, SimpleNamespace(get_remaining_time_in_millis=lambda: 15000))
            run.assert_called_once_with('1h', seconds=13, market='spot')

    def test_verification_budget_stays_below_lambda_deadline_for_both_markets(self):
        for market in ('spot','usdt_perpetual'):
            for remaining,expected in [(300000,290),(240000,238),(15000,13)]:
                with patch.object(main,'execute_run',return_value={}) as run:
                    main.handler({'timeframe':'15m','market':market},
                        SimpleNamespace(get_remaining_time_in_millis=lambda:remaining))
                    run.assert_called_once_with('15m',seconds=expected,market=market)

    def test_one_mongo_client_for_concurrent_workers_without_ping_per_access(self):
        with patch.object(repository, '_client', None), patch.object(repository, 'MongoClient') as factory:
            with ThreadPoolExecutor(max_workers=10) as pool:
                databases = list(pool.map(lambda _: repository.get_db(), range(30)))
            factory.assert_called_once()
            self.assertTrue(all(db is databases[0] for db in databases))
            factory.return_value.admin.command.assert_not_called()
            repository.close_client()
            factory.return_value.close.assert_called_once()
