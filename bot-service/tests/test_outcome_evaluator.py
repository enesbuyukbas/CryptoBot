from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from outcome_evaluator import EVALUATION_VERSION, History, Interval, Trade, evaluate
from signal_contract import ContractError

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = json.loads((ROOT / 'contracts/fixtures/signals.json').read_text(encoding='utf-8'))
START = '2026-12-01T00:02:00.000Z'
MID = '2026-12-01T00:03:00.000Z'
END = '2026-12-01T00:04:00.000Z'
NOW = '2026-12-03T00:00:00.000Z'
DEADLINE = '2026-12-02T00:02:00.000Z'


def initial():
    c = deepcopy(EXAMPLES['open'])
    c['evaluationVersion'] = EVALUATION_VERSION
    return c


def history(*intervals):
    return History('binance', 'spot', 'TESTUSDT', tuple(intervals))


class OutcomeEvaluatorTests(unittest.TestCase):
    def run_eval(self, *items, contract=None, through=END, **kwargs):
        return evaluate(contract or initial(), history(*items), through=through, evaluated_at=NOW, **kwargs)

    def test_first_touch_wins_even_when_current_price_recovers(self):
        c = initial()
        out = self.run_eval(Interval(START, END, (Trade(MID, 95), Trade('2026-12-01T00:03:30.000Z', 110))))
        self.assertEqual(out['status'], 'sl_hit')
        self.assertEqual(out['outcome']['touchPrice'], c['entry']['levels']['stopLoss'])
        self.assertIsNone(out['outcome']['observedPrice'])
        self.assertEqual(c, initial())

    def test_sort_windows_and_trades_before_selecting_first_touch(self):
        out = self.run_eval(Interval(MID, END, (Trade(MID, 95),)),
                            Interval(START, MID, (Trade('2026-12-01T00:02:30.000Z', 108),)))
        self.assertEqual(out['status'], 'tp_hit')

    def test_buy_and_sell_exact_boundary_touches(self):
        for direction in ('BUY', 'SELL'):
            c = initial()
            if direction == 'SELL':
                c = deepcopy(EXAMPLES['sell'])
                c['evaluationVersion'] = EVALUATION_VERSION
            for status, key in (('tp_hit', 'targetPrice'), ('sl_hit', 'stopLoss')):
                with self.subTest(direction=direction, status=status):
                    out = self.run_eval(Interval(c['entry']['observedAt'], END,
                        (Trade(MID, c['entry']['levels'][key]),)), contract=c)
                    self.assertEqual(out['status'], status)

    def test_before_entry_and_at_deadline_are_excluded(self):
        out = self.run_eval(Interval('2026-12-01T00:00:00.000Z', NOW,
            (Trade('2026-12-01T00:01:00.000Z', 110), Trade(DEADLINE, 90))), through=DEADLINE)
        self.assertEqual(out['status'], 'expired')
        self.assertEqual(out['endedAt'], DEADLINE)
        self.assertEqual(out['retentionUntil'], '2026-12-03T00:02:00.000Z')

    def test_entry_timestamp_is_included(self):
        out = self.run_eval(Interval(START, END, (Trade(START, 110),)))
        self.assertEqual(out['endedAt'], START)

    def test_gap_blocks_later_winning_touch_and_can_be_repaired(self):
        later = Interval(MID, END, (Trade(MID, 110),))
        pending = self.run_eval(later)
        self.assertEqual(pending['status'], 'open')
        self.assertEqual(pending['coverage']['gaps'], [{'from': START, 'to': MID}])
        fixed = self.run_eval(Interval(START, MID, (Trade('2026-12-01T00:02:30.000Z', 95),)), later, contract=pending)
        self.assertEqual(fixed['status'], 'sl_hit')

    def test_missing_history_after_deadline_does_not_expire(self):
        out = self.run_eval(through=DEADLINE)
        self.assertEqual(out['status'], 'open')
        self.assertEqual(out['coverage']['status'], 'gap')
        self.assertIsNone(out['retentionUntil'])

    def test_explicit_unrecoverable_gap_is_ambiguous(self):
        out = self.run_eval(Interval(START, END, unrecoverable=True))
        self.assertEqual(out['status'], 'ambiguous')
        self.assertEqual(out['outcome']['reason'], 'unrecoverable_gap')
        self.assertIsNone(out['outcome']['touchPrice'])

    def test_ohlc_without_touch_advances_checkpoint(self):
        out = self.run_eval(Interval(START, END, low=100, high=102))
        self.assertEqual(out['status'], 'open')
        self.assertEqual(out['coverage']['checkedThrough'], END)

    def test_single_touch_ohlc_defers_until_exact_trade_time_available(self):
        out = self.run_eval(Interval(START, END, low=100, high=110))
        self.assertEqual(out['coverage']['status'], 'gap')
        fixed = self.run_eval(Interval(START, END, (Trade(MID, 110),)), contract=out)
        self.assertEqual(fixed['outcome']['touchAt'], MID)

    def test_double_touch_ohlc_is_ambiguous_or_finer_trades_resolve_order(self):
        out = self.run_eval(Interval(START, END, low=90, high=110))
        self.assertEqual(out['outcome']['reason'], 'double_touch')
        ordered = self.run_eval(Interval(START, END, (Trade(MID, 95, 1), Trade(MID, 110, 2))))
        self.assertEqual(ordered['status'], 'sl_hit')

    def test_same_timestamp_without_sequence_is_ambiguous(self):
        out = self.run_eval(Interval(START, END, (Trade(MID, 95), Trade(MID, 110))))
        self.assertEqual(out['status'], 'ambiguous')
        self.assertEqual(out['endedAt'], '2026-12-01T00:03:00.001Z')

    def test_partial_entry_or_deadline_candle_needs_finer_data(self):
        for start, end, through in [('2026-12-01T00:00:00.000Z', END, END), (START, NOW, DEADLINE)]:
            out = self.run_eval(Interval(start, end, low=90, high=110), through=through)
            self.assertEqual(out['status'], 'open')
            self.assertEqual(out['coverage']['status'], 'gap')

    def test_checkpoint_resume_matches_one_pass_and_keeps_initial_fields(self):
        first, second = Interval(START, MID, ()), Interval(MID, END, (Trade(MID, 110),))
        partial = self.run_eval(first, through=MID)
        resumed = self.run_eval(second, contract=partial)
        self.assertEqual(resumed, self.run_eval(first, second))
        for key in ('entry', 'latestObservation', 'validUntil', 'strategy'):
            self.assertEqual(resumed[key], initial()[key])

    def test_terminal_replay_is_unchanged(self):
        closed = self.run_eval(Interval(START, END, (Trade(MID, 95),)))
        self.assertEqual(self.run_eval(contract=closed), closed)

    def test_replacement_checks_prior_touch_before_supersession(self):
        new = initial()
        new['signalId'] = 'b' * 24
        new['strategy']['version'] = 'next-example'
        from signal_contract import observation_id
        new['entry']['analysis']['observationId'] = observation_id(new, new['entry']['analysis'])
        new['latestObservation'] = deepcopy(new['entry']['analysis'])
        new['entry']['observedAt'] = END
        new['publishedAt'] = END
        new['validUntil'] = '2026-12-02T00:04:00.000Z'
        new['coverage']['from'] = END
        out = self.run_eval(Interval(START, END, ()), replacement=new)
        self.assertEqual(out['status'], 'superseded')
        self.assertEqual(out['outcome']['supersededBySignalId'], new['signalId'])
        hit = self.run_eval(Interval(START, END, (Trade(MID, 95),)), replacement=new)
        self.assertEqual(hit['status'], 'sl_hit')
        pending = self.run_eval(replacement=new)
        self.assertEqual(pending['status'], 'open')

    def test_invalid_evidence_is_rejected(self):
        invalid = [Interval(START, END, (Trade(MID, float('nan')),)),
                   Interval(START, END, (Trade(MID, 110, 1), Trade(MID, 90, 1))),
                   Interval(START, END, (Trade(END, 110),)),
                   Interval(START, END, low=110, high=90),
                   Interval(START, '2027-01-01T00:00:00.000Z', ())]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ContractError):
                self.run_eval(item)
        with self.assertRaises(ContractError):
            self.run_eval(Interval(START, END, ()), Interval(MID, END, ()))

    def test_wrong_market_version_and_future_request_rejected(self):
        with self.assertRaises(ContractError):
            evaluate(initial(), History('binance', 'spot', 'WRONGUSDT', ()), through=END, evaluated_at=NOW)
        with self.assertRaises(ContractError):
            self.run_eval(contract=EXAMPLES['open'])
        with self.assertRaises(ContractError):
            self.run_eval(through='2027-01-01T00:00:00.000Z')

    def test_earlier_touch_wins_over_later_ambiguity(self):
        out = self.run_eval(Interval(START, MID, (Trade('2026-12-01T00:02:30.000Z', 95),)),
                            Interval(MID, END, low=90, high=110))
        self.assertEqual(out['status'], 'sl_hit')

    def test_last_millisecond_before_deadline_is_eligible(self):
        at = '2026-12-02T00:01:59.999Z'
        out = self.run_eval(Interval(START, DEADLINE, (Trade(at, 110),)), through=DEADLINE)
        self.assertEqual(out['status'], 'tp_hit')
        self.assertEqual(out['endedAt'], at)

    def test_duplicate_pages_are_idempotent_but_checkpoint_cannot_rewind(self):
        page = Interval(START, END, ())
        checked = self.run_eval(page, page)
        self.assertEqual(checked, self.run_eval(page))
        with self.assertRaises(ContractError):
            self.run_eval(contract=checked, through=MID)


