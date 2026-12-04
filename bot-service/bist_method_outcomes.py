"""Offline, delayed-entry outcome models for fixed hourly BIST candidates.

Same-session results are OHLC simulations, never verified fills. Multi-session
positions reaching an auction boundary are censored; interior bars do not prove
their outcomes. Unknown positions reserve the slot until the planned deadline.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
import json
import logging
from pathlib import Path

from bist_analysis import require_member
from bist_daily_observed import observed_indicators
from bist_daily_strategy_study import metrics
from bist_hourly_policy import prepare_hourly_research_history
from bist_intraday_history import prepare_intraday_history
from bist_reference import ISTANBUL
from bist_trade_clock import plan_trade, liquidation_time

SPEC=dict(version='bist-hourly-method-outcomes-v1',publicationDelayMinutes=15,
    profiles=['intraday','short_swing'],maximumSessions={'intraday':1,'short_swing':3},
    commissionBpsEachSide=10,slippageBpsEachSide=[5,15,30],
    levels='original signal stop and target frozen; never reanchored to simulated fill',
    entry='first 15m open after publication; cancel deviation >1 signal ATR or fill outside stop/target',
    ambiguity='stop first if both levels touched',
    portfolio='one position per symbol and method; no shared capital; unresolved positions reserve until deadline',
    auctionPolicy='unresolved as soon as holding requires unobserved auction coverage',optimization=False)


def simulate_candidates(frame, candidates, profile, slip_bps):
    rows={r['source_start']:r for r in frame.to_dict('records')}
    counts=Counter(candidates=len(candidates)); records=[]; occupied_until=None
    slip=slip_bps/10000; fee=.001
    for candidate in sorted(candidates,key=lambda c:c['signalAt']):
        signal_at=datetime.fromisoformat(candidate['signalAt'])
        plan=plan_trade(signal_at,profile)
        if plan['status']!='planned': counts['too_late']+=1;continue
        entry_at=plan['entryNotBefore']; deadline=plan['exitAt']
        if occupied_until is not None and entry_at<=occupied_until:
            counts['overlap_skipped']+=1;continue
        record=dict(signalAt=candidate['signalAt'],availableAt=plan['availableAt'].isoformat(),
            entryAt=entry_at.isoformat(),deadline=deadline.isoformat(),status='unresolved',
            stopLoss=candidate['stopLoss'],targetPrice=candidate['targetPrice'],
            entryPrice=None,exitPrice=None,netPercent=None,reason=None)
        row=rows.get(entry_at)
        if row is None:
            counts['unresolved_entry']+=1; record['reason']='missing_entry_bar'
            records.append(record); occupied_until=deadline;continue
        fill=float(row['open'])*(1+slip)
        if abs(row['open']-candidate['referencePrice'])>candidate['atr'] or not candidate['stopLoss']<fill<candidate['targetPrice']:
            counts['entry_cancelled']+=1;continue
        counts['entered']+=1; record['entryPrice']=fill
        cursor=entry_at; occupied_until=deadline
        while cursor<=deadline:
            row=rows.get(cursor)
            if row is None:
                record['reason']='missing_bar'; counts['unresolved_missing_bar']+=1;break
            if row['volume']<=0 or row['high']<=row['low']:
                record['reason']='liquidity_unverified'; counts['unresolved_liquidity']+=1;break
            raw=None; reason=None
            if cursor==deadline: raw=row['open'];reason='time_exit'
            elif row['open']<=candidate['stopLoss']: raw=row['open'];reason='gap_stop'
            elif row['open']>=candidate['targetPrice']: raw=row['open'];reason='gap_target'
            elif row['low']<=candidate['stopLoss']:
                raw=candidate['stopLoss']
                reason='ambiguous_stop_first' if row['high']>=candidate['targetPrice'] else 'stop'
            elif row['high']>=candidate['targetPrice']:raw=candidate['targetPrice'];reason='target'
            if raw is not None:
                exit_price=float(raw)*(1-slip)
                record.update(status='closed',reason=reason,exitPrice=exit_price,
                    exitBarStart=cursor.isoformat(),heldSessions=1,
                    netPercent=100*(exit_price*(1-fee)/(fill*(1+fee))-1))
                # Intrabar event time is unknown: no reuse of this bar for entry.
                occupied_until=cursor; counts['closed']+=1;break
            if cursor==liquidation_time(cursor.astimezone(ISTANBUL).date()):
                record['reason']='auction_coverage_missing';counts['unresolved_auction']+=1;break
            cursor+=timedelta(minutes=15)
        records.append(record)
    return records,dict(counts)


def run(study, scan, cache):
    if study['sourceAsOf']!=scan['as_of']:
        raise ValueError('Candidate and source clocks differ')
    now=datetime.fromisoformat(scan['as_of'])
    expected={r['symbol']:r['hashes'] for r in study['coverage']}
    details=[]
    for symbol in scan['universe']['symbols']:
        require_member(scan['universe'],symbol)
        raw={tf:(cache/f'{symbol}-{tf}.json').read_bytes() for tf in ('15m','1h')}
        if any(hashlib.sha256(value).hexdigest()!=expected[symbol][tf] for tf,value in raw.items()):
            raise ValueError('Candidate source changed; rerun candidate study explicitly')
        payload={tf:json.loads(value)['payload'] for tf,value in raw.items()}
        frames={}
        for tf in payload:
            first=datetime.fromtimestamp(payload[tf]['chart']['result'][0]['timestamp'][0],ISTANBUL).date()
            window=dict(start=max(date(2023,1,1),first),end=now.astimezone(ISTANBUL).date(),as_of=now,
                        publication_delay=timedelta(minutes=15))
            frames[tf],_=(prepare_intraday_history(payload[tf],symbol,tf,**window) if tf=='15m' else
                          prepare_hourly_research_history(payload[tf],payload['15m'],symbol,**window))
        hourly=observed_indicators(frames['1h'])
        atr={r['close_time'].isoformat():float(r['atr']) for r in hourly.to_dict('records')}
        candidates={'trend':[],'pullback':[]}
        for item in study['details']:
            if item['symbol']!=symbol:continue
            trend=item['trendCandidate']; pullback=item['pullback']
            if trend and trend['direction']=='BUY':
                candidates['trend'].append(dict(signalAt=item['candleClosedAt'],referencePrice=trend['price'],
                    atr=atr[item['candleClosedAt']],stopLoss=trend['stop_loss'],targetPrice=trend['target_price']))
            if pullback['decision']=='signal':
                candidate=pullback['candidate']
                candidates['pullback'].append(dict(signalAt=item['candleClosedAt'],referencePrice=candidate['referencePrice'],
                    atr=pullback['evidence']['atr'],**{k:candidate['levels'][k] for k in ('stopLoss','targetPrice')}))
        for method,selected in candidates.items():
            for profile in SPEC['profiles']:
                for slip in SPEC['slippageBpsEachSide']:
                    records,counts=simulate_candidates(frames['15m'],selected,profile,slip)
                    details.append(dict(symbol=symbol,method=method,profile=profile,slippageBps=slip,records=records,counts=counts))
    aggregates=[]
    for method in ('trend','pullback'):
        for profile in SPEC['profiles']:
            for slip in SPEC['slippageBpsEachSide']:
                subset=[d for d in details if (d['method'],d['profile'],d['slippageBps'])==(method,profile,slip)]
                records=[r for d in subset for r in d['records']]; counts=Counter()
                for d in subset:counts.update(d['counts'])
                closed=[r for r in records if r['status']=='closed']
                unresolved=sum(r['status']=='unresolved' for r in records)
                aggregates.append(dict(method=method,profile=profile,slippageBps=slip,counts=dict(counts),
                    unresolved=unresolved,closedSubsetMetrics=metrics(closed),
                    fullResultAvailable=unresolved==0,
                    warning='Closed subset is selected by available evidence; not overall strategy performance' if unresolved else None))
    return dict(spec=SPEC,sourceAsOf=scan['as_of'],candidateSpec=study['spec'],
        sessions=study['sessions'],aggregates=aggregates,details=details,productionChanged=False,
        limitations=['Exploratory OHLC models; not verified execution prices or fills',
            'Current universe and previously inspected period; no independent holdout',
            'Short-swing profiles do not use a daily trend filter; only their three-session clock is reused',
            'Original price basis, tick size, price limits and auctions not independently verified',
            'No overall return or win rate may be inferred from a censored subset'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('study','scan','cache-dir','output'):parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args();logging.disable(logging.CRITICAL)
    report=run(json.loads(args.study.read_text()),json.loads(args.scan.read_text()),args.cache_dir)
    report['candidateFileHash']=hashlib.sha256(args.study.read_bytes()).hexdigest()
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8')


if __name__=='__main__':main()
