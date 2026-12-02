from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch
from test_contract_validation import EXAMPLES
from signal_contract import validate_contract, observation_id, scope_key, ContractError
from market_contract import run_slot
from history_provider import BinanceHistoryProvider


def futures_contract(spot):
    c = deepcopy(spot)
    c['market'] = 'usdt_perpetual'
    c['entry']['source'] = 'binance_usdt_perpetual_ticker'
    for obs in (c['entry']['analysis'], c['latestObservation']):
        obs['observationId'] = observation_id(c, obs)
    return c


class MarketIsolationTests(TestCase):
    def test_candidate_defaults_preserve_spot_and_share_calculation(self):
        from contract_candidate import build_candidate, strategy_definition
        from signal_contract import utc
        c = EXAMPLES['open']
        obs = c['entry']['analysis']
        indicators = obs['indicators']
        row = dict(indicators)
        row.update(plus_di=indicators['plusDi'], minus_di=indicators['minusDi'], macd_signal=indicators['macdSignal'])
        analysis = dict(symbol=c['symbol'], timeframe=c['timeframe'], direction=c['direction'],
                        opened_at=utc(obs['candleClosedAt']), price=obs['candleClosePrice'],
                        strength=obs['strength'], reason=obs['reasons'], atr=indicators['atr'],
                        volume_ratio=indicators['volumeRatio'])
        kwargs = dict(analyzed_at=obs['analyzedAt'], quote_price=c['entry']['price'],
                      quote_at=c['entry']['observedAt'], published_at=c['publishedAt'], signal_id=c['signalId'])
        strategy = strategy_definition('a' * 40)
        self.assertEqual(strategy['id'], 'trendiepilot-spot')
        self.assertEqual(strategy, strategy_definition('a' * 40, market='spot'))
        spot = build_candidate(analysis, row, strategy, **kwargs)
        self.assertEqual(spot, build_candidate(analysis, row, strategy, market='spot', **kwargs))
        future_strategy = strategy_definition('a' * 40, market='usdt_perpetual')
        future = build_candidate(analysis, row, future_strategy, market='usdt_perpetual', **kwargs)
        validate_contract(future)
        self.assertEqual(spot['entry']['levels'], future['entry']['levels'])
        self.assertEqual(strategy['parameters'], future_strategy['parameters'])

    def test_market_alone_separates_scope_and_observation(self):
        spot = EXAMPLES['open']
        future = futures_contract(spot)
        validate_contract(future)
        self.assertNotEqual(scope_key(spot), scope_key(future))
        self.assertNotEqual(spot['latestObservation']['observationId'], future['latestObservation']['observationId'])
        self.assertEqual(spot['entry']['levels'], future['entry']['levels'])

    def test_wrong_quote_source_and_unknown_market_fail(self):
        for market, source in [('spot', 'binance_usdt_perpetual_ticker'),
                               ('usdt_perpetual', 'binance_spot_ticker'), ('coin_perpetual', 'anything')]:
            c = futures_contract(EXAMPLES['open'])
            c['market'], c['entry']['source'] = market, source
            with self.assertRaises(ContractError): validate_contract(c)

    def test_spot_history_rejects_futures_before_http(self):
        get = Mock()
        with self.assertRaises(ValueError):
            BinanceHistoryProvider(get).load(futures_contract(EXAMPLES['open']), through=EXAMPLES['open']['validUntil'])
        get.assert_not_called()

    def test_spot_slots_are_unchanged_futures_slots_are_distinct(self):
        for tf in ('all', '15m', '1h', '4h', '1d'):
            self.assertEqual(run_slot('spot', tf), tf)
            self.assertEqual(run_slot('usdt_perpetual', tf), 'usdt_perpetual:' + tf)
        with self.assertRaises(ValueError): run_slot('unknown', '1h')

    def test_futures_invocation_cannot_fall_back_to_spot(self):
        import runner
        import main
        with patch('runner.get_db') as db, patch('v1_pipeline.configured_pipeline') as factory:
            for market in ('usdt_perpetual', 'unknown', None):
                result = main.handler({'timeframe': '15m', 'market': market}, None)
                self.assertEqual(result['reason'], 'market_not_enabled')
            db.assert_not_called()
            factory.assert_not_called()