class TimeframeRetentionTests(unittest.TestCase):
    def test_expired_retention_is_one_day_for_every_market_and_timeframe(self):
        from datetime import timedelta
        from signal_contract import VALIDITY, utc, observation_id, validate_contract
        from outcome_evaluator import stamp
        from test_market_isolation import futures_contract
        for market in ('spot', 'usdt_perpetual'):
            for timeframe in VALIDITY:
                with self.subTest(market=market, timeframe=timeframe):
                    c = initial() if market == 'spot' else futures_contract(initial())
                    c['timeframe'] = timeframe
                    c['validUntil'] = stamp(utc(START) + timedelta(seconds=VALIDITY[timeframe]))
                    for obs in (c['entry']['analysis'], c['latestObservation']):
                        obs['observationId'] = observation_id(c, obs)
                    h = History('binance', market, c['symbol'], (Interval(START, c['validUntil'], ()),))
                    out = evaluate(c, h, through=c['validUntil'],
                                   evaluated_at=stamp(utc(c['validUntil'])+timedelta(days=2)))
                    self.assertEqual(out['status'], 'expired')
                    self.assertEqual(utc(out['retentionUntil']), utc(c['validUntil'])+timedelta(days=1))
                    validate_contract(out)

    def test_each_timeframe_retains_from_outcome_not_late_evaluation(self):
        from datetime import timedelta
        from signal_contract import VALIDITY, utc, observation_id, validate_contract
        from outcome_evaluator import stamp
        for timeframe, days in [('15m',3),('1h',7),('4h',15),('1d',30)]:
            with self.subTest(timeframe=timeframe):
                c = initial()
                c['timeframe'] = timeframe
                c['validUntil'] = stamp(utc(START) + timedelta(seconds=VALIDITY[timeframe]))
                for observation in (c['entry']['analysis'], c['latestObservation']):
                    observation['observationId'] = observation_id(c, observation)
                out = evaluate(c, history(Interval(START, END, (Trade(MID, 110),))), through=END, evaluated_at=NOW)
                self.assertEqual(out['status'], 'tp_hit')
                self.assertEqual(utc(out['retentionUntil']), utc(MID) + timedelta(days=days))
                self.assertNotEqual(out['endedAt'], out['resolvedAt'])
                out['retentionUntil'] = stamp(utc(out['retentionUntil']) + timedelta(days=1))
                with self.assertRaises(ContractError): validate_contract(out)
