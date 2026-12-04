import copy
import unittest
from datetime import timedelta, timezone

from bist_tracking_fixtures import local, observation, evidence, PriceRange
from bist_research_tracking import evaluate_research, session_segments


class BistTrackingTests(unittest.TestCase):
    def test_opening_order_collection_requires_no_execution_bars(self):
        start, end = local(hour=9, minute=40), local(hour=9, minute=55)
        self.assertEqual(session_segments(start, end), [])
        result = evaluate_research(observation(start), evidence(), through=end, evaluated_at=end)
        self.assertEqual(result['checkedThrough'], end.astimezone(timezone.utc).isoformat())
        self.assertEqual(result['phase'], 'market_closed')

    def test_opening_matching_is_still_required(self):
        start, end = local(hour=9, minute=40), local(hour=10)
        result = evaluate_research(observation(start), evidence(), through=end, evaluated_at=end)
        self.assertEqual(result['phase'], 'awaiting_evidence')
        self.assertEqual(result['uncertainInterval']['from'],
                         local(hour=9, minute=55).astimezone(timezone.utc).isoformat())

    def test_weekend_and_overnight_are_not_missing_data(self):
        # Friday close through Monday opening, no eligible trading interval.
        start, end = local(4,18,10), local(7,9,40)
        self.assertEqual(session_segments(start, end), [])
        result = evaluate_research(observation(start), evidence(), through=end, evaluated_at=end)
        self.assertEqual(result['phase'], 'market_closed')

    def test_half_day_ends_at_1240_and_next_holiday_is_closed(self):
        start, end = local(28,10,month=10), local(29,18,month=10)
        half_close = local(28,12,40,month=10)
        result = evaluate_research(observation(start), evidence(PriceRange(start, half_close, 99,101)),
                                   through=end, evaluated_at=end)
        self.assertEqual(result['phase'], 'no_touch')

    def test_first_target_touch_has_interval_not_invented_fill(self):
        start, end = local(), local(minute=15)
        source = observation(); original = copy.deepcopy(source)
        result = evaluate_research(source, evidence(PriceRange(start,end,99,111)), through=end, evaluated_at=end)
        self.assertEqual(result['phase'], 'target_range_touch')
        self.assertIsNone(result['touchAt'])
        self.assertIsNone(result['fillPrice'])
        self.assertFalse(result['performanceEligible'])
        self.assertFalse(result['publishable'])
        self.assertEqual(source, original)

    def test_stop_and_sell_direction_are_distinct(self):
        for direction, low, high, expected in (
            ('BUY',94,101,'stop_range_touch'), ('SELL',89,101,'target_range_touch'),
            ('SELL',99,106,'stop_range_touch')):
            result = evaluate_research(observation(direction=direction),
                evidence(PriceRange(local(),local(minute=15),low,high)),
                through=local(minute=15),evaluated_at=local(minute=15))
            self.assertEqual(result['phase'], expected)

    def test_double_touch_is_ambiguous(self):
        result = evaluate_research(observation(), evidence(PriceRange(local(),local(minute=15),94,111)),
            through=local(minute=15),evaluated_at=local(minute=15))
        self.assertEqual(result['phase'], 'ambiguous_range_touch')

    def test_missing_prefix_blocks_later_touch(self):
        result = evaluate_research(observation(), evidence(PriceRange(local(minute=5),local(minute=15),99,111)),
            through=local(minute=15),evaluated_at=local(minute=15))
        self.assertEqual(result['phase'], 'awaiting_evidence')

    def test_range_crossing_analysis_start_requires_finer_touch_evidence(self):
        result = evaluate_research(observation(local(minute=5)), evidence(PriceRange(local(),local(minute=15),99,111)),
            through=local(minute=15),evaluated_at=local(minute=15))
        self.assertEqual(result['phase'], 'awaiting_finer_evidence')

    def test_range_crossing_requested_end_cannot_locate_touch(self):
        result = evaluate_research(observation(), evidence(PriceRange(local(),local(minute=15),99,111)),
            through=local(minute=5),evaluated_at=local(minute=15))
        self.assertEqual(result['phase'], 'awaiting_finer_evidence')

    def test_adjusted_synthetic_or_interior_evidence_is_rejected(self):
        for changes in ({'includes_auctions':False}, {'observed_unadjusted':False},
                        {'market':'spot'}, {'symbol':'BIMAS'}, {'currency':'USDT'}):
            with self.assertRaises(ValueError):
                evaluate_research(observation(),evidence(**changes),through=local(minute=15),evaluated_at=local(minute=15))

    def test_invalid_future_overlapping_and_outside_session_ranges(self):
        cases = [(PriceRange(local(),local(minute=20),99,101),),
                 (PriceRange(local(),local(minute=10),99,101),PriceRange(local(minute=5),local(minute=15),99,101)),
                 (PriceRange(local(hour=9,minute=30),local(),99,101),),
                 (PriceRange(local(),local(minute=15),float('nan'),101),)]
        for ranges in cases:
            with self.assertRaises(ValueError):
                evaluate_research(observation(),evidence(*ranges),through=local(minute=15),evaluated_at=local(minute=15))

    def test_no_signal_never_becomes_a_tracked_opportunity(self):
        result = evaluate_research(observation(has_signal=False),evidence(),through=local(minute=15),evaluated_at=local(minute=15))
        self.assertEqual(result['phase'], 'not_applicable')

    def test_out_of_calendar_and_future_clock_fail_closed(self):
        with self.assertRaises(ValueError):
            session_segments(local(),local().replace(year=2027))
        with self.assertRaises(ValueError):
            evaluate_research(observation(),evidence(),through=local(minute=15),evaluated_at=local())
