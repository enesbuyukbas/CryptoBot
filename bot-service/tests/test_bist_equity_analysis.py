from copy import deepcopy
from datetime import timedelta
import unittest
from unittest.mock import patch

from bist_analysis import analyze_bist
from bist_equity_analysis import build_analysis, build_equity_snapshot, build_scan_snapshot, analysis_id
from bist_observation import identifier
from bist_tracking_fixtures import observation, local
from test_bist_analysis import SETTINGS, UNIVERSE, hourly_fixture, lower_payload
from signals import generate_signal


def hourly(**kwargs):
    value=observation(**kwargs)
    value['timeframe']='1h'; value['scopeKey']='bist:equity:TRY:THYAO:1h'
    value['observationId']=identifier(value)
    return value


class EquityAnalysisTests(unittest.TestCase):
    def scan_report(self):
        return dict(complete=True, stopReason=None, universe=deepcopy(UNIVERSE), results=[
            dict(status='blocked',venue='bist',market='equity',symbol=symbol,timeframe='1h',
                 reason='source_unavailable') for symbol in UNIVERSE['symbols']])

    def test_complete_export_keeps_unavailable_stocks_instead_of_dropping_them(self):
        snapshot=build_scan_snapshot(self.scan_report(),generated_at=local())
        self.assertEqual(snapshot['summary']['attempted'],100)
        self.assertEqual(snapshot['summary']['unavailable'],100)
        self.assertEqual(snapshot['summary']['no_signal'],0)

    def test_incomplete_or_interrupted_scan_cannot_replace_full_snapshot(self):
        for changes in ({'complete':False},{'stopReason':'source_access_or_rate_limit'}):
            with self.assertRaises(ValueError):
                build_scan_snapshot(self.scan_report() | changes,generated_at=local())

    def test_missing_duplicate_or_foreign_member_rejects_export(self):
        for mode in ('missing','duplicate','foreign'):
            report=self.scan_report()
            if mode=='missing':report['results'].pop()
            elif mode=='duplicate':report['results'].append(deepcopy(report['results'][0]))
            else:report['results'][0]['symbol']='FOREIGN'
            with self.assertRaises(ValueError):build_scan_snapshot(report,generated_at=local())

    def test_preserves_both_directions_levels_strength_and_reasons(self):
        for direction in ('BUY','SELL'):
            source=hourly(direction=direction); before=deepcopy(source)
            result=build_analysis(dict(status='signal',observation=source))
            self.assertEqual(result['candidate'],source['candidate'])
            self.assertEqual(result['methods'][0]['candidate'],source['candidate'])
            self.assertEqual(result['indicators'],source['indicators'])
            self.assertEqual(result['selectedMethod'],'trend_continuation')
            self.assertEqual(result['analysisId'],analysis_id(result))
            self.assertFalse(result['publishable'])
            self.assertEqual(source,before)

    def test_no_signal_and_missing_data_are_not_conflated(self):
        no_signal=build_analysis(dict(status='no_signal',observation=hourly(has_signal=False)))
        missing=build_analysis(dict(status='blocked',venue='bist',market='equity',
                                    symbol='THYAO',timeframe='1h',reason='source_connection_error'))
        self.assertEqual(no_signal['decision'],'no_signal')
        self.assertEqual(missing['decision'],'unavailable')
        self.assertIsNone(missing['candidate']); self.assertEqual(missing['indicators'],{})
        self.assertIsNone(no_signal['selectedMethod'])

    def test_partial_indicators_are_not_promoted_to_signal(self):
        source=hourly(has_signal=False); source['decision']='partial'
        source['history'].update(signalEvaluationAvailable=False,pendingReason='indicator_history_insufficient')
        source['indicators']['ema200']=None; source['observationId']=identifier(source)
        result=build_analysis(dict(status='partial',observation=source))
        self.assertEqual(result['decision'],'unavailable')
        self.assertIsNone(result['indicators']['ema200'])
        self.assertIsNone(result['candidate'])

    def test_single_hourly_record_never_votes_with_other_timeframes(self):
        snapshot=build_equity_snapshot([
            dict(status='signal',observation=observation(direction='BUY')),
            dict(status='signal',observation=hourly(direction='SELL'))],generated_at=local())
        self.assertEqual(len(snapshot['rows']),1)
        self.assertEqual(snapshot['rows'][0]['candidate']['direction'],'SELL')
        self.assertEqual(snapshot['implementedMethods'],['trend_continuation'])

    def test_snapshot_rejects_duplicates_and_future_analysis(self):
        result=dict(status='signal',observation=hourly())
        with self.assertRaises(ValueError):
            build_equity_snapshot([result,result],generated_at=local())
        with self.assertRaises(ValueError):
            build_equity_snapshot([result],generated_at=local()-timedelta(seconds=1))

    def test_foreign_or_tampered_analysis_cannot_enter(self):
        source=hourly()
        for bad in (source|{'market':'spot'},source|{'publishable':True},source|{'timeframe':'15m'}):
            with self.assertRaises(ValueError):build_analysis(dict(status='signal',observation=bad))
        with self.assertRaises(ValueError):build_analysis(dict(status='no_signal',observation=source))
        with self.assertRaises(ValueError):
            build_analysis(dict(status='blocked',venue='binance',market='spot',symbol='THYAO',timeframe='1h'))

    def test_later_changes_do_not_rewrite_analysis_evidence(self):
        source=hourly(); result=build_analysis(dict(status='signal',observation=source))
        source['indicators']['rsi']=99
        source['candidate']['reasons'].append('NEW')
        self.assertEqual(result['indicators']['rsi'],1)
        self.assertNotIn('NEW',result['candidate']['reasons'])
        result['candidate']['reasons'].append('DISPLAY_MUTATION')
        self.assertNotIn('DISPLAY_MUTATION',result['methods'][0]['candidate']['reasons'])

    def test_live_analysis_still_calls_shared_engine_with_same_volume_basis(self):
        p=hourly_fixture()
        with patch('bist_analysis.generate_signal',wraps=generate_signal) as engine:
            source=analyze_bist(p,'THYAO','1h',fifteen=lower_payload(p),**SETTINGS)
        engine.assert_called_once()
        frame=engine.call_args.args[0]
        expected=frame['volume'].tail(20).mean()
        self.assertEqual(source['indicators']['volumeMean20'],expected)
        self.assertEqual(source['indicators']['volumeRatio'],frame.iloc[-1]['volume']/expected)
        self.assertTrue(source['indicatorContext']['volumeMeanIncludesCurrentCandle'])
        direct=generate_signal(frame,'THYAO','1h',strict=True)
        self.assertEqual(source['decision'],'signal' if direct else 'no_signal')


if __name__=='__main__': unittest.main()
