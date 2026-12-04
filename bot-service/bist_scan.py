"""One explicit local BIST100 scan: free source reads, no DB or deployment.

The full scan uses one frozen analysis clock, current KAP membership and the
existing research policies. Source failures remain blocked, never no-signal.
Partial/access-limited scans are saved but do not replace the dashboard.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import subprocess
import time

import requests

from bist_analysis import analyze_batch, require_member
from bist_dashboard import build_snapshot
from bist_equity_analysis import build_scan_snapshot
from bist_reference import KAP_URL, parse_kap_bist100
from bist_source_cache import fetch_cached

RANGES = {'15m': '60d', '1h': '2y', '1d': '5y'}


def scan(universe, *, as_of, revision, fetch, checkpoint=lambda report: None,
         allow_old_daily_gap=False, analyze=analyze_batch, equity_only=False, should_stop=lambda: False):
    require_member(universe, universe.get('symbols', [None])[0])
    results = []
    report = dict(as_of=as_of.isoformat(), implementationRevision=revision,
                  universe=universe, complete=False, stopReason=None, results=results,
                  publicationDelaySeconds=900, allowOldDailyGap=allow_old_daily_gap,
                  analysisMode='single_stock_hourly' if equity_only else 'multi_timeframe')
    settings = dict(universe=universe, as_of=as_of, revision=revision,
                    publication_delay=timedelta(minutes=15))
    consecutive_connections = 0
    for symbol in universe['symbols']:
        fifteen = None
        for timeframe in (('15m', '1h') if equity_only else RANGES):
            if should_stop():
                report['stopReason'] = 'execution_budget'
                return report
            stop = False
            try:
                payload = fetch(symbol, timeframe)
                consecutive_connections = 0
                if timeframe == '15m':
                    fifteen = payload
                    if equity_only:
                        # Evidence for hourly volume, not another signal decision.
                        continue
                job = dict(payload=payload, symbol=symbol, timeframe=timeframe,
                           allow_old_daily_gap=allow_old_daily_gap)
                if timeframe == '1h':
                    job['fifteen'] = fifteen
                result = next(iter(analyze([job], **settings)))
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                result = dict(status='blocked', venue='bist', market='equity', symbol=symbol,
                              timeframe=timeframe, errorType='HTTPError', reason='source_http_error', httpStatus=status)
                stop = status in (401, 403, 429)
                if stop:
                    report['stopReason'] = 'source_access_or_rate_limit'
            except requests.RequestException:
                consecutive_connections += 1
                result = dict(status='blocked', venue='bist', market='equity', symbol=symbol,
                              timeframe=timeframe, errorType='RequestException', reason='source_connection_error')
                stop = consecutive_connections >= 3
                if stop:
                    report['stopReason'] = 'repeated_connection_failure'
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                result = dict(status='blocked', venue='bist', market='equity', symbol=symbol,
                              timeframe=timeframe, errorType=type(exc).__name__, reason='source_invalid')
            results.append(result)
            checkpoint(report)
            if stop:
                return report
    report['complete'] = True
    checkpoint(report)
    return report


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cache-dir', required=True, type=Path)
    parser.add_argument('--dashboard', type=Path)
    parser.add_argument('--equity-dashboard', type=Path,
                        help='Export the single-stock hourly local preview after a complete scan')
    parser.add_argument('--allow-old-daily-gap', action='store_true')
    parser.add_argument('--equity-only', action='store_true',
                        help='Analyze only 1h; fetch 15m solely for hourly volume evidence')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    now = datetime.now(timezone.utc)
    with requests.Session() as session:
        session.headers['User-Agent'] = 'CryptoBot-local-research/1.0'
        response = session.get(KAP_URL, timeout=20)
        response.raise_for_status()
        universe = parse_kap_bist100(response.content.decode('utf-8'), fetched_at=now)
        def request_history(symbol, timeframe, query):
            time.sleep(.5)
            response = session.get('https://query1.finance.yahoo.com/v8/finance/chart/' + symbol + '.IS',
                params={'interval':timeframe, **query, 'events':'div,splits'}, timeout=20)
            response.raise_for_status()
            return response.json()
        def fetch(symbol, timeframe):
            return fetch_cached(args.cache_dir, symbol, timeframe,
                now=datetime.now(timezone.utc), request=request_history)
        def checkpoint(report):
            write_json(args.output, report)
            row = report['results'][-1]
            item = row.get('observation', row)
            print(len(report['results']), item['symbol'], item['timeframe'], row['status'], flush=True)
        report = scan(universe, as_of=now, revision=revision, fetch=fetch, checkpoint=checkpoint,
                      allow_old_daily_gap=args.allow_old_daily_gap, equity_only=args.equity_only)
    snapshot = build_snapshot(report['results'], generated_at=datetime.now(timezone.utc))
    if args.dashboard and report['complete']:
        write_json(args.dashboard, snapshot)
    if args.equity_dashboard and report['complete']:
        write_json(args.equity_dashboard,
                   build_scan_snapshot(report, generated_at=datetime.now(timezone.utc)))
    print(json.dumps(dict(complete=report['complete'], stopReason=report['stopReason'], summary=snapshot['summary'])), flush=True)
    if not report['complete']:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
