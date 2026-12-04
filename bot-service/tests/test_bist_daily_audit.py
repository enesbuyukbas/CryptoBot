import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bist_daily_audit import audit_daily


class DailyAuditTests(unittest.TestCase):
    def sample(self):
        return {'chart': {'result': [{'meta': {'symbol': 'THYAO.IS', 'currency': 'TRY',
            'exchangeTimezoneName': 'Europe/Istanbul', 'dataGranularity': '1d'},
            'timestamp': [int(datetime(2026, 12, d, 7, tzinfo=timezone.utc).timestamp()) for d in (1, 2, 3)],
            'indicators': {'quote': [{'open': [10]*3, 'high': [12]*3, 'low': [9]*3,
                                    'close': [11]*3, 'volume': [100]*3}],
                           'adjclose': [{'adjclose': [10, 11, 11]}]}}]}}

    def audit(self, payload):
        return audit_daily(payload, 'THYAO', start=date(2026, 12, 1), end=date(2026, 12, 3),
            as_of=datetime(2026, 12, 3, 12, tzinfo=timezone.utc), publication_delay=timedelta(minutes=15))

    def test_open_day_excluded_and_adjustments_not_silently_applied(self):
        payload = self.sample()
        result = self.audit(payload)
        self.assertEqual(result['valid_closed_rows'], 2)
        self.assertEqual(result['unfinished_sessions'], ['2026-12-03'])
        self.assertEqual(result['adjusted_close_differs'], ['2026-12-01'])
        self.assertEqual(payload['chart']['result'][0]['indicators']['quote'][0]['close'][0], 11)

    def test_invalid_closed_bar_is_not_filled_or_ignored(self):
        payload = self.sample()
        payload['chart']['result'][0]['indicators']['quote'][0]['close'][1] = None
        result = self.audit(payload)
        self.assertEqual(result['invalid_sessions'], ['2026-12-02'])
        self.assertEqual(result['valid_closed_rows'], 1)

    def test_missing_session_detected(self):
        payload = self.sample()
        row = payload['chart']['result'][0]
        row['timestamp'].pop(1)
        for values in row['indicators']['quote'][0].values():
            values.pop(1)
        row['indicators']['adjclose'][0]['adjclose'].pop(1)
        self.assertEqual(self.audit(payload)['missing_sessions'], ['2026-12-02'])

    def test_intraday_rejected(self):
        payload = self.sample()
        payload['chart']['result'][0]['meta']['dataGranularity'] = '1h'
        with self.assertRaises(ValueError):
            self.audit(payload)

    def test_cancelled_trades_are_explicitly_excluded(self):
        payload = self.sample()
        payload['chart']['result'][0]['timestamp'] = [
            int(datetime(2023, 2, d, 7, tzinfo=timezone.utc).timestamp()) for d in (7, 8, 15)]
        result = audit_daily(payload, 'THYAO', start=date(2023, 2, 7), end=date(2023, 2, 15),
                            as_of=datetime(2023, 2, 16, tzinfo=timezone.utc), publication_delay=timedelta(0))
        self.assertEqual(result['valid_closed_rows'], 2)
        self.assertEqual(result['cancelled_sessions_excluded'], ['2023-02-08'])
        self.assertEqual(result['unexpected_sessions'], [])
