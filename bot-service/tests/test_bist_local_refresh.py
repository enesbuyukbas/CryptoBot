from datetime import datetime
import unittest
from unittest.mock import Mock

from bist_local_refresh import due_slot, tick


def at(day='2026-12-04', hour='11:45'):
    return datetime.fromisoformat(f'{day}T{hour}:00+03:00')


class LocalRefreshTests(unittest.TestCase):
    def test_waits_for_closed_hour_and_publication_allowance(self):
        self.assertIsNone(due_slot(at(hour='11:44')))
        self.assertEqual(due_slot(at()), '2026-12-04T08:30:00+00:00')
        self.assertIsNone(due_slot(at(hour='12:15')))
        self.assertIsNone(due_slot(at(hour='03:00')))

    def test_weekends_holidays_half_days_and_final_hour(self):
        self.assertIsNone(due_slot(at('2026-12-05')))
        self.assertIsNone(due_slot(at('2026-10-29')))
        self.assertIsNotNone(due_slot(at('2026-10-28','12:45')))
        self.assertIsNone(due_slot(at('2026-10-28','13:45')))
        self.assertIsNotNone(due_slot(at(hour='17:45')))
        self.assertIsNone(due_slot(at(hour='18:15')))

    def test_unsupported_calendar_and_naive_clock_fail_closed(self):
        with self.assertRaises(ValueError):due_slot(at('2027-01-04'))
        with self.assertRaises(ValueError):due_slot(datetime(2026,12,4))

    def test_completed_slot_survives_reload_and_next_slot_can_run(self):
        run=Mock(return_value=True)
        state,status=tick(at(),{},run)
        self.assertEqual(status,'scan_completed')
        reloaded=dict(state)
        self.assertEqual(tick(at(hour='11:50'),reloaded,run)[1],'already_completed')
        self.assertEqual(run.call_count,1)
        tick(at(hour='12:45'),reloaded,run)
        self.assertEqual(run.call_count,2)

    def test_failures_retry_with_bounded_backoff(self):
        run=Mock(return_value=False)
        state,_=tick(at(),{},run)
        state,status=tick(at(hour='11:54'),state,run)
        self.assertEqual(status,'retry_wait')
        state,_=tick(at(hour='11:55'),state,run)
        state,_=tick(at(hour='12:05'),state,run)
        self.assertEqual(tick(at(hour='12:06'),state,run)[1],'attempt_limit')
        self.assertEqual(run.call_count,3)
        self.assertFalse(state['completed'])

    def test_closed_market_never_calls_source(self):
        run=Mock()
        self.assertEqual(tick(at(hour='03:00'),{},run)[1],'outside_refresh_window')
        run.assert_not_called()
