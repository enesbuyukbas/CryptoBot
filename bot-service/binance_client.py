import logging
import requests
import pandas as pd
import numpy as np
from indicator_policy import KLINE_PAGE_LIMIT
from http_client import get as http_get
from work_budget import DeadlineExceeded
from datetime import datetime, timezone
from math import isfinite
from market_contract import SPOT, require_binance_market
from config import FUTURES_URL
from typing import List, Optional

from config import (
    SPOT_URL,
    MIN_QUOTE_VOLUME,
    CANDLE_LIMIT,
    REQUEST_TIMEOUT,
    MAX_RETRIES,
    RETRY_DELAY
)

logger = logging.getLogger(__name__)


class HistoryGapError(ValueError):
    """Closed history contains missing bars; never fill or stitch them."""


# Stablecoin ve fiat bazlı tokenler — sinyal üretiminden hariç tutulur
STABLECOIN_BASES = {
    "USDC", "BUSD", "TUSD", "USDP", "FDUSD", "USD1", "DAI", "FRAX",
    "PYUSD", "AEUR", "EURT", "EURS", "USDD", "GUSD", "USDX", "SUSD",
    "OUSD", "USDN", "USDK", "USDJ", "CUSD", "CEUR", "BEUR", "IDRT",
    "VAI", "USTC", "USDN", "TRIBE", "FEI",
}


def get_spot_symbols() -> List[str]:
    """
    Binance SPOT piyasasından likit USDT paritelerini getirir.
    2 API çağrısı ile tüm hacimleri toplu olarak alır (~500 bireysel çağrı yerine).
    Sıra tabanlı kesme yerine minimum 24h hacim eşiği (MIN_QUOTE_VOLUME) kullanır.

    Returns:
        USDT paritesi olan sembol listesi (hacme göre sıralı)
    """
    try:
        # 1. TRADING durumundaki USDT paritelerini al (set → O(1) arama)
        response = http_get(
            f"{SPOT_URL}/api/v3/exchangeInfo",
            timeout=REQUEST_TIMEOUT, attempts=MAX_RETRIES, retry_delay=RETRY_DELAY
        )
        response.raise_for_status()
        data = response.json()

        trading_usdt = {
            s['symbol']
            for s in data['symbols']
            if s['symbol'].endswith('USDT') and s['status'] == 'TRADING'
        }
        logger.info(f"✅ {len(trading_usdt)} USDT paritesi bulundu")

        # 2. TEK çağrı ile tüm 24h hacimleri al (symbol parametresi yok → bulk)
        response = http_get(
            f"{SPOT_URL}/api/v3/ticker/24hr",
            timeout=REQUEST_TIMEOUT, attempts=MAX_RETRIES, retry_delay=RETRY_DELAY
        )
        response.raise_for_status()
        all_tickers = response.json()

        # 3. USDT + TRADING filtresi, stablecoin hariç, minimum hacim eşiği uygula
        usdt_tickers = [
            (t['symbol'], float(t['quoteVolume']))
            for t in all_tickers
            if t['symbol'] in trading_usdt
            and float(t['quoteVolume']) >= MIN_QUOTE_VOLUME
            and t['symbol'][:-4] not in STABLECOIN_BASES
        ]

        result = [symbol for symbol, _ in sorted(usdt_tickers, key=lambda x: x[1], reverse=True)]

        logger.info(f"✅ {len(result)} likit sembol bulundu (min hacim: ${MIN_QUOTE_VOLUME:,})")
        return result

    except DeadlineExceeded:
        raise
    except Exception as e:
        logger.error("Symbol discovery failed: %s", type(e).__name__)
        return []


def get_futures_symbols() -> List[str]:
    """Only trading USDT-margined perpetuals; never substitute spot symbols."""
    try:
        def read(path):
            response = http_get(FUTURES_URL + path, timeout=REQUEST_TIMEOUT,
                                attempts=MAX_RETRIES, retry_delay=RETRY_DELAY)
            response.raise_for_status()
            return response.json()
        info = read('/fapi/v1/exchangeInfo')
        allowed = {s['symbol'] for s in info['symbols']
                   if s.get('status') == 'TRADING' and s.get('contractType') == 'PERPETUAL'
                   and s.get('quoteAsset') == 'USDT' and s.get('marginAsset') == 'USDT'
                   and s.get('baseAsset') not in STABLECOIN_BASES
                   and s['symbol'].endswith('USDT')}
        liquid = {}
        for ticker in read('/fapi/v1/ticker/24hr'):
            if ticker['symbol'] not in allowed:
                continue
            volume = float(ticker['quoteVolume'])
            if isfinite(volume) and volume >= MIN_QUOTE_VOLUME:
                liquid[ticker['symbol']] = volume
        return sorted(liquid, key=lambda symbol: (-liquid[symbol], symbol))
    except DeadlineExceeded:
        raise
    except Exception as exc:
        logger.error('Futures symbol discovery failed: %s', type(exc).__name__)
        return []


