"""Explicit BIST hourly research policy; not registered in live pipelines.

Use real interior-session bars after the last missing/invalid slot, with the
unchanged 1000-bar minimum and 2000-bar cap. Never estimate a missing price.
Where four observed 15m bars agree on OHLC but disagree on hourly volume,
use their summed volume with provenance. Auction/boundary bars remain excluded.
This subset is not complete exchange-session or TP/SL outcome evidence.
"""
from datetime import datetime

from bist_intraday_history import audit_intraday
from bist_intraday_compare import compare_intervals
from indicator_policy import minimum_history_bars, INDICATOR_HISTORY_BARS

POLICY_VERSION = 'bist-hourly-observed-suffix-volume-evidence-v1'
# Current signal motor's volume filter and ratio use its latest 20 bars.
VOLUME_EVIDENCE_BARS = 20


def prepare_hourly_research_history(hourly, fifteen, symbol, **window):
    audit, frame = audit_intraday(hourly, symbol, '1h', **window)
    if audit['unexpected']:
        raise ValueError('Unexpected hourly source timestamps')
    defects = [datetime.fromisoformat(t) for key in ('missing', 'invalid') for t in audit[key]]
    last_defect = max(defects, default=None)
    suffix = frame if last_defect is None else frame.loc[frame['source_start'] > last_defect]
    minimum = minimum_history_bars('1h')
    if len(suffix) < minimum:
        raise ValueError('Insufficient uninterrupted hourly history after latest defect')
    selected = suffix.tail(INDICATOR_HISTORY_BARS).copy()
    comparison = compare_intervals(fifteen, hourly, symbol, as_of=window['as_of'],
                                   publication_delay=window['publication_delay'])
    evidence = {datetime.fromisoformat(r['source_start']): r for r in comparison['comparisons']
                if r['scope'] == 'interior'}
    # A stale or incomplete 15m payload cannot certify the current volume window.
    recent = list(selected['source_start'].tail(VOLUME_EVIDENCE_BARS))
    if any(t not in evidence or evidence[t]['status'] == 'insufficient_evidence' for t in recent):
        raise ValueError('Incomplete 15m evidence for current hourly volume window')
    selected['volume_source'] = 'yahoo_1h'
    selected['synthetic'] = False
    reconciled = []
    cross_checked = 0
    for index, stamp in zip(selected.index, selected['source_start']):
        record = evidence.get(stamp)
        if record is None or record['status'] == 'insufficient_evidence':
            continue
        cross_checked += 1
        if record['status'] != 'mismatch':
            continue
        if record['fields'] != ['volume']:
            raise ValueError('Unresolved cross-interval hourly price mismatch')
        volume = record['aggregated_15m']['volume']
        reconciled.append({'source_start': stamp.isoformat(),
                           'original_hourly_volume': float(selected.loc[index, 'volume']),
                           'observed_15m_volume_sum': volume, 'source_bar_count': 4})
        selected.loc[index, 'volume'] = volume
        selected.loc[index, 'volume_source'] = 'sum_of_four_observed_15m_bars'
    policy = {'version': POLICY_VERSION, 'minimum_bars': minimum,
              'maximum_bars': INDICATOR_HISTORY_BARS, 'selected_bars': len(selected),
              'available_suffix_bars': len(suffix),
              'last_defect': last_defect.isoformat() if last_defect else None,
              'observed_rows_before_suffix': len(frame)-len(suffix),
              'cross_checked_selected_bars': cross_checked,
              'volume_reconciliations': reconciled, 'synthetic_price_rows': 0,
              'recent_volume_evidence_bars': VOLUME_EVIDENCE_BARS,
              'first_source_start': selected.iloc[0]['source_start'].isoformat(),
              'last_source_start': selected.iloc[-1]['source_start'].isoformat(),
              'selected_interior_grid_complete': True, 'complete_session_history': False,
              'production_ready': False, 'outcome_evidence_allowed': False}
    selected.attrs.update(hourly_policy=policy, production_ready=False,
                          outcome_evidence_allowed=False, complete_session_history=False)
    return selected, {'source_audit': audit, 'hourly_policy': policy}
