import copy
import sys
import unittest
from pathlib import Path
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bist_daily_history import prepare_daily_history


class DailyHistoryTests(unittest.TestCase):
    def sample(self):
        return {'chart': {'result': [{'meta': {'symbol': 'BIMAS.IS', 'currency': 'TRY',
            'exchangeTimezoneName': 'Europe/Istanbul', 'dataGranularity': '1d'},
            'timestamp': [int(datetime(2026, 12, d, 7, tzinfo=timezone.utc).timestamp()) for d in (1, 2, 3)],
            'events': {'splits': {'ignored': {'splitRatio': '2:1'}}},
            'indicators': {'quote': [{'open': [100, 100, 999], 'high': [110, 110, 1000],
                'low': [90, 90, 900], 'close': [100, 100, 999], 'volume': [200, 300, 400]}],
                'adjclose': [{'adjclose': [80, 90, 999]}]}}]}}

    def prepare(self, payload, **kwargs):
        return prepare_daily_history(payload, 'BIMAS', start=date(2026, 12, 1), end=date(2026, 12, 3),
            as_of=datetime(2026, 12, 3, 12, tzinfo=timezone.utc), publication_delay=timedelta(minutes=15),
            **({'minimum': 2} | kwargs))

    def test_common_ohlc_factor_anchor_volume_and_no_double_split(self):
        source = self.sample()
        before = copy.deepcopy(source)
        frame = self.prepare(source)
        self.assertEqual(len(frame), 2)
        self.assertAlmostEqual(frame.iloc[0]['close'], 100 * 8/9)
        self.assertAlmostEqual(frame.iloc[0]['high'], 110 * 8/9)
        self.assertAlmostEqual(frame.iloc[0]['low'], 90 * 8/9)
        self.assertAlmostEqual(frame.iloc[0]['open'], 100 * 8/9)
        self.assertEqual(frame.iloc[-1]['close'], 100)
        self.assertEqual(list(frame['volume']), [200, 300])
        self.assertEqual(source, before)
        self.assertFalse(frame.attrs['production_ready'])

    def test_missing_adjusted_prices_never_fall_back_to_unadjusted(self):
        for value in (None, 0, -1, float('nan')):
            source = self.sample()
            source['chart']['result'][0]['indicators']['adjclose'][0]['adjclose'][0] = value
            with self.assertRaises(ValueError):
                self.prepare(source)

    def test_insufficient_history_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Insufficient'):
            self.prepare(self.sample(), minimum=750)

    def test_invalid_closed_prices_rejected(self):
        source = self.sample()
        source['chart']['result'][0]['indicators']['quote'][0]['close'][0] = None
        with self.assertRaisesRegex(ValueError, 'invalid_sessions'):
            self.prepare(source)

    def test_limits_rejected(self):
        for minimum, maximum in [(0, 2000), (750, 500), (750, 2001), (True, 2000)]:
            with self.assertRaises(ValueError):
                self.prepare(self.sample(), minimum=minimum, maximum=maximum)
