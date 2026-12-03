import unittest
from datetime import timedelta, timezone
from unittest.mock import Mock
import requests

from bist_tracking_fixtures import observation, local
from test_bist_session_evidence import source
from bist_outcome_probe import retry_coverage
from bist_dashboard import build_snapshot


class OutcomeProbeTests(unittest.TestCase):
    def test_pending_evidence_can_arrive_without_changing_analysis(self):
        obs=observation()
        records=[dict(status='signal', observation=obs)]
        fetch=Mock(return_value=source(count=0))
        first=retry_coverage(records, as_of=local(minute=15), fetch=fetch)
        key=obs['observationId']
        self.assertEqual(first[key]['status'], 'awaiting_publication')
        retry_coverage(records, as_of=local(minute=20), previous=first, fetch=fetch)
        self.assertEqual(fetch.call_count, 1)
        fetch.return_value=source(start=local(), count=60)
        second=retry_coverage(records, as_of=local(hour=11), previous=first, fetch=fetch)
        # Latest 15 minutes remain pending; no fabricated successful outcome.
        self.assertEqual(second[key]['status'], 'awaiting_publication')
        dashboard=build_snapshot(records, generated_at=local(hour=11), assessments=second)
        self.assertEqual(dashboard['rows'][0]['decision'], 'signal')
        self.assertEqual(dashboard['rows'][0]['referencePrice'], obs['referencePrice']['value'])

    def test_connection_failure_keeps_candidate_and_records_retry(self):
        obs=observation(); records=[dict(status='signal',observation=obs)]
        result=retry_coverage(records, as_of=local(hour=11), fetch=Mock(side_effect=requests.ConnectionError()))
        self.assertEqual(result[obs['observationId']]['reason'], 'source_connection_error')
        self.assertEqual(build_snapshot(records, generated_at=local(hour=11), assessments=result)['summary']['15m']['signal'], 1)

    def test_rate_limit_stops_remaining_requests(self):
        from bist_observation import identifier
        first=observation(); second=observation()
        second['symbol']='BIMAS'; second['scopeKey']='bist:equity:TRY:BIMAS:15m'; second['observationId']=identifier(second)
        response=requests.Response(); response.status_code=429; response.headers['Retry-After']='7200'
        fetch=Mock(side_effect=requests.HTTPError(response=response))
        result=retry_coverage([dict(status='signal',observation=o) for o in (first,second)], as_of=local(), fetch=fetch)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(all(r['reason']=='rate_limited' for r in result.values()))
        self.assertTrue(all(r['nextRetryAt'] == (local()+timedelta(hours=2)).astimezone(timezone.utc).isoformat() for r in result.values()))

    def test_no_signal_or_old_history_does_not_fetch(self):
        fetch=Mock()
        records=[dict(status='no_signal', observation=observation(has_signal=False))]
        self.assertEqual(retry_coverage(records, as_of=local(), fetch=fetch), {})
        obs=observation()
        result=retry_coverage([dict(status='signal',observation=obs)], as_of=local()+timedelta(days=6), fetch=fetch)
        self.assertEqual(result[obs['observationId']]['reason'], 'outside_requested_history')
        fetch.assert_not_called()
