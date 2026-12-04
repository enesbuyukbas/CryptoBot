"""Export validated research decisions for the development-only dashboard.

Default export has no network/database I/O or Binance contract conversion.
Optional --retry-evidence performs read-only Yahoo coverage probes. Re-running
with new analysis results replaces the local snapshot atomically; it does not
rescan stocks or schedule automatic retries.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from bist_observation import validate_observation, stamp
from bist_market_policy import require_bist_timeframe


def build_snapshot(results, *, generated_at, assessments=None):
    rows = {}
    for result in results:
        observation = result.get('observation')
        if observation is None:
            if result.get('status') != 'blocked' or result.get('venue') != 'bist' or result.get('market') != 'equity':
                raise ValueError('Expected isolated BIST analysis results')
            require_bist_timeframe(result['timeframe'])
            row = dict(symbol=result['symbol'], timeframe=result['timeframe'], decision='blocked',
                       observationId=None, analyzedAt=None, candleClosedAt=None,
                       referencePrice=None, direction=None, strength=None, targetPrice=None,
                       stopLoss=None, reasons=[], outcome='not_applicable')
        else:
            validate_observation(observation)
            if result['status'] != observation['decision']:
                raise ValueError('Decision mismatch')
            if datetime.fromisoformat(observation['analyzedAt']) > generated_at:
                raise ValueError('Snapshot predates analysis')
            candidate = observation['candidate']
            row = dict(symbol=observation['symbol'], timeframe=observation['timeframe'],
                       decision='blocked' if observation['decision']=='partial' else observation['decision'], observationId=observation['observationId'],
                       analysisStatus=observation['decision'],
                       availableIndicators={k:v for k,v in observation['indicators'].items() if v is not None},
                       history=observation['history'],
                       analyzedAt=observation['analyzedAt'], candleClosedAt=observation['candleClosedAt'],
                       referencePrice=observation['referencePrice']['value'],
                       direction=candidate['direction'] if candidate else None,
                       strength=candidate['strength'] if candidate else None,
                       targetPrice=candidate['levels']['targetPrice'] if candidate else None,
                       stopLoss=candidate['levels']['stopLoss'] if candidate else None,
                       reasons=candidate['reasons'] if candidate else [],
                       outcome='unverified' if candidate else 'not_applicable')
        key = (row['symbol'], row['timeframe'])
        assessment = (assessments or {}).get(row['observationId'])
        if assessment and row['decision'] == 'signal':
            if (assessment.get('observationId') != row['observationId'] or
                    assessment.get('analysisAt') != row['analyzedAt'] or
                    assessment.get('status') not in ('unverified', 'awaiting_publication')):
                raise ValueError('Invalid outcome assessment')
            row['outcome'] = assessment['status']
            row['outcomeAttemptedAt'] = assessment['attemptedAt']
            row['nextRetryAt'] = assessment['nextRetryAt']
        if key in rows:
            raise ValueError('Duplicate instrument/timeframe; choose a single scan explicitly')
        rows[key] = row
    summary = {}
    for timeframe in ('15m', '1h', '1d'):
        selected = [r for r in rows.values() if r['timeframe'] == timeframe]
        summary[timeframe] = {status: sum(r['decision'] == status for r in selected)
                              for status in ('signal', 'no_signal', 'blocked')}
        summary[timeframe]['attempted'] = len(selected)
    return dict(schema='bist-local-dashboard-v1', venue='bist', market='equity', currency='TRY',
                generatedAt=stamp(generated_at), live=False, summary=summary,
                rows=sorted(rows.values(), key=lambda r: (r['timeframe'], r['symbol'])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--retry-evidence', action='store_true', help='Explicit read-only Yahoo coverage requests; no scheduler')
    args = parser.parse_args()
    source = json.loads(args.results.read_text(encoding='utf-8-sig'))
    now = datetime.now(timezone.utc)
    assessments = None
    if args.retry_evidence:
        from bist_outcome_probe import retry_coverage
        state_path = args.output.with_suffix('.evidence.json')
        previous = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
        assessments = retry_coverage(source['results'], as_of=now, previous=previous)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_state = state_path.with_suffix('.tmp')
        temporary_state.write_text(json.dumps(assessments, allow_nan=False), encoding='utf-8')
        temporary_state.replace(state_path)
    snapshot = build_snapshot(source['results'], generated_at=now, assessments=assessments)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix('.tmp')
    temporary.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temporary.replace(args.output)
    print(json.dumps(snapshot['summary']))


if __name__ == '__main__':
    main()
