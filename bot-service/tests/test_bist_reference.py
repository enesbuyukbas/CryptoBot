import json
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bist_reference import completed_sessions, parse_kap_bist100, session_close

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def page(symbols=None, name='BIST 100'):
    obj = {'code': 'XU100', 'content': [{'stockCode': s} for s in
           (symbols if symbols is not None else [f'T{i:03}' for i in range(100)])],
           'indicesNo': 100, 'name': name}
    payload = '1:' + json.dumps(obj, separators=(',', ':'))
    return '<script>self.__next_f.push(' + json.dumps([1, payload]) + ')</script>'


class BistReferenceTests(unittest.TestCase):
    def test_full_and_half_day_close_in_utc(self):
        self.assertEqual(session_close(date(2026, 12, 3)).isoformat(), '2026-12-03T15:10:00+00:00')
        self.assertEqual(session_close(date(2026, 10, 28)).hour, 10)

    def test_holidays_and_weekends_have_no_session(self):
        for day in ('2026-10-29', '2026-03-20', '2026-05-27', '2026-12-05'):
            self.assertIsNone(session_close(date.fromisoformat(day)))

    def test_no_calendar_guessing(self):
        for day in (date(2022, 12, 31), date(2027, 1, 1)):
            with self.assertRaises(ValueError):
                session_close(day)

    def test_earthquake_closure_and_historical_half_days(self):
        for day in (8, 9, 10, 13, 14):
            self.assertIsNone(session_close(date(2023, 2, day)))
        self.assertIsNotNone(session_close(date(2023, 2, 15)))
        for day in (date(2023, 4, 20), date(2024, 4, 9), date(2025, 6, 5)):
            self.assertEqual(session_close(day).hour, 10)

    def test_publication_delay_and_close_boundary(self):
        day = date(2026, 12, 3)
        cutoff = session_close(day) + timedelta(minutes=15)
        self.assertEqual(completed_sessions(day, day, as_of=cutoff-timedelta(seconds=1),
                                           publication_delay=timedelta(minutes=15)), {})
        self.assertIn(day, completed_sessions(day, day, as_of=cutoff,
                                            publication_delay=timedelta(minutes=15)))

    def test_calendar_does_not_count_holiday_as_missing(self):
        sessions = completed_sessions(date(2026, 10, 28), date(2026, 11, 2),
                                      as_of=NOW, publication_delay=timedelta(0))
        self.assertEqual(list(sessions), [date(2026, 10, 28), date(2026, 10, 30), date(2026, 11, 2)])

    def test_naive_time_and_negative_delay_rejected(self):
        for now, delay in [(NOW.replace(tzinfo=None), timedelta(0)), (NOW, timedelta(seconds=-1))]:
            with self.assertRaises(ValueError):
                completed_sessions(date(2026, 12, 1), date(2026, 12, 2), as_of=now, publication_delay=delay)

    def test_exact_universe_snapshot_without_effective_date_claim(self):
        result = parse_kap_bist100(page(), fetched_at=NOW)
        self.assertEqual(len(result['symbols']), 100)
        self.assertIsNone(result['membership_effective_at'])
        self.assertEqual(result['universe'], 'XU100')

    def test_incomplete_duplicate_wrong_index_and_changed_format_rejected(self):
        for html in (page(['ABC'] * 100), page(['ABC']), page(name='BIST 50'), '<html>changed</html>'):
            with self.assertRaises(ValueError):
                parse_kap_bist100(html, fetched_at=NOW)

    def test_conflicting_payloads_rejected(self):
        with self.assertRaises(ValueError):
            parse_kap_bist100(page()+page([f'X{i:03}' for i in range(100)]), fetched_at=NOW)

    def test_selector_metadata_is_not_a_second_membership_list(self):
        metadata = '<script>self.__next_f.push(' + json.dumps([1,
            '{"code":"XU100","name":"BIST 100","indicesNo":100}']) + ')</script>'
        self.assertEqual(len(parse_kap_bist100(page()+metadata, fetched_at=NOW)['symbols']), 100)
