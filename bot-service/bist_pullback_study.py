"""Offline candidate comparison, NOT a trade-return backtest or optimizer."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
import json
import logging
from pathlib import Path

from bist_analysis import require_member
from bist_daily_observed import observed_indicators
from bist_hourly_policy import prepare_hourly_research_history
from bist_pullback import evaluate_pullback, SPEC
from bist_reference import ISTANBUL
from signals import generate_signal


def compare(scan, cache):
    now=datetime.fromisoformat(scan['as_of'])
    details=[]; coverage=[]; totals=Counter(); failures=Counter(); sessions=None
    for symbol in scan['universe']['symbols']:
        require_member(scan['universe'],symbol)
        raw={tf:(cache/f'{symbol}-{tf}.json').read_bytes() for tf in ('1h','15m')}
        payload={tf:json.loads(value)['payload'] for tf,value in raw.items()}
        first=datetime.fromtimestamp(payload['1h']['chart']['result'][0]['timestamp'][0],ISTANBUL).date()
        frame,_=prepare_hourly_research_history(payload['1h'],payload['15m'],symbol,
            start=max(date(2023,1,1),first),end=now.astimezone(ISTANBUL).date(),as_of=now,
            publication_delay=timedelta(minutes=15))
        frame=observed_indicators(frame).reset_index(drop=True)
        if sessions is None:
            counts=Counter(t.astimezone(ISTANBUL).date() for t in frame.iloc[199:]['close_time'])
            sessions=sorted(day for day,n in counts.items() if n==7)[-20:]
        indices=[i for i,t in enumerate(frame['close_time']) if i>=199 and t.astimezone(ISTANBUL).date() in sessions]
        coverage.append(dict(symbol=symbol,evaluatedBars=len(indices),
            hashes={tf:hashlib.sha256(value).hexdigest() for tf,value in raw.items()}))
        for i in indices:
            row=frame.iloc[i]
            decision_at=row['close_time']+timedelta(minutes=15)
            pullback=evaluate_pullback(frame.iloc[:i+1],symbol,as_of=decision_at)
            baseline=generate_signal(frame.iloc[max(0,i-19):i+1],symbol,'1h',strict=True)
            direction=baseline['direction'] if baseline else None
            totals['evaluated']+=1
            totals['trend_buy']+=direction=='BUY'; totals['trend_sell']+=direction=='SELL'
            totals['pullback_signal']+=pullback['decision']=='signal'
            totals['pullback_unavailable']+=pullback['decision']=='unavailable'
            for key,passed in pullback['checks'].items():
                if not passed: failures[key]+=1
            if pullback['decision']=='signal':
                totals['both_long' if direction=='BUY' else 'opposite_trend' if direction=='SELL' else 'pullback_only']+=1
            # Save candidates plus the latest per-stock decision for diagnosis.
            if baseline or pullback['decision']=='signal' or i==indices[-1]:
                details.append(dict(symbol=symbol,candleClosedAt=row['close_time'].isoformat(),
                    latestForStock=i==indices[-1],trendCandidate=({k:baseline[k] for k in
                        ('direction','strength','price','stop_loss','target_price','reason')} if baseline else None),
                    pullback=pullback))
        print(symbol,flush=True)
    return dict(spec=SPEC,sourceAsOf=scan['as_of'],sessions=[str(d) for d in sessions],
        coverage=coverage,counts=dict(totals),failedConditions=dict(failures),details=details,
        interpretation='Candidate counts, not independent trades, success rates or returns. Conditions can fail together.',
        limitations=['Current BIST100 membership, not point-in-time membership',
            'Vendor history may have revisions; assumed 15-minute publication delay',
            'Same previously inspected period; not independent validation',
            'No execution model, costs or outcome comparison in this step'],
        productionChanged=False,selectedForDashboard=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('scan','cache-dir','output'):parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args(); logging.disable(logging.CRITICAL)
    result=compare(json.loads(args.scan.read_text(encoding='utf-8-sig')),args.cache_dir)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')


if __name__=='__main__':main()
