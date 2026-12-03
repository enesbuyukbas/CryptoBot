from datetime import datetime, timedelta
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bist_observation import build_observation
from bist_reference import ISTANBUL
from bist_research_tracking import PriceRange, SessionEvidence


def local(day=3, hour=10, minute=0, month=12):
    return datetime(2026, month, day, hour, minute, tzinfo=ISTANBUL)


def observation(at=None, direction='BUY', has_signal=True):
    at = at or local()
    row = {k: 1. for k in ('ema20', 'ema50', 'ema200', 'rsi', 'atr', 'adx',
                          'plus_di', 'minus_di', 'macd', 'macd_signal', 'macd_hist', 'roc', 'volume')}
    row.update(close=100., close_time=at-timedelta(minutes=15))
    signal = dict(symbol='THYAO', timeframe='15m', price=100., direction=direction, strength=75,
                  reason=['Perfect Trend'], stop_loss=95. if direction == 'BUY' else 105.,
                  target_price=110. if direction == 'BUY' else 90., risk_reward=2.)
    return build_observation(symbol='THYAO', timeframe='15m', as_of=at, row=row,
        signal=signal if has_signal else None, history={'bars':1000}, strategy={'id':'bist-test'},
        universe={'id':'XU100'})


def evidence(*ranges, **changes):
    kwargs = dict(symbol='THYAO', ranges=tuple(ranges), source='observed-test-fixture',
                  includes_auctions=True, observed_unadjusted=True)
    kwargs.update(changes)
    return SessionEvidence(**kwargs)
