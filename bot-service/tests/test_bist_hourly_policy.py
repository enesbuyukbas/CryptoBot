import copy
from datetime import datetime, timedelta
import unittest

from test_bist_hourly_experiment import fixture, WINDOW
from test_bist_intraday_history import payload
from bist_hourly_policy import prepare_hourly_research_history
from bist_intraday_history import prepare_intraday_history, _grid
from bist_reference import ISTANBUL


def lower_payload(hourly, count=30):
    source = hourly['chart']['result'][0]
    q = source['indicators']['quote'][0]
    small = payload(); s = small['chart']['result'][0]
    s['timestamp'] = [t+900*j for t in source['timestamp'][-count:] for j in range(4)]
    s['indicators']['quote'][0] = {k: [v/4 if k == 'volume' else v
                                     for v in values[-count:] for _ in range(4)]
                                  for k, values in q.items()}
    return small


class HourlyPolicyTests(unittest.TestCase):
    def test_real_suffix_preserves_prices_and_source_and_strict_default(self):
        hourly = fixture(); small = lower_payload(hourly); original = copy.deepcopy((hourly, small))
        frame, report = prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)
        self.assertEqual(len(frame), 1080)
        self.assertFalse(frame['synthetic'].any())
        self.assertEqual(report['hourly_policy']['cross_checked_selected_bars'], 30)
        self.assertEqual(frame.iloc[-1]['close'], hourly['chart']['result'][0]['indicators']['quote'][0]['close'][-1])
        self.assertFalse(frame.attrs['production_ready'])
        self.assertFalse(frame.attrs['complete_session_history'])
        self.assertEqual((hourly, small), original)
        with self.assertRaises(ValueError):
            prepare_intraday_history(hourly, 'THYAO', '1h', **WINDOW)

    def test_exact_1000_allowed_but_999_rejected(self):
        for later in (999, 1000):
            hourly = fixture(later=later); small = lower_payload(hourly)
            if later == 999:
                with self.assertRaises(ValueError):
                    prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)
            else:
                frame, _ = prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)
                self.assertEqual(len(frame), 1000)

    def test_latest_gap_controls_selection_not_first_gap(self):
        hourly = fixture(); small = lower_payload(hourly)
        hourly['chart']['result'][0]['indicators']['quote'][0]['close'][-5] = None
        with self.assertRaises(ValueError):
            prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)

    def test_missing_trailing_bar_not_hidden_by_source_end(self):
        hourly = fixture(); small = lower_payload(hourly)
        source = hourly['chart']['result'][0]; source['timestamp'].pop()
        for values in source['indicators']['quote'][0].values(): values.pop()
        with self.assertRaises(ValueError):
            prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)

    def test_volume_reconstructed_from_observations_with_provenance(self):
        hourly = fixture(); small = lower_payload(hourly)
        hourly['chart']['result'][0]['indicators']['quote'][0]['volume'][-1] = 0
        original = copy.deepcopy((hourly, small))
        frame, report = prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)
        self.assertEqual(frame.iloc[-1]['volume'], 1000)
        self.assertEqual(frame.iloc[-1]['volume_source'], 'sum_of_four_observed_15m_bars')
        evidence = report['hourly_policy']['volume_reconciliations']
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]['original_hourly_volume'], 0)
        self.assertEqual(evidence[0]['source_bar_count'], 4)
        self.assertEqual((hourly, small), original)

    def test_price_conflict_never_repaired(self):
        hourly = fixture(); small = lower_payload(hourly)
        small['chart']['result'][0]['indicators']['quote'][0]['high'][-1] += 2
        with self.assertRaises(ValueError):
            prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)

    def test_incomplete_or_stale_current_volume_evidence_rejected(self):
        hourly = fixture(); small = lower_payload(hourly)
        small['chart']['result'][0]['indicators']['quote'][0]['close'][-1] = None
        with self.assertRaises(ValueError):
            prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)
        small = lower_payload(hourly); s = small['chart']['result'][0]
        s['timestamp'] = s['timestamp'][:-4]
        for k in s['indicators']['quote'][0]: s['indicators']['quote'][0][k] = s['indicators']['quote'][0][k][:-4]
        with self.assertRaises(ValueError):
            prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)

    def test_clean_history_caps_at_2000(self):
        hourly = fixture(); s = hourly['chart']['result'][0]
        for values in s['indicators']['quote'][0].values(): values[-1081] = values[-1082]
        first = datetime.fromtimestamp(s['timestamp'][0], ISTANBUL)
        day = first.date()-timedelta(days=14); extra = []
        while day <= first.date():
            extra.extend(t for t in _grid(day, '1h') if t < first)
            day += timedelta(days=1)
        s['timestamp'] = [int(t.timestamp()) for t in extra]+s['timestamp']
        s['indicators']['quote'][0] = {k: [v[0]]*len(extra)+v for k, v in s['indicators']['quote'][0].items()}
        frame, report = prepare_hourly_research_history(hourly, lower_payload(hourly), 'THYAO', **WINDOW)
        self.assertEqual(len(frame), 2000)
        self.assertGreater(report['hourly_policy']['available_suffix_bars'], 2000)
        self.assertIsNone(report['hourly_policy']['last_defect'])

    def test_historical_off_grid_timestamp_rejected(self):
        hourly = fixture(); small = lower_payload(hourly)
        hourly['chart']['result'][0]['timestamp'][10] += 1
        with self.assertRaises(ValueError):
            prepare_hourly_research_history(hourly, small, 'THYAO', **WINDOW)
