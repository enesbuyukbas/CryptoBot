"""Run real Mongo tests on a disposable, loopback-only Docker replica set.

Usage: bot-service/venv/Scripts/python.exe bot-service/scripts/run_repository_integration.py
Prerequisite: Docker running, pinned Mongo image already pulled. No .env loaded.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from pymongo import MongoClient
from pymongo.errors import PyMongoError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bot-service" / "tests"))
from mongo_test_support import REPLICA_SET, connect_test_database, validate_test_uri

IMAGE = "mongo@sha256:41e8195b2791692695e1dc9bd21cd51d0a3af05fff8ace9304a5c1acf94f1ae1"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def main():
    run_id = uuid4().hex[:12]
    name = f"cryptobot-a03-{run_id}"
    database_name = f"cryptobot_test_a03_{run_id}"
    container = None
    client = None
    try:
        docker("image", "inspect", IMAGE)
        container = docker("run", "--detach", "--rm", "--pull=never", "--name", name,
            "--label", f"com.trendiepilot.test-run={run_id}",
            "--publish", "127.0.0.1::27017", "--tmpfs", "/data/db:rw,size=1g",
            "--tmpfs", "/data/configdb:rw,size=32m", IMAGE,
            "--replSet", REPLICA_SET, "--bind_ip_all", "--wiredTigerCacheSizeGB", "0.25")
        binding = json.loads(docker("inspect", "--format", '{{json .NetworkSettings.Ports}}', container))["27017/tcp"]
        if len(binding) != 1 or binding[0]["HostIp"] != "127.0.0.1":
            raise RuntimeError("Test server is not restricted to loopback")
        port = binding[0]["HostPort"]
        uri = f"mongodb://127.0.0.1:{port}/{database_name}?directConnection=true&replicaSet={REPLICA_SET}"
        validate_test_uri(uri)
        # Bootstrap only the container just created, via an explicit loopback URI.
        client = MongoClient(f"mongodb://127.0.0.1:{port}/?directConnection=true",
                             serverSelectionTimeoutMS=1000, connectTimeoutMS=1000)
        deadline = time.monotonic() + 60
        while True:
            try:
                client.admin.command("ping")
                break
            except PyMongoError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Isolated MongoDB startup timed out")
                time.sleep(0.5)
        client.admin.command("replSetInitiate", {"_id": REPLICA_SET,
            "members": [{"_id": 0, "host": "127.0.0.1:27017"}]})
        while not client.admin.command("hello").get("isWritablePrimary"):
            if time.monotonic() >= deadline:
                raise RuntimeError("Test replica set election timed out")
            time.sleep(0.5)
        client[database_name]["__test_guard"].insert_one({
            "_id": "a03", "purpose": "cryptobot-a03-tests", "runId": run_id})
        guarded, database = connect_test_database(uri)
        print(f"Isolated MongoDB {guarded.server_info()['version']}; replicaSet={REPLICA_SET}; database={database.name}", flush=True)
        guarded.close()
        env = os.environ.copy()
        env.pop("MONGODB_URI", None)
        env["CRYPTOBOT_TEST_MONGODB_URI"] = uri
        command = ([sys.executable, "bot-service/tests/e2e/bist_equity.py"] if "--bist-equity-e2e" in sys.argv else
                   [sys.executable, "bot-service/tests/e2e/futures.py"] if "--futures-e2e" in sys.argv else
                   [sys.executable, "bot-service/scripts/measure_workload_test.py"] if "--workload" in sys.argv else
                   [sys.executable, "bot-service/scripts/measure_storage_test.py"] if "--capacity" in sys.argv else
                   [sys.executable, "bot-service/tests/e2e/run.py"] if "--a14" in sys.argv else
                   [sys.executable, "-m", "unittest", "discover", "-s", "bot-service/tests/integration", "-v"])
        result = subprocess.run(command, cwd=ROOT, env=env, timeout=240)
        return result.returncode
    finally:
        if client is not None:
            client.close()
        if container is not None:
            labels = json.loads(docker("inspect", "--format", '{{json .Config.Labels}}', container))
            if labels.get("com.trendiepilot.test-run") != run_id:
                raise RuntimeError("Container identity changed; refusing cleanup")
            docker("stop", "--time", "10", container)
            print("Stopped and removed this run's temporary Mongo container; no persistent volume used.", flush=True)


if __name__ == "__main__":
    sys.exit(main())
