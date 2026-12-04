import copy
from datetime import date, datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from test_bist_coverage import fixture as daily_fixture
from test_bist_hourly_experiment import fixture as hourly_fixture
from test_bist_hourly_policy import lower_payload
from test_bist_intraday_history import payload
from bist_intraday_history import _grid
from bist_reference import KAP_URL
from bist_analysis import analyze_bist, analyze_batch
from bist_observation import validate_observation, identifier
from market_contract import require_market, run_slot

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)
REV = 'a'*40
UNIVERSE = {'venue': 'bist', 'currency': 'TRY', 'universe': 'XU100', 'source_url': KAP_URL,
            'fetched_at': NOW.isoformat(), 'symbols': ['THYAO', 'BIMAS']+[f'T{i:03}' for i in range(98)]}
SETTINGS = dict(universe=UNIVERSE, revision=REV, as_of=NOW, publication_delay=timedelta(minutes=15))


def fifteen_fixture():
    p = payload(); s = p['chart']['result'][0]
    starts = []
    day = date(2026, 9, 1)
    while day <= date(2026, 12, 2):
        starts.extend(_grid(day, '15m'))
        day += timedelta(days=1)
    s['timestamp'] = [int(t.timestamp()) for t in starts]
    n = len(starts)
    s['indicators']['quote'][0] = {'open': [100.]*n, 'high': [101.]*n, 'low': [99.]*n,
                                  'close': [100.]*n, 'volume': [1000.]*n}
    return p


class BistAnalysisTests(unittest.TestCase):
    def test_all_three_timeframes_use_isolated_contract(self):
        hourly = hourly_fixture()
        jobs = [dict(payload=daily_fixture(), symbol='BIMAS', timeframe='1d'),
                dict(payload=fifteen_fixture(), symbol='THYAO', timeframe='15m'),
                dict(payload=hourly, fifteen=lower_payload(hourly), symbol='THYAO', timeframe='1h')]
        for job in jobs:
            original = copy.deepcopy(job)
            result = analyze_bist(**job, **SETTINGS)
            validate_observation(result)
            json.dumps(result, allow_nan=False)
            self.assertEqual(result['currency'], 'TRY')
            self.assertEqual(result['market'], 'equity')
            self.assertFalse(result['publishable'])
            self.assertFalse(result['outcomeEvidenceAllowed'])
            self.assertNotIn('entry', result)
            self.assertEqual(result['referencePrice']['kind'], 'closed_candle')
            self.assertEqual(job, original)
        self.assertEqual(result['history']['bars'], 1080)

    def test_no_signal_is_not_a_failure(self):
        result = analyze_bist(fifteen_fixture(), 'THYAO', '15m', **SETTINGS)
        self.assertEqual(result['decision'], 'no_signal')
        self.assertIsNone(result['candidate'])

    def test_daily_invalid_bar_is_omitted_without_estimation(self):
        p = daily_fixture(); s = p['chart']['result'][0]
        index = next(i for i, t in enumerate(s['timestamp'])
                     if datetime.fromtimestamp(t, timezone.utc).date() == date(2024, 4, 9))
        s['indicators']['quote'][0]['close'][index] = None
        original=copy.deepcopy(p)
        normal=analyze_bist(p, 'BIMAS', '1d', **SETTINGS)
        result = analyze_bist(p, 'BIMAS', '1d', allow_old_daily_gap=True, **SETTINGS)
        self.assertEqual(result['history']['syntheticPriceRows'], 0)
        self.assertIn('2024-04-09',result['history']['missingSessions'])
        self.assertEqual(normal,result)
        self.assertEqual(p,original)
        self.assertFalse(result['outcomeEvidenceAllowed'])

    def test_signal_maps_levels_and_direction_without_claiming_shortability(self):
        def bearish(frame, symbol, timeframe, **kwargs):
            price = float(frame.iloc[-1]['close'])
            return dict(symbol=symbol, timeframe=timeframe, price=price, direction='SELL',
                        strength=75, reason=['Perfect Trend'], stop_loss=price*1.02,
                        target_price=price*.97, risk_reward=1.5)
        with patch('bist_analysis.generate_signal', side_effect=bearish):
            result = analyze_bist(fifteen_fixture(), 'THYAO', '15m', **SETTINGS)
        self.assertEqual(result['candidate']['scenario'], 'downward_scenario')
        self.assertEqual(result['candidate']['levels']['stopLoss'], 102)
        self.assertEqual(result['decision'], 'signal')

    def test_wrong_member_and_unsupported_timeframe_never_reach_engine(self):
        for symbol, tf in (('BTCUSDT', '15m'), ('THYAO', '4h')):
            with patch('bist_analysis.add_indicators') as engine:
                with self.assertRaises(ValueError):
                    analyze_bist(fifteen_fixture(), symbol, tf, **SETTINGS)
            engine.assert_not_called()

    def test_bad_membership_and_missing_hourly_evidence_rejected(self):
        broken = copy.deepcopy(UNIVERSE); broken['symbols'][-1] = broken['symbols'][0]
        with self.assertRaises(ValueError):
            analyze_bist(fifteen_fixture(), 'THYAO', '15m', **(SETTINGS | {'universe': broken}))
        with self.assertRaises(ValueError):
            analyze_bist(hourly_fixture(), 'THYAO', '1h', **SETTINGS)

    def test_batch_continues_but_does_not_call_rejection_no_signal(self):
        results = list(analyze_batch([
            dict(payload={}, symbol='THYAO', timeframe='1h'),
            dict(payload=fifteen_fixture(), symbol='THYAO', timeframe='15m')], **SETTINGS))
        self.assertEqual([r['status'] for r in results], ['blocked', 'no_signal'])
        self.assertNotIn('observation', results[0])

    def test_identity_stable_for_same_observation_and_changes_with_strategy(self):
        p = fifteen_fixture()
        a = analyze_bist(p, 'THYAO', '15m', **SETTINGS)
        b = analyze_bist(p, 'THYAO', '15m', **(SETTINGS | {'as_of': NOW+timedelta(minutes=1)}))
        c = analyze_bist(p, 'THYAO', '15m', **(SETTINGS | {'revision': 'b'*40}))
        self.assertEqual(a['observationId'], b['observationId'])
        self.assertNotEqual(a['observationId'], c['observationId'])

    def test_contract_rejects_permission_and_market_tampering(self):
        original = analyze_bist(fifteen_fixture(), 'THYAO', '15m', **SETTINGS)
        for key, value in (('market', 'spot'), ('currency', 'USDT'), ('publishable', True),
                           ('outcomeEvidenceAllowed', True), ('scopeKey', '15m')):
            altered = copy.deepcopy(original); altered[key] = value
            altered['observationId'] = identifier(altered)
            with self.assertRaises(ValueError): validate_observation(altered)

    def test_default_binance_registry_and_slots_unchanged(self):
        with self.assertRaises(ValueError): require_market('equity')
        self.assertEqual(run_slot('spot', '1h'), '1h')
        self.assertEqual(run_slot('usdt_perpetual', '1h'), 'usdt_perpetual:1h')

    def test_nonfinite_indicators_rejected(self):
        result = analyze_bist(fifteen_fixture(), 'THYAO', '15m', **SETTINGS)
        result['indicators']['rsi'] = float('nan')
        with self.assertRaises(ValueError): validate_observation(result)
