"""Single-stock BIST research records, initially backed by the shared 1h engine.

This adapter does not calculate a new strategy or vote across timeframes. Only
the existing trend-continuation method is implemented. Other methods must earn
their place through separate tests before any selection policy is introduced.
No network, MongoDB, scheduler, production registration or Binance writes.
"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from bist_observation import validate_observation, stamp

SCHEMA = 'bist-equity-analysis-v1'
METHOD = 'trend_continuation'
BASIS = '1h'


def analysis_id(record):
    body = {k:v for k,v in record.items() if k not in ('analysisId', 'analyzedAt')}
    return hashlib.sha256(json.dumps(body, sort_keys=True, allow_nan=False,
                                    separators=(',', ':')).encode()).hexdigest()


def build_analysis(result):
    """Copy the exact method decision and its evidence at evaluation time."""
    source = result.get('observation')
    if source is None:
        if (result.get('status') != 'blocked' or result.get('venue') != 'bist'
                or result.get('market') != 'equity' or result.get('timeframe') != BASIS
                or not re.fullmatch(r'[A-Z0-9]{3,12}', result.get('symbol', ''))):
            raise ValueError('Expected blocked BIST hourly analysis')
        record = dict(symbol=result['symbol'], analyzedAt=None, candleClosedAt=None,
            sourceObservationId=None, referencePrice=None, indicators={}, indicatorContext={},
            history=None, strategy=None, decision='unavailable', candidate=None,
            unavailableReason=result.get('reason', 'source_unavailable'))
    else:
        validate_observation(source)
        if source['timeframe'] != BASIS or result['status'] != source['decision']:
            raise ValueError('Expected matching 1h BIST decision')
        record = {key:deepcopy(source[key]) for key in ('symbol', 'analyzedAt', 'candleClosedAt',
            'referencePrice', 'indicators', 'history', 'strategy', 'candidate')}
        record.update(sourceObservationId=source['observationId'],
            indicatorContext=deepcopy(source.get('indicatorContext', {})),
            decision={'signal':'signal','no_signal':'no_signal','partial':'unavailable'}[source['decision']],
            unavailableReason=source['history'].get('pendingReason', 'analysis_incomplete')
                if source['decision']=='partial' else None)
    record.update(schema=SCHEMA, venue='bist', market='equity', currency='TRY', basisTimeframe=BASIS,
        scopeKey=f"bist:equity:TRY:{record['symbol']}", publishable=False, outcomeEvidenceAllowed=False,
        scoreMeaning='method_specific_conditions_score_not_probability',
        selectedMethod=METHOD if record['decision']=='signal' else None,
        methods=[dict(id=METHOD, version='shared-engine-v1', decision=record['decision'],
                      candidate=deepcopy(record['candidate']))])
    record['analysisId'] = analysis_id(record)
    return record


def build_equity_snapshot(results, *, generated_at):
    stamp(generated_at)
    records = {}
    for result in results:
        source = result.get('observation', result)
        if source.get('timeframe') != BASIS:
            continue
        record = build_analysis(result)
        if record['analyzedAt'] and datetime.fromisoformat(record['analyzedAt']) > generated_at:
            raise ValueError('Export predates analysis')
        if record['symbol'] in records:
            raise ValueError('Choose one scan per stock; duplicate hourly analysis')
        records[record['symbol']] = record
    counts = Counter(r['decision'] for r in records.values())
    return dict(schema='bist-equity-snapshot-v1', venue='bist', market='equity', currency='TRY',
        basisTimeframe=BASIS, live=False, generatedAt=stamp(generated_at),
        implementedMethods=[METHOD],
        summary=dict(attempted=len(records), **{k:counts[k] for k in ('signal','no_signal','unavailable')}),
        rows=[records[k] for k in sorted(records)])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    source=json.loads(args.results.read_text(encoding='utf-8-sig'))
    snapshot=build_scan_snapshot(source,generated_at=datetime.now(timezone.utc))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    temporary=args.output.with_suffix('.tmp')
    temporary.write_text(json.dumps(snapshot,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    temporary.replace(args.output)
    print(json.dumps(snapshot['summary']))


def build_scan_snapshot(report, *, generated_at):
    """Only a finished scan with one hourly result per member replaces the UI."""
    from bist_analysis import require_member
    universe = report.get('universe', {})
    symbols = universe.get('symbols', [])
    require_member(universe, symbols[0] if symbols else None)
    if report.get('complete') is not True or report.get('stopReason') is not None:
        raise ValueError('Incomplete scan cannot replace dashboard')
    snapshot = build_equity_snapshot(report['results'], generated_at=generated_at)
    if {r['symbol'] for r in snapshot['rows']} != set(symbols):
        raise ValueError('Expected one hourly result for every universe member')
    return snapshot


if __name__=='__main__': main()
