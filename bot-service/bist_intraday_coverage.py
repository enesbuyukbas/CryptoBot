"""Read-only intraday source survey, NOT proof of production candle readiness.

Counts 4h candidates only from complete 10:00-14:00 / 14:00-18:00 grids of
15m observations on full sessions. Opening/closing auctions are not included.
Yahoo's hourly grid must not be relabelled as 10:00-aligned hourly candles.
"""
import argparse
from collections import Counter
from datetime import datetime, time, timedelta, timezone
import json
import math
from pathlib import Path
import time as pacing

import requests

from bist_data_probe import summarize, RANGES
from bist_reference import ISTANBUL, KAP_URL, HALF, session_close, parse_kap_bist100
from bist_market_policy import bist_capabilities
from bist_intraday_history import audit_intraday


def inspect_intraday(payload, symbol, interval, *, as_of):
    if interval not in ('15m','1h') or as_of.tzinfo is None:
        raise ValueError('Expected intraday interval and aware clock')
    result = summarize(payload,symbol,interval)
    source = payload['chart']['result'][0]
    if source['meta'].get('dataGranularity') != interval:
        raise ValueError('Unexpected source granularity')
    duration = timedelta(minutes=15 if interval == '15m' else 60)
    cutoff = as_of-timedelta(minutes=15)  # research publication allowance
    quote = source['indicators']['quote'][0]
    valid = set()
    clock_counts = Counter()
    invalid_clocks = Counter()
    nominal_closed = 0
    zero_volume = 0
    days = set()
    for i, timestamp in enumerate(source.get('timestamp', [])):
        start = datetime.fromtimestamp(timestamp,ISTANBUL)
        values = [quote[key][i] for key in ('open','high','low','close','volume')]
        good = all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in values)
        if good:
            o,h,low,c,volume = values
            good = 0 < low <= min(o,c) <= max(o,c) <= h and volume >= 0
        if not good:
            invalid_clocks[start.strftime('%H:%M')] += 1
            continue
        clock_counts[start.strftime('%H:%M')] += 1
        zero_volume += volume == 0
        # Nominal interval completion is NOT a verified exchange bar-close policy.
        if start+duration <= cutoff:
            nominal_closed += 1
            valid.add(start)
        days.add(start.date())
    candidates = 0
    missing_15m_slots = 0
    full_sessions_examined = 0
    if interval == '15m' and source.get('timestamp'):
        day = datetime.fromtimestamp(source['timestamp'][0],ISTANBUL).date()
        last = as_of.astimezone(ISTANBUL).date()
        while day <= last:
            close = session_close(day)
            if close is not None and day not in HALF:
                full_sessions_examined += 1
                for hour in (10,14):
                    start = datetime.combine(day,time(hour),ISTANBUL)
                    slots = [start+timedelta(minutes=15*j) for j in range(16)]
                    if start+timedelta(hours=4) <= cutoff:
                        missing = sum(slot not in valid for slot in slots)
                        missing_15m_slots += missing
                        candidates += missing == 0
            day += timedelta(days=1)
    result.update(nominally_closed_valid_rows=nominal_closed,
                  meets_1000_row_count_only=nominal_closed >= 1000,
                  valid_zero_volume_rows=zero_volume,
                  valid_local_start_times=dict(clock_counts), invalid_local_start_times=dict(invalid_clocks),
                  distinct_valid_days=len(days), session_continuity_verified=False,
                  four_hour_complete_grid_candidates=candidates if interval=='15m' else None,
                  four_hour_minimum=750, four_hour_ready=False,
                  full_sessions_examined=full_sessions_examined if interval=='15m' else None,
                  missing_or_invalid_15m_grid_slots=missing_15m_slots if interval=='15m' else None)
    if source.get('timestamp'):
        start = datetime.fromtimestamp(source['timestamp'][0], ISTANBUL).date()
        end = as_of.astimezone(ISTANBUL).date()
        if start <= end:
            audit, _ = audit_intraday(payload, symbol, interval, start=start, end=end,
                                     as_of=as_of, publication_delay=timedelta(minutes=15))
            result['continuous_interior_audit'] = audit
    return result


