"""Real calculation, Mongo and API/browser rehearsal; all market data is deterministic."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / 'bot-service'), str(ROOT / 'bot-service/tests')]
from mongo_test_support import connect_test_database
from a14_support import raw_history, FixtureMarket
from history_provider import millis


def run():
    uri = os.environ.get('CRYPTOBOT_TEST_MONGODB_URI')
    client, db = connect_test_database(uri)
    host = None
    try:
        os.environ['MONGODB_URI'] = uri
        from v1_pipeline import V1Pipeline
        from indicators import add_indicators
        from signals import generate_signal
        from runtime_schema import TTL_NAME, TTL_FILTER, RECEIPT_TTL_NAME
        # Provision only this disposable test database, as the live schema already exists.
        db.signal_v1.create_index('retentionUntilDate', name=TTL_NAME,
                                  expireAfterSeconds=0, partialFilterExpression=TTL_FILTER)
        db.signal_observations_v1.create_index('expireAt', name=RECEIPT_TTL_NAME, expireAfterSeconds=0)
        now = [datetime.now(timezone.utc) - timedelta(minutes=3)]
        frame = add_indicators(raw_history(now[0]))
        analysis = generate_signal(frame, 'TESTUSDT', '15m', strict=True)
        assert analysis is not None
        spot = V1Pipeline(db, FixtureMarket(analysis['price'] * 1.01).get,
                          'a'*40, clock=lambda: now[0])
        feed = FixtureMarket(analysis['price'] * 1.02)
        tp_first = False
        def futures_data(path, params):
            assert path.startswith('/fapi/')
            rows = feed.get(path, params)
            if tp_first and path.endswith('aggTrades'):
                for row in rows:
                    row['p'] = str(feed.levels['targetPrice'] if row['a'] == 1 else feed.levels['stopLoss'])
            return rows
        futures = V1Pipeline(db, futures_data, 'a'*40, clock=lambda: now[0], market='usdt_perpetual')
        for pipeline in (spot, futures):
            pipeline.initialize()
            pipeline.save_analysis(analysis, frame)
        spot_before = db.signal_v1.find_one({'contract.market': 'spot'})
        future = db.signal_v1.find_one({'contract.market': 'usdt_perpetual'})
        assert future['contract']['entry']['price'] != spot_before['contract']['entry']['price']
        assert future['scopeKey'] != spot_before['scopeKey']
        closed = deepcopy(analysis)
        closed['symbol'] = 'CLOSEDUSDT'
        futures.save_analysis(closed, frame)
        document = db.signal_v1.find_one({'contract.symbol': 'CLOSEDUSDT'})
        feed.entry_ms = millis(document['contract']['entry']['observedAt'])
        feed.levels = document['contract']['entry']['levels']
        feed.mode = 'sl_then_tp'
        now[0] += timedelta(minutes=2)
        result = futures.resolve(document)
        assert result['status'] == 'sl_hit'
        futures.repo.commit_evaluation(document['contract']['signalId'], document['revision'], result)
        closed['symbol'] = 'TPUSDT'
        futures.save_analysis(closed, frame)
        document = db.signal_v1.find_one({'contract.symbol': 'TPUSDT'})
        feed.entry_ms = millis(document['contract']['entry']['observedAt'])
        feed.levels = document['contract']['entry']['levels']
        tp_first = True
        now[0] += timedelta(minutes=2)
        result = futures.resolve(document)
        assert result['status'] == 'tp_hit', result
        futures.repo.commit_evaluation(document['contract']['signalId'], document['revision'], result)
        assert db.signal_v1.find_one({'_id': spot_before['_id']}) == spot_before

        lines = queue.Queue()
        host = subprocess.Popen(['dotnet', str(ROOT/'docs/agent/futures-e2e-bin/Debug/net10.0/EndToEndHost.dll'),
            uri, db.name.rsplit('_', 1)[1], str(ROOT/'frontend-service/frontend/dist/frontend/browser')],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        threading.Thread(target=lambda: [lines.put(line) for line in host.stdout], daemon=True).start()
        address = None
        for _ in range(30):
            line = lines.get(timeout=20)
            print(line.strip(), flush=True)
            if line.startswith('A14_URL='):
                address = line.strip().split('=', 1)[1]
                break
        assert address
        subprocess.run(['node', 'tests/e2e/futures-browser.cjs', address,
            str(ROOT/'docs/agent/futures-final-e2e')], cwd=ROOT, check=True, timeout=120)
        assert db.signal_v1.find_one({'_id': spot_before['_id']}) == spot_before
        print('PASS Futures calculation -> Mongo -> chronological TP/SL -> API -> desktop/mobile market switch; Spot unchanged', flush=True)
    finally:
        if host:
            host.terminate()
            try:
                host.wait(timeout=10)
            except subprocess.TimeoutExpired:
                host.kill()
                host.wait()
        client.close()


if __name__ == '__main__':
    run()
