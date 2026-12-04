"""Map a calculated observation and a separately observed quote to the A02 contract."""
from copy import deepcopy
from datetime import timedelta
from bson import ObjectId
from signal_contract import VALIDITY, observation_id, utc, validate_contract, require_fresh_analysis
from market_contract import SPOT, ENTRY_SOURCES, require_binance_market


def strategy_definition(revision, *, market=SPOT):
    require_binance_market(market)
    import config
    import numpy
    import pandas
    import talib
    from indicator_policy import INDICATOR_CALCULATION_VERSION, INDICATOR_HISTORY_BARS, MIN_HISTORY_BARS
    from signals import TIMEFRAME_RISK_SETTINGS, TIMEFRAME_ROC_THRESHOLDS
    parameters = {
        'maximumHistoryBars': INDICATOR_HISTORY_BARS, 'rsiPeriod': config.RSI_PERIOD,
        'atrPeriod': config.ATR_PERIOD, 'adxPeriod': config.ADX_PERIOD,
        'rocPeriod': config.ROC_PERIOD, 'macdFast': config.MACD_FAST,
        'macdSlow': config.MACD_SLOW, 'macdSignal': config.MACD_SIGNAL,
        'minimumQuoteVolume': config.MIN_QUOTE_VOLUME,
        'minimumAdx': 30, 'volumeWindow': 20, 'minimumVolumeRatio': 1,
        'minimumRsi': 25, 'maximumRsi': 75, 'minimumStrength': 60,
        'trendPoints': 30, 'rocStrong': 5, 'rocGood': 3, 'rocPositive': 2,
        'momentumStrongPoints': 25, 'momentumGoodPoints': 20, 'momentumPositivePoints': 15,
        'adxVeryStrong': 50, 'adxStrong': 40, 'adxModerate': 30,
        'adxVeryStrongPoints': 20, 'adxStrongPoints': 15, 'adxModeratePoints': 10,
        'rsiOptimalLow': 40, 'rsiOptimalHigh': 60, 'rsiHealthyLow': 30, 'rsiHealthyHigh': 70,
        'rsiOptimalPoints': 10, 'rsiHealthyPoints': 5,
        'macdCrossPoints': 10, 'macdDirectionalPoints': 5,
        'volumeHigh': 1.5, 'volumeAboveAverage': 1.2,
        'volumeHighPoints': 5, 'volumeAboveAveragePoints': 3,
        'priceDecimals': 8, 'riskRewardDecimals': 2,
        **config.EMA_PERIODS,
    }
    for timeframe, values in TIMEFRAME_RISK_SETTINGS.items():
        parameters[f'{timeframe}.minimumHistoryBars'] = MIN_HISTORY_BARS[timeframe]
        parameters.update({f'{timeframe}.{key}': value for key, value in values.items()})
        parameters[f'{timeframe}.rocThreshold'] = TIMEFRAME_ROC_THRESHOLDS[timeframe]
    return dict(id=f'trendiepilot-{market}', version='atr-quote-adaptive-2000-v2', implementationRevision=revision,
                indicatorRuntime=f'{INDICATOR_CALCULATION_VERSION};TA-Lib={talib.__version__};'
                f'C={talib.__ta_version__.decode().split()[0]};numpy={numpy.__version__};pandas={pandas.__version__}',
                parameters=parameters)


def build_candidate(analysis, row, strategy, *, analyzed_at, quote_price, quote_at, published_at, signal_id=None, market=SPOT):
    require_binance_market(market)
    from signals import calculate_atr_based_levels
    from outcome_evaluator import EVALUATION_VERSION, stamp
    require_fresh_analysis(analysis['timeframe'], stamp(analysis['opened_at']), published_at)
    levels = calculate_atr_based_levels(quote_price, analysis['atr'], analysis['direction'], analysis['timeframe'])
    indicators = {dest: float(row[source]) for dest, source in {
        'ema20': 'ema20', 'ema50': 'ema50', 'ema200': 'ema200', 'rsi': 'rsi',
        'atr': 'atr', 'adx': 'adx', 'plusDi': 'plus_di', 'minusDi': 'minus_di',
        'roc': 'roc', 'macd': 'macd', 'macdSignal': 'macd_signal', 'volume': 'volume'}.items()}
    indicators['volumeRatio'] = float(analysis['volume_ratio'])
    observation = dict(observationId='', candleClosedAt=stamp(analysis['opened_at']), analyzedAt=analyzed_at,
                       candleClosePrice=analysis['price'], direction=analysis['direction'],
                       strength=analysis['strength'], reasons=deepcopy(analysis['reason']), indicators=indicators)
    c = dict(schemaVersion=1, signalId=signal_id or str(ObjectId()), venue='binance', market=market,
        symbol=analysis['symbol'], timeframe=analysis['timeframe'], direction=analysis['direction'],
        scenario='theoretical_long' if analysis['direction'] == 'BUY' else 'theoretical_short',
        strategy=deepcopy(strategy), entry=dict(price=quote_price, observedAt=quote_at,
        source=ENTRY_SOURCES[market], analysis=observation, levels={dest: levels[source] for dest, source in {
            'stopLoss': 'stop_loss', 'targetPrice': 'target_price', 'riskReward': 'risk_reward',
            'riskAmount': 'risk_amount', 'rewardAmount': 'reward_amount'}.items()}),
        latestObservation=observation, publishedAt=published_at,
        validUntil=stamp(utc(quote_at) + timedelta(seconds=VALIDITY[analysis['timeframe']])),
        status='open', endedAt=None, resolvedAt=None, retentionUntil=None, evaluationVersion=EVALUATION_VERSION,
        coverage=dict(status='pending', **{'from': quote_at}, checkedThrough=None, gaps=[]),
        outcome=None)
    observation['observationId'] = observation_id(c, observation)
    c['latestObservation'] = deepcopy(observation)
    validate_contract(c)
    return deepcopy(c)
