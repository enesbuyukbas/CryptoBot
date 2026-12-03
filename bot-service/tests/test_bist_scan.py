import unittest
from unittest.mock import Mock
import requests

from bist_scan import scan
from test_bist_analysis import UNIVERSE, NOW, REV


def decide(jobs, **settings):
    job = jobs[0]
    yield dict(status='blocked' if job['timeframe']=='1h' and job['fifteen'] is None else 'no_signal',
               symbol=job['symbol'], timeframe=job['timeframe'])


class BistScanTests(unittest.TestCase):
    def test_full_universe_uses_same_clock_and_hourly_volume_source(self):
        analysis = Mock(side_effect=decide)
        fetch = Mock(side_effect=lambda symbol, tf: {'symbol':symbol, 'interval':tf})
        report = scan(UNIVERSE, as_of=NOW, revision=REV, fetch=fetch, analyze=analysis)
        self.assertTrue(report['complete'])
        self.assertEqual(len(report['results']), 300)
        self.assertEqual(fetch.call_count, 300)
        for call in analysis.call_args_list:
            self.assertEqual(call.kwargs['as_of'], NOW)
            job=call.args[0][0]
            if job['timeframe']=='1h':
                self.assertEqual(job['fifteen'], {'symbol':job['symbol'], 'interval':'15m'})

    def test_source_failure_is_blocked_and_does_not_drop_daily_job(self):
        fetch=Mock(side_effect=[requests.ConnectionError(), {}, {}] + [{}]*297)
        report=scan(UNIVERSE, as_of=NOW, revision=REV, fetch=fetch, analyze=decide)
        self.assertTrue(report['complete'])
        self.assertEqual([r['status'] for r in report['results'][:3]], ['blocked','blocked','no_signal'])
        self.assertEqual(report['results'][0]['reason'], 'source_connection_error')

    def test_rate_limit_stops_without_claiming_full_scan(self):
        response=requests.Response(); response.status_code=429
        fetch=Mock(side_effect=requests.HTTPError(response=response))
        checkpoints=[]
        report=scan(UNIVERSE, as_of=NOW, revision=REV, fetch=fetch, analyze=decide,
                    checkpoint=lambda r:checkpoints.append(r['stopReason']))
        self.assertFalse(report['complete'])
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(checkpoints, ['source_access_or_rate_limit'])

    def test_repeated_connection_failure_stops_and_invalid_universe_never_fetches(self):
        fetch=Mock(side_effect=requests.ConnectionError())
        report=scan(UNIVERSE, as_of=NOW, revision=REV, fetch=fetch, analyze=decide)
        self.assertEqual(fetch.call_count, 3)
        self.assertFalse(report['complete'])
        fetch.reset_mock()
        with self.assertRaises(ValueError):
            scan(UNIVERSE | {'symbols':['THYAO']}, as_of=NOW, revision=REV, fetch=fetch)
        fetch.assert_not_called()
