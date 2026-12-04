"""BIST short-horizon research clock, not a live scheduler or fill guarantee.

Prices must be supplied from observed data. The 15-minute source delay is an
explicit modeling assumption, not a measured historical publication timestamp.
"""
from datetime import datetime,time,timedelta
from bist_reference import ISTANBUL, HALF, session_close

PROFILES={
    'intraday':{'signalTimeframe':'15m','contextTimeframe':'1h','maxSessions':1},
    'short_swing':{'signalTimeframe':'1h','contextTimeframe':'1d','maxSessions':3},
}
PUBLICATION_DELAY=timedelta(minutes=15)


def aware(value):
    if not isinstance(value,datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Aware timestamp required')
    return value


def liquidation_time(day):
    """Preplanned last continuous-session quarter-hour OPEN, not a late close."""
    if session_close(day) is None: return None
    return datetime.combine(day,time(12,15) if day in HALF else time(17,45),ISTANBUL)


def available_at(closed_at,delay=PUBLICATION_DELAY):
    aware(closed_at)
    if not isinstance(delay,timedelta) or delay<timedelta(0): raise ValueError('Invalid publication delay')
    return closed_at+delay


def plan_trade(signal_closed_at,profile,delay=PUBLICATION_DELAY):
    if profile not in PROFILES: raise ValueError('Unknown BIST research profile')
    signal=aware(signal_closed_at).astimezone(ISTANBUL)
    day=signal.date(); deadline=liquidation_time(day)
    if deadline is None: return {'status':'non_session'}
    ready=available_at(signal,delay)
    # Earliest 15m execution-grid open after publication; do not use bar close.
    cursor=datetime.combine(day,time(10),ISTANBUL)
    while cursor<ready: cursor+=timedelta(minutes=15)
    if cursor>=deadline: return {'status':'too_late','availableAt':ready}
    sessions=[day]; following=day
    while len(sessions)<PROFILES[profile]['maxSessions']:
        following+=timedelta(days=1)
        if session_close(following) is not None: sessions.append(following)
    return dict(status='planned',signalClosedAt=signal,availableAt=ready,entryNotBefore=cursor,
        exitAt=liquidation_time(sessions[-1]),holdingSessions=sessions,
        executablePriceVerified=False)


def context_as_of(rows,decision_at,delay=PUBLICATION_DELAY):
    """Only context whose closing bar could have been published by decision time."""
    aware(decision_at)
    eligible=[row for row in rows if available_at(row['close_time'],delay)<=decision_at]
    return max(eligible,key=lambda row:row['close_time']) if eligible else None


def execution_coverage(plan,starts):
    """Audit continuous-session execution bars, explicitly excluding auctions.

Complete interior bars still cannot verify an overnight TP/SL path because
opening/closing auctions and original executable price basis are not proven.
"""
    if plan['status']!='planned': return {'status':'not_planned'}
    observed={aware(t).astimezone(ISTANBUL) for t in starts}
    required=[]
    for day in plan['holdingSessions']:
        cursor=datetime.combine(day,time(10),ISTANBUL)
        last=liquidation_time(day)
        while cursor<=last:
            if plan['entryNotBefore']<=cursor<=plan['exitAt']: required.append(cursor)
            cursor+=timedelta(minutes=15)
    missing=[t for t in required if t not in observed]
    overnight=len(plan['holdingSessions'])>1
    return dict(status='missing_interior_bars' if missing else 'auction_evidence_required' if overnight else 'interior_model_ready',
        missingStarts=[t.isoformat() for t in missing],overnight=overnight,
        requiredBars=len(required),verifiedOutcome=False)
