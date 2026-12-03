"""Explicit, read-only BIST100 daily research scan. Never publishes signals.

Uses current KAP membership (not historical membership). Sessions before the
first source row are excluded from the analysis window, not assumed pre-IPO.
Run locally with --output pointing to a private research report directory.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import time

import requests

from bist_daily_audit import audit_daily
from bist_daily_history import prepare_daily_history
from bist_reference import ISTANBUL, KAP_URL, parse_kap_bist100
from indicators import add_indicators
from bist_market_policy import bist_capabilities


def evaluate(payload, symbol, *, as_of, allow_old_single_gap=False):
    kwargs = dict(start=date(2023, 1, 1), end=as_of.astimezone(ISTANBUL).date(),
                  as_of=as_of, publication_delay=timedelta(minutes=15))
    audit = audit_daily(payload, symbol, **kwargs)
    timestamps = payload['chart']['result'][0].get('timestamp', [])
    first = datetime.fromtimestamp(timestamps[0], ISTANBUL).date().isoformat() if timestamps else None
    before = [day for day in audit['missing_sessions'] if first is not None and day < first]
    # Validate the complete source first. Start at its first ROW, not first valid
    # row: leading null candles must not be hidden by this window adjustment.
    if first is not None:
        available_start = max(kwargs['start'], date.fromisoformat(first))
        if available_start <= kwargs['end'] and available_start != kwargs['start']:
            kwargs['start'] = available_start
            audit = audit_daily(payload, symbol, **kwargs)
    result = {**audit, 'first_source_date': first, 'missing_before_first_source_row': len(before),
              'analysis_start': kwargs['start'].isoformat(),
              'history_start_policy': 'first_source_row_within_reviewed_calendar',
              'source_start_is_listing_date': False,
              'status': 'blocked', 'indicator_rows': 0}
    reasons = [key for key in ('missing_sessions', 'invalid_sessions', 'unexpected_sessions', 'adjustment_unknown')
               if audit[key]]
    if audit['valid_closed_rows'] < 750:
        reasons.append('insufficient_history')
    result['reasons'] = reasons
    if reasons and not (allow_old_single_gap and reasons == ['invalid_sessions']):
        return result
    if allow_old_single_gap:
        from bist_gap_policy import prepare_research_history
        try:
            frame = prepare_research_history(payload, symbol, **kwargs)
        except ValueError as exc:
            result['policy_rejection'] = str(exc)
            return result
        result['gap_policy'] = frame.attrs['gap_policy']
    else:
        frame = prepare_daily_history(payload, symbol, **kwargs)
    analyzed = add_indicators(frame, '1d')
    if analyzed is None or analyzed.empty:
        result['reasons'] = ['indicator_failure']
        return result
    # Early rows contain warm-up NaNs; require usable latest indicator values.
    required = ['ema20', 'ema50', 'ema200', 'rsi', 'atr', 'adx', 'plus_di', 'minus_di',
                'macd', 'macd_signal', 'macd_hist', 'roc']
    import math
    if any(key not in analyzed.columns or not math.isfinite(float(analyzed.iloc[-1][key])) for key in required):
        result['reasons'] = ['indicator_failure']
        return result
    estimated = result.get('gap_policy', {}).get('applied', False)
    if estimated:
        result['source_issues'] = list(result['reasons'])
        result['reasons'] = []  # Source defects remain recorded, but are not rejection reasons here.
    result.update(status='indicators_ready_estimated' if estimated else 'indicators_ready', indicator_rows=len(analyzed),
                  anchor_session=frame.attrs['anchor_session'])
    return result


def aggregate(rows, universe_count):
    return {'universe_count': universe_count, 'attempted': len(rows),
            'unattempted': universe_count-len(rows),
            'statuses': dict(Counter(row['status'] for row in rows)),
            'reasons': dict(Counter(reason for row in rows for reason in row.get('reasons', []))),
            'invalid_session_frequency': dict(Counter(day for row in rows for day in row.get('invalid_sessions', []))),
            'production_ready': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--allow-old-single-gap', action='store_true', help='Enable marked research estimates only')
    args = parser.parse_args()
    as_of = datetime.now(timezone.utc)
    session = requests.Session()
    session.headers['User-Agent'] = 'CryptoBot-local-research/1.0'
    response = session.get(KAP_URL, timeout=20)
    response.raise_for_status()
    universe = parse_kap_bist100(response.content.decode('utf-8'), fetched_at=as_of)
    rows = []
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        report = {'as_of': as_of.isoformat(), 'universe': universe, 'capabilities': bist_capabilities(),
                  'summary': aggregate(rows, len(universe['symbols'])), 'results': rows}
        args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')

    for symbol in universe['symbols']:
        try:
            response = session.get('https://query1.finance.yahoo.com/v8/finance/chart/' + symbol + '.IS',
                params={'interval': '1d', 'range': '5y', 'events': 'div,splits'}, timeout=20)
            response.raise_for_status()
            row = evaluate(response.json(), symbol, as_of=as_of, allow_old_single_gap=args.allow_old_single_gap)
        except requests.HTTPError as exc:
            status = exc.response.status_code
            row = {'symbol': symbol, 'status': 'request_error', 'http_status': status}
            rows.append(row)
            save()
            if status in (401, 403, 429):
                print('Stopped on access/rate limit:', status, flush=True)
                break
            print(symbol, row['status'], status, flush=True)
            time.sleep(1)
            continue
        except (ValueError, KeyError, IndexError, TypeError, requests.RequestException) as exc:
            row = {'symbol': symbol, 'status': 'source_error', 'error_type': type(exc).__name__}
        rows.append(row)
        save()
        print(len(rows), symbol, row['status'], row.get('valid_closed_rows', 0), flush=True)
        time.sleep(1)
    print(json.dumps(aggregate(rows, len(universe['symbols']))), flush=True)


if __name__ == '__main__':
    main()
