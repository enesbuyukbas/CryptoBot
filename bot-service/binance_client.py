import time
import logging
import requests
import pandas as pd
import numpy as np
from indicator_policy import KLINE_PAGE_LIMIT
from datetime import datetime, timezone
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
    for attempt in range(MAX_RETRIES):
        try:
            # 1. TRADING durumundaki USDT paritelerini al (set → O(1) arama)
            response = requests.get(
                f"{SPOT_URL}/api/v3/exchangeInfo",
                timeout=REQUEST_TIMEOUT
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
            response = requests.get(
                f"{SPOT_URL}/api/v3/ticker/24hr",
                timeout=REQUEST_TIMEOUT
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

        except Exception as e:
            logger.error(f"❌ Sembol listesi hatası (deneme {attempt + 1}/{MAX_RETRIES}): {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)
            else:
                logger.error("❌ Sembol listesi alınamadı, boş liste döndürülüyor")
                return []


def fetch_klines(symbol: str, interval: str, limit: int = CANDLE_LIMIT) -> Optional[pd.DataFrame]:
    """
    Belirtilen sembol ve timeframe için kline (mum) verilerini çeker.
    
    Args:
        symbol: Trading sembolü (örn: "BTCUSDT")
        interval: Timeframe (örn: "15m", "1h", "4h", "1d")
        limit: Çekilecek mum sayısı
        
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
    endpoint = "/api/v3/klines"
    durations = {'15m': 900000, '1h': 3600000, '4h': 14400000, '1d': 86400000}
    if type(limit) is not int or not 1 <= limit <= 10000 or interval not in durations:
        raise ValueError('Invalid history limit or unsupported interval')
    # Freeze the cutoff across pages/retries. A candle closing during fetch
    # belongs to the next run, not to a partially newer history snapshot.
    current_time = pd.Timestamp.now(tz=timezone.utc).floor('ms')
    cutoff_ms = current_time.value // 1_000_000

    for attempt in range(MAX_RETRIES):
        try:
            data = []
            end_time = cutoff_ms - 1
            closed_count = 0
            while closed_count < limit:
                page_size = min(KLINE_PAGE_LIMIT, limit - closed_count + 1)
                response = requests.get(SPOT_URL + endpoint, params={
                    'symbol': symbol, 'interval': interval, 'limit': page_size,
                    'endTime': int(end_time)}, timeout=REQUEST_TIMEOUT)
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
            if (df['open_time'].duplicated().any() or
                    not df['open_time'].diff().iloc[1:].eq(duration).all() or
                    not (df['close_time'] - df['open_time']).eq(duration - pd.Timedelta(milliseconds=1)).all()):
                raise ValueError('Missing or malformed candle interval')

            # Gereksiz kolonları kaldır
            df = df[["open_time", "open", "high", "low", "close", "volume", "close_time"]]

            # Index'i open_time olarak ayarla
            df.set_index("open_time", inplace=True)
            df = df.sort_index()

            logger.debug(f"✅ {symbol} - {interval}: {len(df)} mum çekildi")
            return df

        except requests.exceptions.RequestException as e:
            logger.warning(f"⚠️ {symbol} - {interval} istekleri hatası (deneme {attempt + 1}/{MAX_RETRIES}): {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)
            else:
                logger.error(f"❌ {symbol} - {interval} için veri çekilemedi")
                return None
                
        except Exception as e:
            logger.error(f"❌ {symbol} - {interval} beklenmeyen hata: {e}")
            return None
