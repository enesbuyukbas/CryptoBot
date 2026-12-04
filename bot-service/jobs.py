import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass
from math import isfinite
from datetime import datetime, timezone, timedelta

from config import MAX_WORKERS, CANDLE_LIMIT, SPOT_URL, REQUEST_TIMEOUT, CLOSED_SIGNAL_RETENTION_SECONDS, MAX_RETRIES, RETRY_DELAY
from binance_client import get_spot_symbols, fetch_klines, HistoryGapError
from indicators import add_indicators
from indicator_policy import minimum_history_bars
from signals import generate_signal
from repository import save_signal_if_new, get_db
from runtime_schema import legacy_writes_blocked
from http_client import get as http_get
from work_budget import WorkBudget, DeadlineExceeded, checkpoint
from market_contract import SPOT, require_binance_market
from binance_client import get_futures_symbols

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SymbolResult:
    status: str
    candle_closed_at: str | None = None


def process_single_symbol(symbol, timeframe, *, writer=None, market=SPOT):
    require_binance_market(market)
    if market != SPOT and writer is None:
        raise ValueError('Futures requires a market-isolated writer')
    try:
        checkpoint()
        minimum = minimum_history_bars(timeframe)
        options = {} if market == SPOT else {'market': market}
        df = fetch_klines(symbol, timeframe, limit=CANDLE_LIMIT, raise_on_history_gap=True, **options)
        if df is None:
            return SymbolResult('upstream_error')
        if len(df) < minimum:
            return SymbolResult('insufficient_history')
        checkpoint()
        df = add_indicators(df, timeframe=timeframe)
        if df is None:
            return SymbolResult('calculation_error')
        checkpoint()
        signal = generate_signal(df, symbol, timeframe, strict=True)
        candle = df.iloc[-1]['close_time'].isoformat()
        checkpoint()
        if signal is None:
            return SymbolResult('no_signal', candle)
        if writer is not None:
            return SymbolResult(writer(signal, df), candle)
        if not save_signal_if_new(signal):
            return SymbolResult('persistence_error', candle)
        return SymbolResult('signal', candle)
    except HistoryGapError:
        return SymbolResult('history_gap')
    except DeadlineExceeded:
        return SymbolResult('deadline')
    except Exception as exc:
        logger.error('Symbol processing failed: symbol=%s timeframe=%s error=%s', symbol, timeframe, type(exc).__name__)
        return SymbolResult('calculation_error')


def run_job_for_timeframe(timeframe, *, budget=None, writer=None, market=SPOT):
    require_binance_market(market)
    if market != SPOT and writer is None:
        raise ValueError('Futures requires a market-isolated writer')
    options = {} if market == SPOT else {'market': market}
    budget = budget or WorkBudget(240)
    with budget.activate():
        symbols = get_spot_symbols() if market == SPOT else get_futures_symbols()
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        return dict(timeframe=timeframe, status='error', total=0, successful=0,
                    failed=1, signals_found=0, skipped=0, counts={'discovery_error': 1},
                    latest_candle_closed_at=None, oldest_candle_closed_at=None)
    pending, counts, candles = {}, Counter(), []
    iterator = iter(symbols)
    submitted = 0
    pool = ThreadPoolExecutor(max_workers=MAX_WORKERS)

    def work(symbol):
        try:
            with budget.activate():
                return process_single_symbol(symbol, timeframe, writer=writer, **options) if writer else process_single_symbol(symbol, timeframe)
        except DeadlineExceeded:
            return SymbolResult('deadline')

    def admit():
        nonlocal submitted
        while len(pending) < MAX_WORKERS and budget.remaining() > 1:
            symbol = next(iterator, None)
            if symbol is None:
                break
            pending[pool.submit(work, symbol)] = symbol
            submitted += 1

    try:
        admit()
        while pending:
            done, _ = wait(pending, timeout=budget.remaining(), return_when=FIRST_COMPLETED)
            if not done:
                budget.cancelled.set()
                break
            for future in done:
                pending.pop(future)
                try:
                    result = future.result()
                except Exception:
                    result = SymbolResult('calculation_error')
                counts[result.status] += 1
                if result.candle_closed_at and result.status in ('signal', 'no_signal'):
                    candles.append(result.candle_closed_at)
            admit()
    finally:
        # Do not return with worker writes still running. Cancellation prevents
        # subsequent operations; already-started I/O must finish/timeout.
        pool.shutdown(wait=True, cancel_futures=True)
    for future in pending:
        if future.cancelled():
            counts['deadline'] += 1
        else:
            try:
                result = future.result()
                counts[result.status] += 1
                if result.candle_closed_at and result.status in ('signal', 'no_signal'):
                    candles.append(result.candle_closed_at)
            except Exception:
                counts['calculation_error'] += 1
    successful = counts['signal'] + counts['no_signal']
    skipped = len(symbols) - submitted
    failed = sum(counts.values()) - successful
    status = 'ok' if successful == len(symbols) else ('partial' if successful else 'error')
    return dict(timeframe=timeframe, status=status, total=len(symbols), successful=successful,
                failed=failed, signals_found=counts['signal'], skipped=skipped, counts=dict(counts),
                latest_candle_closed_at=max(candles) if candles else None,
                oldest_candle_closed_at=min(candles) if candles else None)


