#!/usr/bin/env python3
"""
Kripto Teknik Analiz Botu - Ana Giriş Noktası

Kullanım:
    python main.py --timeframe 15m
    python main.py --timeframe 1h
    python main.py --timeframe 4h
    python main.py --timeframe 1d
    python main.py --timeframe all
"""

import sys
import logging
import argparse
from datetime import datetime

from config import TIMEFRAMES
from repository import get_top_signals_by_strength
from runner import execute_run, DEFAULT_RUN_SECONDS

logger = logging.getLogger(__name__)


def parse_arguments():
    """
    Komut satırı argümanlarını parse eder.
    
    Returns:
        Parsed arguments
    """
    parser = argparse.ArgumentParser(
        description='Kripto Teknik Analiz Botu - Binance Spot / USDT Perpetual',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Örnekler:
  python main.py --timeframe 15m    # Sadece 15 dakikalık timeframe
  python main.py --timeframe 1h     # Sadece 1 saatlik timeframe
  python main.py --timeframe all    # Tüm timeframe'ler (15m, 1h, 4h, 1d)
  
Not:
  - Program bir kere çalışır ve sonlanır (sonsuz döngü yok)
  - Zamanlamayı cron veya benzeri araçlarla yapın
  - MongoDB URI'yi .env dosyasında tanımlayın
        """
    )
    
    parser.add_argument(
        '--timeframe',
        type=str,
        required=True,
        choices=['15m', '1h', '4h', '1d', 'all'],
        help='İşlenecek timeframe (15m, 1h, 4h, 1d veya all)'
    )
    
    parser.add_argument(
        '--show-top',
        type=int,
        default=10,
        help='İşlem sonunda en güçlü N sinyali göster (varsayılan: 10)'
    )
    
    parser.add_argument('--market', choices=['spot', 'usdt_perpetual'], default='spot')
    return parser.parse_args()


def show_top_signals(limit: int = 10):
    """
    En güçlü sinyalleri ekrana yazdırır.
    
    Args:
        limit: Gösterilecek maksimum sinyal sayısı
    """
    try:
        top_signals = get_top_signals_by_strength(limit=limit)
        
        if not top_signals:
            logger.info("Henüz sinyal bulunamadı")
            return

        logger.info(f"Top {len(top_signals)} sinyal:")
        for i, sig in enumerate(top_signals, 1):
            symbol = sig.get('symbol', 'N/A')
            timeframe = sig.get('timeframe', 'N/A')
            direction = sig.get('direction', 'N/A')
            strength = sig.get('strength', 0)
            price = sig.get('price', 0)
            reasons = ', '.join(sig.get('reason', []))
            logger.info(f"  {i}. {symbol} {timeframe} {direction} {strength}% ${price:.4f} | {reasons}")
        
    except Exception as e:
        logger.error(f"❌ Top sinyal gösterme hatası: {e}")


def main():
    try:
        args = parse_arguments()
        report = execute_run(args.timeframe, market=args.market, show_top=(
            lambda: show_top_signals(limit=args.show_top)) if args.show_top > 0 else None)
        return 0 if report['status'] == 'ok' else 1
    except KeyboardInterrupt:
        return 130
    except SystemExit as exc:
        return exc.code


def handler(event: dict, context) -> dict:
    timeframe = event.get('timeframe') if isinstance(event, dict) else None
    timeframe = timeframe.strip() if isinstance(timeframe, str) else timeframe
    seconds = DEFAULT_RUN_SECONDS
    if context is not None:
        seconds = min(seconds, max(0, context.get_remaining_time_in_millis() / 1000 - 2))
    market = event.get('market', 'spot') if isinstance(event, dict) else 'spot'
    return execute_run(timeframe, seconds=seconds, market=market)


if __name__ == '__main__':
    sys.exit(main())
