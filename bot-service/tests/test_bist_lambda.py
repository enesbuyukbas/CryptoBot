from datetime import timedelta
from unittest.mock import Mock, patch
import unittest
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from bist_lambda import eligible, execute, handler
from test_bist_local_refresh import at
from test_bist_analysis import UNIVERSE, REV
from bist_scan import scan


class BistLambdaTests(unittest.TestCase):
    def test_overlapping_scan_skips_all_source_work(self):
        repo=Mock(); repo.acquire_scan.return_value=None
        scanner=Mock(); fetch=Mock()
        self.assertEqual(execute(at(),REV,repo,UNIVERSE,fetch,lambda:900000,scanner=scanner),
                         {'status':'scan_in_progress'})
        scanner.assert_not_called(); fetch.assert_not_called()
        repo.last_scan_at.assert_not_called(); repo.save_scan.assert_not_called()
        repo.release_scan.assert_not_called()

    def test_scan_exception_releases_its_lease(self):
        repo=Mock(); repo.acquire_scan.return_value='owner'; repo.last_scan_at.return_value=None
        with self.assertRaises(ValueError):
            execute(at(),REV,repo,UNIVERSE,Mock(),lambda:900000,scanner=Mock(side_effect=ValueError('source')))
        repo.release_scan.assert_called_once_with('owner')
        repo.save_scan.assert_not_called()

    def test_handler_uses_only_dedicated_environment_connection(self):
        uri='mongodb://bist-test-only.invalid'
        env={'BIST_ENABLED':'true','BIST_IMPLEMENTATION_REVISION':REV,
             'BIST_MONGODB_URI':uri,'BIST_MONGODB_DATABASE':'cryptoDB'}
        context=Mock()
        with patch.dict(os.environ,env,clear=True), patch('bist_lambda.datetime') as clock, \
                patch('pymongo.MongoClient') as client, \
                patch('bist_equity_repository.BistEquityRepository') as repository, \
                patch('requests.Session'), patch('bist_lambda.execute',return_value={'status':'already_completed'}) as run:
            clock.now.return_value=at()
            self.assertEqual(handler({'venue':'bist','market':'equity'},context),{'status':'already_completed'})
            self.assertEqual(client.call_args.args,(uri,))
            client.return_value.__getitem__.assert_called_once_with('cryptoDB')
            self.assertIs(run.call_args.args[2],repository.return_value)
            client.return_value.close.assert_called_once()

    def test_missing_bist_connection_never_falls_back_to_crypto(self):
        env={'BIST_ENABLED':'true','BIST_IMPLEMENTATION_REVISION':REV,
             'MONGODB_URI':'mongodb://crypto-must-not-be-used.invalid'}
        with patch.dict(os.environ,env,clear=True), patch('bist_lambda.datetime') as clock, \
                patch('pymongo.MongoClient') as client:
            clock.now.return_value=at()
            with self.assertRaisesRegex(RuntimeError,'BIST invocation failed'):
                handler({'venue':'bist','market':'equity'},Mock())
            client.assert_not_called()

    def test_cold_import_needs_no_crypto_credentials_or_dotenv(self):
        env={k:v for k,v in os.environ.items() if not k.startswith(('MONGO','BINANCE','BIST_'))}
        env['PYTHONPATH']=str(Path(__file__).resolve().parents[1])
        with tempfile.TemporaryDirectory() as folder:
            result=subprocess.run([sys.executable,'-c',
                "import sys; import bist_lambda; assert 'config' not in sys.modules; "
                "assert bist_lambda.handler({},None)=={'status':'disabled'}"],
                cwd=folder,env=env,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_disabled_closed_and_foreign_events_do_not_run(self):
        self.assertEqual(eligible({},at(),False),'disabled')
        self.assertEqual(eligible({'venue':'bist','market':'equity'},at(hour='03:00'),True),'outside_refresh_window')
        with self.assertRaises(ValueError):eligible({'venue':'binance','market':'spot'},at(),True)
        with patch.dict('os.environ',{'BIST_ENABLED':'false'}):
            self.assertEqual(handler({},None),{'status':'disabled'})

    def test_delayed_event_cannot_scan_a_different_hour(self):
        event={'source':'aws.events','detail-type':'Scheduled Event','time':'2026-12-04T08:45:00Z'}
        self.assertIsNone(eligible(event,at(),True))
        self.assertEqual(eligible(event,at(hour='12:45'),True),'obsolete_event')

    def test_completed_slot_does_not_fetch_or_scan(self):
        repo=Mock(); repo.last_scan_at.return_value=at()
        scanner=Mock(); fetch=Mock()
        self.assertEqual(execute(at(hour='11:50'),REV,repo,UNIVERSE,fetch,lambda:900000,scanner=scanner)['status'],'already_completed')
        scanner.assert_not_called(); fetch.assert_not_called(); repo.save_scan.assert_not_called()
        repo.release_scan.assert_called_once_with(repo.acquire_scan.return_value)

    def test_complete_scan_is_written_once(self):
        repo=Mock(); repo.last_scan_at.return_value=None; repo.save_scan.return_value='created'
        report={'complete':True}; scanner=Mock(return_value=report)
        result=execute(at(),REV,repo,UNIVERSE,Mock(),lambda:900000,scanner=scanner)
        self.assertEqual(result['status'],'created')
        self.assertTrue(scanner.call_args.kwargs['equity_only'])
        repo.save_scan.assert_called_once_with(report)
        repo.release_scan.assert_called_once_with(repo.acquire_scan.return_value)

    def test_incomplete_scan_never_writes(self):
        repo=Mock(); repo.last_scan_at.return_value=None
        for reason in ('execution_budget','source_access_or_rate_limit','repeated_connection_failure'):
            with self.assertRaises(RuntimeError):
                execute(at(),REV,repo,UNIVERSE,Mock(),lambda:900000,
                        scanner=Mock(return_value={'complete':False,'stopReason':reason}))
        repo.save_scan.assert_not_called()

    def test_low_initial_budget_does_not_start_source_scan(self):
        repo=Mock(); repo.last_scan_at.return_value=None
        scanner=Mock()
        with self.assertRaises(RuntimeError):
            execute(at(),REV,repo,UNIVERSE,Mock(),lambda:59000,scanner=scanner)
        scanner.assert_not_called(); repo.save_scan.assert_not_called()

    def test_time_budget_stops_before_network_and_can_stop_between_reads(self):
        fetch=Mock(return_value={})
        report=scan(UNIVERSE,as_of=at(),revision=REV,fetch=fetch,equity_only=True,should_stop=lambda:True)
        self.assertFalse(report['complete']); fetch.assert_not_called()
        self.assertEqual(report['stopReason'],'execution_budget')
        stop=Mock(side_effect=[False,True])
        report=scan(UNIVERSE,as_of=at(),revision=REV,fetch=fetch,equity_only=True,should_stop=stop)
        self.assertEqual(fetch.call_count,1)
        self.assertFalse(report['complete'])