def run_job_for_all_timeframes(timeframes, *, budget=None, writer=None, market=SPOT):
    require_binance_market(market)
    if market != SPOT and writer is None:
        raise ValueError('Futures requires a market-isolated writer')
    options = {} if market == SPOT else {'market': market}
    # Outcome checking belongs to the shared entrypoint, exactly once per run.
    budget = budget or WorkBudget(240)
    results = {}
    for timeframe in timeframes:
        if budget.remaining() <= 1:
            results[timeframe] = {'status': 'error', 'reason': 'deadline', 'successful': 0}
            continue
        try:
            results[timeframe] = run_job_for_timeframe(timeframe, budget=budget, writer=writer, **options) if writer else run_job_for_timeframe(timeframe, budget=budget)
        except DeadlineExceeded:
            results[timeframe] = {'status': 'error', 'reason': 'deadline', 'successful': 0}
        except Exception as exc:
            results[timeframe] = {'status': 'error', 'reason': type(exc).__name__, 'successful': 0}
    return results


# ================== TP/SL SONUÇ TAKİBİ ==================

def check_signal_outcomes() -> dict:
    """
    Açık sinyallerin TP/SL durumunu kontrol eder.
    Her bot çalışmasında bir kez çağrılmalıdır.

    - tp_hit / sl_hit henüz set edilmemiş sinyalleri sorgular
    - Binance toplu fiyat endpoint'i ile tek istekte tüm fiyatları çeker
    - TP öncelikli elif mantığıyla tp_hit ve sl_hit'in aynı anda True olması engellenir

    Returns:
        {"checked": int, "tp_hits": int, "sl_hits": int, "still_open": int}
    """
    checkpoint()
    db = get_db()
    if legacy_writes_blocked(db):
        raise RuntimeError('Legacy outcome writer disabled after migration')
    now = datetime.now(timezone.utc)

    open_signals = list(db.signals.find({
        "tp_hit": None,
        "sl_hit": None,
        "target_price": {"$ne": None},
        "stop_loss": {"$ne": None}
    }))

    if not open_signals:
        logger.info("📊 Outcome check: Açık sinyal yok")
        return {"status": "ok", "checked": 0, "tp_hits": 0, "sl_hits": 0, "still_open": 0}

    unique_symbols = list({s["symbol"] for s in open_signals})
    logger.info(f"📊 Outcome check: {len(open_signals)} açık sinyal | {len(unique_symbols)} benzersiz sembol")

    # Parametre göndermeden tüm fiyatları çek — Binance tüm sembolleri döner
    response = None
    price_map: dict = {}
    try:
        response = http_get(
            f"{SPOT_URL}/api/v3/ticker/price",
            timeout=REQUEST_TIMEOUT, attempts=MAX_RETRIES, retry_delay=RETRY_DELAY
        )
        response.raise_for_status()
        price_map = {
            item["symbol"]: float(item["price"])
            for item in response.json()
            if "symbol" in item and "price" in item
        }
        logger.info(f"📊 Outcome check: {len(price_map)} fiyat çekildi")
    except Exception:
        raise

    checked = tp_hits = sl_hits = still_open = 0

    missing = 0
    for signal in open_signals:
        checkpoint()
        symbol = signal.get("symbol")
        current_price = price_map.get(symbol)

        if current_price is None or not isfinite(current_price) or current_price <= 0:
            logger.warning(f"⚠️ {symbol} için fiyat bulunamadı, atlanıyor")
            missing += 1
            continue

        checked += 1
        direction = signal["direction"]
        tp = signal["target_price"]
        sl = signal["stop_loss"]

        # TP öncelikli — elif kullanarak tp_hit ve sl_hit'in aynı anda True olması engellenir
        if direction == "BUY":
            if current_price >= tp:
                tp_hit, sl_hit = True, False
            elif current_price <= sl:
                tp_hit, sl_hit = False, True
            else:
                tp_hit, sl_hit = False, False
        elif direction == "SELL":
            if current_price <= tp:
                tp_hit, sl_hit = True, False
            elif current_price >= sl:
                tp_hit, sl_hit = False, True
            else:
                tp_hit, sl_hit = False, False
        else:
            continue

        if tp_hit or sl_hit:
            closed_retention = CLOSED_SIGNAL_RETENTION_SECONDS.get(signal["timeframe"], 30 * 86400)
            db.signals.update_one(
                {"_id": signal["_id"], "tp_hit": None, "sl_hit": None},
                {"$set": {
                    "tp_hit": tp_hit,
                    "sl_hit": sl_hit,
                    "outcome_price": current_price,
                    "outcome_checked_at": now,
                    "expires_at": now + timedelta(seconds=closed_retention)
                }}
            )
            if tp_hit:
                tp_hits += 1
                logger.info(f"✅ TP | {symbol} - {signal['timeframe']} | {direction} | ${current_price:.4f}")
            else:
                sl_hits += 1
                logger.info(f"❌ SL | {symbol} - {signal['timeframe']} | {direction} | ${current_price:.4f}")
        else:
            still_open += 1
            db.signals.update_one(
                {"_id": signal["_id"], "tp_hit": None, "sl_hit": None},
                {"$set": {"outcome_checked_at": now}}
            )

    logger.info(
        f"📊 Outcome check: {checked} kontrol | "
        f"✅ TP: {tp_hits} | ❌ SL: {sl_hits} | ⏳ Açık: {still_open}"
    )
    return {"status": "partial" if missing else "ok", "missing_prices": missing, "method": "legacy_ticker_unverified", "checked": checked, "tp_hits": tp_hits, "sl_hits": sl_hits, "still_open": still_open}
