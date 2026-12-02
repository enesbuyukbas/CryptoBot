"""Public market boundary fixtures; no live Binance or database access."""
from unittest import TestCase
from unittest.mock import Mock, MagicMock, patch
import pandas as pd
from test_indicator_history import frame, series
from test_contract_validation import EXAMPLES
from test_market_isolation import futures_contract
from binance_client import fetch_klines, get_futures_symbols, MIN_QUOTE_VOLUME
from history_provider import BinanceHistoryProvider, millis, timestamp
from outcome_evaluator import evaluate, EVALUATION_VERSION
from market_contract import USDT_PERPETUAL as FUTURES
from work_budget import DeadlineExceeded


class FuturesProviderTests(TestCase):
    def test_api_key_is_only_sent_to_futures_raw_history(self):
        import os
        from v1_pipeline import configured_pipeline
        with patch.dict(os.environ, {'SIGNAL_IMPLEMENTATION_REVISION': 'a'*40}), \
             patch('repository.get_db', return_value=MagicMock()), \
             patch('config.BINANCE_API_KEY', 'offline-fixture-key'), patch('http_client.get') as get:
            pipeline = configured_pipeline(market=FUTURES)
            pipeline.get_json('/fapi/v1/historicalTrades', {'symbol': 'BTCUSDT'})
            self.assertEqual(get.call_args.kwargs['headers'], {'X-MBX-APIKEY': 'offline-fixture-key'})
            pipeline.get_json('/fapi/v1/aggTrades', {'symbol': 'BTCUSDT'})
            self.assertNotIn('headers', get.call_args.kwargs)
            pipeline = configured_pipeline(market='spot')
            pipeline.get_json('/api/v3/aggTrades', {'symbol': 'BTCUSDT'})
            self.assertNotIn('headers', get.call_args.kwargs)

    def test_configured_pipeline_binds_the_selected_host(self):
        import os
        from v1_pipeline import configured_pipeline
        from config import SPOT_URL, FUTURES_URL
        with patch.dict(os.environ, {'SIGNAL_IMPLEMENTATION_REVISION': 'a'*40}), \
             patch('repository.get_db', return_value=MagicMock()), patch('http_client.get') as get:
            for market, host, path in [('spot', SPOT_URL, '/api/v3/ticker/price'),
                                        (FUTURES, FUTURES_URL, '/fapi/v2/ticker/price')]:
                pipeline = configured_pipeline(market=market)
                pipeline.get_json(path, {'symbol': 'BTCUSDT'})
                self.assertEqual(get.call_args.args[0], host + path)
                self.assertEqual(pipeline.history.market, market)

    def test_futures_partial_minute_ignores_touches_before_entry(self):
        from signal_contract import utc
        c = futures_contract(EXAMPLES['open'])
        c['evaluationVersion'] = EVALUATION_VERSION
        start = millis(c['entry']['observedAt'])
        c['entry']['observedAt'] = timestamp(start+10000)
        c['publishedAt'] = timestamp(start+11000)
        c['validUntil'] = timestamp(millis(c['validUntil'])+10000)
        c['coverage']['from'] = c['entry']['observedAt']
        end = start+60000
        stop = c['entry']['levels']['stopLoss']
        def get(path, params):
            if path.endswith('klines'):
                return [[start, '100', '100', stop-1, '100', '1', end-1, '1', 2]]
            self.assertEqual(params['startTime'], start)
            return [dict(a=1,f=1,l=1,T=start+1,p=str(stop-1)), dict(a=2,f=2,l=2,T=start+20000,p=str(c['entry']['price']))]
        provider = BinanceHistoryProvider(get, market=FUTURES, clock=lambda: utc(timestamp(end)))
        result = evaluate(c, provider.load(c, through=timestamp(end)), through=timestamp(end), evaluated_at=timestamp(end))
        self.assertEqual(result['status'], 'open')
        self.assertEqual(result['coverage']['status'], 'complete')

    def test_discovery_filters_contract_margin_status_stablecoins_and_volume(self):
        def symbol(name, **kw):
            return dict(symbol=name+'USDT', baseAsset=name, quoteAsset='USDT', marginAsset='USDT',
                        status='TRADING', contractType='PERPETUAL') | kw
        symbols = [symbol('BTC'), symbol('ETH'), symbol('USDC'), symbol('LOW'),
                   symbol('DATED', contractType='CURRENT_QUARTER'), symbol('HALT', status='SETTLING'),
                   symbol('OTHER', marginAsset='USDC'), symbol('NAN'), symbol('INF')]
        volumes = {'BTC': MIN_QUOTE_VOLUME*2, 'ETH': MIN_QUOTE_VOLUME*3,
                   'LOW': MIN_QUOTE_VOLUME-1, 'NAN': 'NaN', 'INF': 'Infinity'}
        tickers = [dict(symbol=s['symbol'], quoteVolume=str(volumes.get(s['baseAsset'], MIN_QUOTE_VOLUME*4))) for s in symbols]
        paths = []
        def get(url, **kwargs):
            paths.append(url)
            return Mock(json=lambda: {'symbols': symbols} if url.endswith('exchangeInfo') else tickers)
        with patch('binance_client.http_get', side_effect=get):
            self.assertEqual(get_futures_symbols(), ['ETHUSDT', 'BTCUSDT'])
        self.assertTrue(all('/fapi/v1/' in p for p in paths))

    def test_discovery_failure_never_falls_back_and_deadline_propagates(self):
        with patch('binance_client.http_get', side_effect=RuntimeError), patch('binance_client.get_spot_symbols') as spot:
            self.assertEqual(get_futures_symbols(), [])
            spot.assert_not_called()
        with patch('binance_client.http_get', side_effect=DeadlineExceeded):
            with self.assertRaises(DeadlineExceeded): get_futures_symbols()

    def test_paginated_history_matches_spot_for_identical_ohlcv(self):
        df = frame(series()['wave'][-2000:])
        rows = [[int(t.timestamp()*1000), r.open, r.high, r.low, r.close, r.volume,
                 int(r.close_time.timestamp()*1000), '1', 2, '1', '1', '0'] for t,r in df.iterrows()]
        paths = []
        def get(url, *, params, **kwargs):
            paths.append(url)
            self.assertLessEqual(params['limit'], 1000)
            page = [r for r in rows if r[0] <= params['endTime']][-params['limit']:]
            return Mock(json=lambda: page)
        with patch('binance_client.http_get', side_effect=get):
            spot = fetch_klines('BTCUSDT', '1h', limit=2000)
            future = fetch_klines('BTCUSDT', '1h', limit=2000, market=FUTURES)
        pd.testing.assert_frame_equal(spot, future)
        self.assertEqual(len(future), 2000)
        self.assertGreaterEqual(sum('/fapi/v1/klines' in p for p in paths), 2)
        self.assertGreaterEqual(sum('/api/v3/klines' in p for p in paths), 2)

    def test_futures_history_uses_futures_trades_and_preserves_first_touch(self):
        c = futures_contract(EXAMPLES['open'])
        c['evaluationVersion'] = EVALUATION_VERSION
        start = millis(c['entry']['observedAt'])
        minute = start // 60000 * 60000
        end = minute + 60000
        levels = c['entry']['levels']
        paths = []
        def get(path, params):
            paths.append(path)
            if path.endswith('klines'):
                return [[minute, '100', levels['targetPrice']+1, levels['stopLoss']-1, '100', '1', end-1, '1', 2]]
            return [dict(a=1,f=1,l=1,T=start+1,p=str(levels['stopLoss'])),
                    dict(a=2,f=2,l=2,T=start+2,p=str(levels['targetPrice']))]
        provider = BinanceHistoryProvider(get, market=FUTURES)
        history = provider.load(c, through=timestamp(end))
        result = evaluate(c, history, through=timestamp(end), evaluated_at=timestamp(end))
        self.assertEqual(result['status'], 'sl_hit')
        self.assertTrue(all(p.startswith('/fapi/v1/') for p in paths))
        with self.assertRaises(ValueError): provider.load(EXAMPLES['open'], through=timestamp(end))

    def test_missing_futures_trade_evidence_stays_unresolved(self):
        c = futures_contract(EXAMPLES['open'])
        c['evaluationVersion'] = EVALUATION_VERSION
        start = millis(c['entry']['observedAt'])
        minute = start // 60000 * 60000
        end = minute + 60000
        def get(path, params):
            if path.endswith('klines'):
                return [[minute, '100', 1000, 1, '100', '1', end-1, '1', 2]]
            return [dict(a=1,f=1,l=1,T=start+1,p='100')]
        h = BinanceHistoryProvider(get, market=FUTURES).load(c, through=timestamp(end))
        result = evaluate(c, h, through=timestamp(end), evaluated_at=timestamp(end))
        self.assertEqual(result['status'], 'open')
        self.assertEqual(result['coverage']['status'], 'gap')

    def test_legacy_and_mismatched_pipeline_are_rejected_before_io(self):
        from runner import execute_run
        with patch('runner.get_db') as db, patch('v1_pipeline.configured_pipeline') as factory:
            self.assertEqual(execute_run('1h', market=FUTURES, mode='legacy')['reason'], 'futures_requires_v1')
            with self.assertRaises(ValueError):
                execute_run('1h', market=FUTURES, mode='v1', pipeline=Mock(market='spot'))
            db.assert_not_called()
            factory.assert_not_called()