def fetch_klines(symbol: str, interval: str, limit: int = CANDLE_LIMIT, *, raise_on_history_gap: bool = False, market=SPOT) -> Optional[pd.DataFrame]:
    """
    Belirtilen sembol ve timeframe için kline (mum) verilerini çeker.
    
    Args:
        symbol: Trading sembolü (örn: "BTCUSDT")
        interval: Timeframe (örn: "15m", "1h", "4h", "1d")
        limit: Çekilecek mum sayısı
        
    raise_on_history_gap lets the job report missing bars separately from upstream failures.

    Returns:
        Mum verilerini içeren DataFrame veya hata durumunda None
        
    DataFrame kolonları:
        - open_time: Mumun açılış zamanı (datetime)
        - open: Açılış fiyatı
        - high: En yüksek fiyat
        - low: En düşük fiyat
        - close: Kapanış fiyatı
        - volume: İşlem hacmi
        - close_time: Mumun kapanış zamanı (datetime)
    """
    require_binance_market(market)
    endpoint = '/api/v3/klines' if market == SPOT else '/fapi/v1/klines'
    base_url = SPOT_URL if market == SPOT else FUTURES_URL
    durations = {'15m': 900000, '1h': 3600000, '4h': 14400000, '1d': 86400000}
    if type(limit) is not int or not 1 <= limit <= 10000 or interval not in durations:
        raise ValueError('Invalid history limit or unsupported interval')
    # Freeze the cutoff across pages/retries. A candle closing during fetch
    # belongs to the next run, not to a partially newer history snapshot.
    current_time = pd.Timestamp.now(tz=timezone.utc).floor('ms')
    cutoff_ms = current_time.value // 1_000_000

    try:
        data = []
        end_time = cutoff_ms - 1
        closed_count = 0
        while closed_count < limit:
            page_size = min(KLINE_PAGE_LIMIT, limit - closed_count + 1)
            response = http_get(base_url + endpoint, params={
                'symbol': symbol, 'interval': interval, 'limit': page_size,
                'endTime': int(end_time)}, timeout=REQUEST_TIMEOUT, attempts=MAX_RETRIES, retry_delay=RETRY_DELAY)
            response.raise_for_status()
            page = response.json()
            if not page:
                break
            if not isinstance(page, list) or len(page) > page_size:
                raise ValueError('Invalid kline page')
            opens = [int(row[0]) for row in page]
            if len(set(opens)) != len(opens) or max(opens) > end_time:
                raise ValueError('Duplicate or non-progressing kline page')
            data.extend(page)
            closed_count += sum(int(row[6]) < cutoff_ms for row in page)
            end_time = min(opens) - 1
            if len(page) < page_size:
                break

        if not data or len(data) == 0:
            logger.warning(f"⚠️ {symbol} için veri boş")
            return None

        # DataFrame oluştur
        df = pd.DataFrame(
            data,
            columns=[
                "open_time", "open", "high", "low", "close", "volume",
                "close_time", "quote_asset_volume", "number_of_trades",
                "taker_buy_base_asset_volume", "taker_buy_quote_asset_volume", "ignore"
            ]
        )

        # Timestamp dönüşümleri (UTC)
        df["open_time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
        df["close_time"] = pd.to_datetime(df["close_time"], unit="ms", utc=True)
        if df[['open_time', 'close_time']].isna().any().any():
            raise ValueError('Missing candle timestamp')

        # Sayısal kolonları float'a çevir
        numeric_columns = ["open", "high", "low", "close", "volume"]
        for col in numeric_columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)

        # Son mum incomplete olabilir, onu çıkar
        # (close_time şu andan küçük olanları al)
        df = df[df["close_time"] < current_time]
        df = df.sort_values('open_time').tail(limit)
        if (not np.isfinite(df[numeric_columns].to_numpy()).all() or
                (df[['open', 'high', 'low', 'close']] <= 0).any().any() or
                (df['volume'] < 0).any() or
                (df['low'] > df[['open', 'close']].min(axis=1)).any() or
                (df['high'] < df[['open', 'close']].max(axis=1)).any()):
            raise ValueError('Invalid closed OHLCV history')
        duration = pd.Timedelta(milliseconds=durations[interval])
        steps = df['open_time'].diff().iloc[1:]
        if (df['open_time'].duplicated().any() or
                not steps.ge(duration).all() or not (steps % duration).eq(pd.Timedelta(0)).all() or
                not (df['close_time'] - df['open_time']).eq(duration - pd.Timedelta(milliseconds=1)).all()):
            raise ValueError('Malformed candle interval')
        if steps.gt(duration).any():
            missing = int((steps / duration - 1).sum())
            raise HistoryGapError(f'missing_closed_candles count={missing}')

        # Gereksiz kolonları kaldır
        df = df[["open_time", "open", "high", "low", "close", "volume", "close_time"]]

        # Index'i open_time olarak ayarla
        df.set_index("open_time", inplace=True)
        df = df.sort_index()

        logger.debug(f"✅ {symbol} - {interval}: {len(df)} mum çekildi")
        return df

    except DeadlineExceeded:
        raise
    except HistoryGapError as e:
        logger.warning('History rejected: symbol=%s timeframe=%s outcome=history_gap reason=%s',
                       symbol, interval, str(e))
        if raise_on_history_gap:
            raise
        return None
    except Exception as e:
        # Only our fixed validation reasons are safe to log; upstream exceptions
        # can contain request URLs or other unbounded external content.
        reasons = {'Invalid kline page', 'Duplicate or non-progressing kline page',
                   'Missing candle timestamp', 'Invalid closed OHLCV history', 'Malformed candle interval'}
        reason = str(e) if type(e) is ValueError and str(e) in reasons else 'upstream_or_decode_failure'
        logger.error('Kline history failed: symbol=%s timeframe=%s reason=%s error=%s',
                     symbol, interval, reason, type(e).__name__)
        return None
