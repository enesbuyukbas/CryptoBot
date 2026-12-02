"""Run A10 .NET API tests on an owned, disposable loopback Mongo container.

Run from the repository root with:
bot-service/venv/Scripts/python.exe backend-service/SignalTests/run_isolated.py
Uses the already installed pymongo and pinned Mongo image; loads no app settings.
"""
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from pymongo import MongoClient
from pymongo.errors import PyMongoError

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "mongo@sha256:41e8195b2791692695e1dc9bd21cd51d0a3af05fff8ace9304a5c1acf94f1ae1"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def main():
    run_id = uuid4().hex[:12]
    name = f"cryptobot-a10-{run_id}"
    database = f"cryptobot_test_a10_{run_id}"
    container = None
    client = None
    try:
        docker("image", "inspect", IMAGE)
        container = docker("run", "--detach", "--rm", "--pull=never", "--name", name,
            "--label", f"com.trendiepilot.test-run={run_id}",
            "--publish", "127.0.0.1::27017", "--tmpfs", "/data/db:rw,size=512m",
            "--tmpfs", "/data/configdb:rw,size=32m", IMAGE,
            "--bind_ip_all", "--wiredTigerCacheSizeGB", "0.25", "--setParameter", "enableTestCommands=1")
        bindings = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Ports}}", container))["27017/tcp"]
        if len(bindings) != 1 or bindings[0]["HostIp"] != "127.0.0.1":
            raise RuntimeError("Test Mongo must be bound only to loopback")
        port = int(bindings[0]["HostPort"])
        uri = f"mongodb://127.0.0.1:{port}/{database}?directConnection=true"
        client = MongoClient(uri, serverSelectionTimeoutMS=500, connectTimeoutMS=500)
        deadline = time.monotonic() + 45
        while True:
            try:
                client.admin.command("ping")
                break
            except PyMongoError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Isolated Mongo startup timed out")
                time.sleep(0.25)
        client[database]["__test_guard"].insert_one({"_id": "a10", "runId": run_id})
        print(f"Isolated Mongo {client.server_info()['version']}; database={database}", flush=True)
        result = subprocess.run(["dotnet", "run", "--project", "backend-service/SignalTests/SignalTests.csproj",
            "--no-restore", "--", uri, run_id], cwd=ROOT, timeout=120)
        return result.returncode
    finally:
        if client is not None:
            client.close()
        if container is not None:
            labels = json.loads(docker("inspect", "--format", "{{json .Config.Labels}}", container))
            if labels.get("com.trendiepilot.test-run") != run_id:
                raise RuntimeError("Container ownership mismatch: refusing cleanup")
            docker("stop", "--time", "5", container)
            print("Removed this run's temporary Mongo container; no persistent volume used.", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
