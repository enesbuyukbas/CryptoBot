"""Audit supplied Yahoo bars against an explicit full-session tracking window.

Never trim the requested window to available data, pad auction gaps, infer
zero-trade periods, or certify split-adjusted vendor prices as original quotes.
The default result is a diagnostic, not outcome evidence. Conversion requires
complete range coverage AND separately verified original price basis.
"""
from datetime import datetime, timedelta, timezone
import math

from bist_data_probe import summarize_chart
from bist_observation import stamp
from bist_reference import ISTANBUL
from bist_research_tracking import PriceRange, SessionEvidence, session_bounds, session_segments

DURATIONS = {'1m': timedelta(minutes=1), '15m': timedelta(minutes=15), '1h': timedelta(hours=1)}


def audit_session_source(payload, symbol, interval, *, start, through, as_of, publication_delay):
    if interval not in DURATIONS:
        raise ValueError('Session evidence requires an intraday interval')
    stamp(start); stamp(through); stamp(as_of)
    if not start <= through <= as_of:
        raise ValueError('Invalid evidence window')
    if not isinstance(publication_delay, timedelta) or publication_delay < timedelta(0):
        raise ValueError('Invalid publication delay')
    summarize_chart(payload, symbol, interval)
    source = payload['chart']['result'][0]
    if source['meta'].get('dataGranularity') != interval:
        raise ValueError('Unexpected evidence granularity')
    quote = source['indicators']['quote'][0]
    required = session_segments(start, through)
    excluded = {key: [] for key in ('invalid', 'zero_volume_unverified', 'unfinished', 'off_grid', 'boundary')}
    ranges = []
    for i, timestamp in enumerate(source['timestamp']):
        left = datetime.fromtimestamp(timestamp, ISTANBUL)
        right = left + DURATIONS[interval]
        if right <= start or left >= through:
            continue
        label = stamp(left)
        aligned = left.second == 0 and left.microsecond == 0 and (
            interval == '1m' or interval == '15m' and left.minute % 15 == 0
            or interval == '1h' and left.minute == 30)
        if not aligned:
            excluded['off_grid'].append(label)
            continue
        bounds = session_bounds(left.date())
        if bounds is None or not bounds[0] <= left < right <= bounds[1]:
            excluded['boundary'].append(label)
            continue
        if right + publication_delay > as_of:
            excluded['unfinished'].append(label)
            continue
        values = [quote[k][i] for k in ('open', 'high', 'low', 'close', 'volume')]
        valid = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)
        if valid:
            o, high, low, close, volume = values
            valid = 0 < low <= min(o, close) <= max(o, close) <= high and volume >= 0
        if not valid:
            excluded['invalid'].append(label)
            continue
        if volume == 0:
            # A vendor placeholder is not proof of no trades in this interval.
            excluded['zero_volume_unverified'].append(label)
            continue
        ranges.append(PriceRange(left.astimezone(timezone.utc), right.astimezone(timezone.utc), low, high))
    gaps = []
    for left, right in required:
        cursor = left
        for item in ranges:
            if item.end <= cursor or item.start >= right:
                continue
            if item.start > cursor:
                gaps.append({'from': stamp(cursor), 'to': stamp(item.start)})
            cursor = min(right, item.end)
        if cursor < right:
            gaps.append({'from': stamp(cursor), 'to': stamp(right)})
    # An absent bar cannot be overdue until its complete grid interval plus
    # the caller's publication allowance has elapsed. This also covers bars
    # missing entirely from the payload, not just rows marked unfinished.
    duration = int(DURATIONS[interval].total_seconds())
    offset = 1800 if interval == '1h' else 0
    available_at = (as_of - publication_delay).timestamp()
    mature_through = datetime.fromtimestamp(
        math.floor((available_at - offset) / duration) * duration + offset,
        timezone.utc)
    missing, waiting = [], []
    for gap in gaps:
        left, right = datetime.fromisoformat(gap['from']), datetime.fromisoformat(gap['to'])
        boundary = max(left, min(right, mature_through))
        if left < boundary:
            missing.append({'from': stamp(left), 'to': stamp(boundary)})
        if boundary < right:
            waiting.append({'from': stamp(boundary), 'to': stamp(right)})
    report = {'symbol': symbol, 'interval': interval, 'requestedFrom': stamp(start),
              'requestedThrough': stamp(through), 'source': 'yahoo_chart_research',
              'requiredSessionSegments': [{'from': stamp(a), 'to': stamp(b)} for a, b in required],
              'acceptedRanges': len(ranges), 'gaps': gaps, 'excluded': excluded,
              'missingEvidence': missing, 'awaitingPublication': waiting,
              'coverageStatus': 'incomplete' if missing else 'awaiting_publication' if waiting else 'complete',
              'publicationDelaySeconds': publication_delay.total_seconds(),
              'rangeCoverageComplete': not gaps, 'priceBasisVerified': False,
              'outcomeEvidenceReady': False, 'productionReady': False}
    return tuple(ranges), report


def prepare_session_evidence(payload, symbol, interval, *, price_basis_verified=False, **window):
    """Explicit conversion gate; verification cannot be inferred from OHLC shape.

    The caller must establish corporate-action/original-price equivalence
    independently. No Yahoo caller currently enables this attestation.
    """
    ranges, report = audit_session_source(payload, symbol, interval, **window)
    if price_basis_verified is not True:
        raise ValueError('Original price basis has not been independently verified')
    if not report['rangeCoverageComplete']:
        raise ValueError('Source does not cover the requested exchange session')
    evidence = SessionEvidence(symbol, ranges, 'yahoo_chart_research',
                               includes_auctions=True, observed_unadjusted=True)
    report.update(priceBasisVerified=True, outcomeEvidenceReady=True)
    return evidence, report
