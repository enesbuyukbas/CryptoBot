from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from signal_contract import ContractError, observation_id, scope_key, validate_contract
from mongo_test_support import connect_test_database, validate_test_uri

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = json.loads((ROOT / "contracts/fixtures/signals.json").read_text(encoding="utf-8"))


class ContractValidationTests(unittest.TestCase):
    def test_unicode_identity_matches_shared_utf8_vectors(self):
        cases = json.loads((ROOT / 'contracts/fixtures/symbols.json').read_text(encoding='utf-8'))
        for vector in cases['identities']:
            c = deepcopy(EXAMPLES['open'])
            c.update(market=vector['market'], symbol=vector['symbol'])
            self.assertEqual(observation_id(c, c['entry']['analysis']), vector['observationId'])
            self.assertEqual(scope_key(c), vector['scopeKey'])
        self.assertEqual(len({v['scopeKey'] for v in cases['identities']}), len(cases['identities']))

    def test_chinese_and_ascii_symbols_share_strict_contract_rules(self):
        cases = json.loads((ROOT / 'contracts/fixtures/symbols.json').read_text(encoding='utf-8'))
        for market, source in [('spot', 'binance_spot_ticker'), ('usdt_perpetual', 'binance_usdt_perpetual_ticker')]:
            for valid, symbols in [(True, cases['valid']), (False, cases['invalid'] + [None, 123, []])]:
                for symbol in symbols:
                    with self.subTest(market=market, symbol=symbol):
                        c = deepcopy(EXAMPLES['open'])
                        c.update(market=market, symbol=symbol)
                        c['entry']['source'] = source
                        for obs in (c['entry']['analysis'], c['latestObservation']):
                            obs['observationId'] = observation_id(c, obs)
                        if valid:
                            validate_contract(c)
                            self.assertEqual(c['symbol'], symbol)
                        else:
                            with self.assertRaisesRegex(ContractError, 'Invalid symbol'): validate_contract(c)

    def test_a02_examples_pass_real_python_validator(self):
        for name, contract in EXAMPLES.items():
            with self.subTest(name=name):
                validate_contract(contract)

    def test_observation_ids_match_cross_language_examples(self):
        for contract in EXAMPLES.values():
            self.assertEqual(observation_id(contract, contract["latestObservation"]),
                             contract["latestObservation"]["observationId"])

    def test_rejects_invalid_snapshot(self):
        for mutate in (lambda c: c.update(status="unknown"),
                       lambda c: c["entry"].update(price=-1),
                       lambda c: c["entry"]["levels"].update(targetPrice=90),
                       lambda c: c["entry"]["analysis"]["indicators"].update(atr=float("inf")),
                       lambda c: c.update(retentionUntil="2027-01-01T00:00:00.000Z")):
            data = deepcopy(EXAMPLES["open"])
            mutate(data)
            with self.assertRaises(ContractError):
                validate_contract(data)


class TestTargetGuardTests(unittest.TestCase):
    def test_rejects_unsafe_targets_before_creating_client(self):
        targets = [None, "", "mongodb+srv://example.mongodb.net/cryptoDB",
                   "mongodb://127.0.0.1:27017/cryptoDB", "mongodb://remote:27017/cryptobot_test_a03_012345abcdef",
                   "mongodb://user:password@127.0.0.1:27017/cryptobot_test_a03_012345abcdef",
                   "mongodb://127.0.0.1:27017,remote:27017/cryptobot_test_a03_012345abcdef",
                   "mongodb://127.0.0.1:27017/cryptobot_test_a03_012345abcdef?directConnection=true&replicaSet=production"]
        with patch("mongo_test_support.MongoClient") as client:
            for target in targets:
                with self.subTest(target=target), self.assertRaises(ValueError):
                    connect_test_database(target)
            client.assert_not_called()

    def test_accepts_only_explicit_test_uri(self):
        uri = "mongodb://127.0.0.1:27028/cryptobot_test_a03_012345abcdef?directConnection=true&replicaSet=cryptobot-a03"
        self.assertEqual(validate_test_uri(uri), "cryptobot_test_a03_012345abcdef")

    def test_wrong_server_or_missing_marker_fails_closed(self):
        uri = "mongodb://127.0.0.1:27028/cryptobot_test_a03_012345abcdef?directConnection=true&replicaSet=cryptobot-a03"
        with patch("mongo_test_support.MongoClient") as factory:
            client = factory.return_value
            client.admin.command.return_value = {"setName": "production", "isWritablePrimary": True}
            with self.assertRaises(RuntimeError):
                connect_test_database(uri)
            client.close.assert_called_once()
            client.reset_mock()
            client.admin.command.return_value = {"setName": "cryptobot-a03", "isWritablePrimary": True}
            client.__getitem__.return_value.__getitem__.return_value.find_one.return_value = None
            with self.assertRaises(RuntimeError):
                connect_test_database(uri)
            client.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