def aggregate(rows, universe_count):
    summary = {'universe_count':universe_count,'requests_completed':len(rows),'production_ready':False,
               'capabilities':bist_capabilities()}
    for interval in ('15m','1h'):
        selected = [r for r in rows if r['interval']==interval]
        good = [r for r in selected if 'error_type' not in r]
        counts = [r['nominally_closed_valid_rows'] for r in good]
        summary[interval] = {'attempted':len(selected),'source_success':len(good),
            'meets_1000_row_count_only':sum(r['meets_1000_row_count_only'] for r in good),
            'min_nominal_closed_rows':min(counts,default=None),'max_nominal_closed_rows':max(counts,default=None),
            'symbols_with_invalid_rows':sum(r['invalid_rows']>0 for r in good)}
        audits = [r['continuous_interior_audit'] for r in good if 'continuous_interior_audit' in r]
        summary[interval]['continuous_interior_audited'] = len(audits)
        summary[interval]['continuous_interior_complete'] = sum(a['interior_grid_complete'] for a in audits)
        summary[interval]['continuous_interior_complete_with_1000_rows'] = sum(
            a['interior_grid_complete'] and a['accepted_rows'] >= 1000 for a in audits)
    candidates = [r['four_hour_complete_grid_candidates'] for r in rows if r['interval']=='15m' and 'error_type' not in r]
    summary['4h'] = {'status':'excluded_from_bist_scope', 'diagnostic_only':True,
        'source':'15m continuous-session grids, excludes auctions and half days',
        'min_candidates':min(candidates,default=None),'max_candidates':max(candidates,default=None),
        'meets_750_candidate_count':sum(c>=750 for c in candidates),'production_ready':False}
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cache-dir',type=Path,help='Optional local raw snapshots for offline verification')
    args=parser.parse_args()
    now=datetime.now(timezone.utc)
    rows=[]
    with requests.Session() as session:
        session.headers['User-Agent']='CryptoBot-local-research/1.0'
        response=session.get(KAP_URL,timeout=20);response.raise_for_status()
        universe=parse_kap_bist100(response.content.decode('utf-8'),fetched_at=now)
        args.output.parent.mkdir(parents=True,exist_ok=True)
        if args.cache_dir:
            args.cache_dir.mkdir(parents=True,exist_ok=True)
        for symbol in universe['symbols']:
            stop=False
            for interval in ('15m','1h'):
                try:
                    response=session.get('https://query1.finance.yahoo.com/v8/finance/chart/'+symbol+'.IS',
                        params={'interval':interval,'range':RANGES[interval]},timeout=20)
                    response.raise_for_status()
                    payload=response.json()
                    if args.cache_dir:
                        (args.cache_dir/f'{symbol}-{interval}.json').write_text(
                            json.dumps({'fetched_at':datetime.now(timezone.utc).isoformat(),
                                        'payload':payload}),encoding='utf-8')
                    row=inspect_intraday(payload,symbol,interval,as_of=now)
                except requests.HTTPError as exc:
                    row={'symbol':symbol,'interval':interval,'error_type':'HTTPError','http_status':exc.response.status_code}
                    stop=exc.response.status_code in (401,403,429)
                except (ValueError,KeyError,IndexError,TypeError,requests.RequestException) as exc:
                    row={'symbol':symbol,'interval':interval,'error_type':type(exc).__name__}
                rows.append(row)
                args.output.write_text(json.dumps({'as_of':now.isoformat(),'universe':universe,
                    'summary':aggregate(rows,len(universe['symbols'])),'results':rows},indent=2),encoding='utf-8')
                print(len(rows),symbol,interval,row.get('nominally_closed_valid_rows',row.get('error_type')),flush=True)
                if stop: break
                pacing.sleep(.5)
            if stop: break


if __name__=='__main__':
    main()
