"""Fail-closed integration target guard. Never reads the bot's .env/config."""
import re
from urllib.parse import parse_qs, urlsplit

from pymongo import MongoClient

REPLICA_SET = "cryptobot-a03"


def validate_test_uri(uri):
    if not isinstance(uri, str):
        raise ValueError("CRYPTOBOT_TEST_MONGODB_URI must be explicitly provided")
    try:
        parsed = urlsplit(uri)
        valid = (parsed.scheme == "mongodb" and parsed.hostname == "127.0.0.1"
                 and parsed.username is None and parsed.password is None
                 and parsed.port is not None and 1 <= parsed.port <= 65535
                 and re.fullmatch(r"127\.0\.0\.1:\d+", parsed.netloc)
                 and re.fullmatch(r"/cryptobot_test_a03_[0-9a-f]{12}", parsed.path)
                 and not parsed.fragment
                 and parse_qs(parsed.query) == {"directConnection": ["true"], "replicaSet": [REPLICA_SET]})
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Integration target must be an explicit loopback A03 test replica set and test database")
    return parsed.path[1:]


def connect_test_database(uri):
    name = validate_test_uri(uri)  # Must run before MongoClient, DNS or any write.
    client = MongoClient(uri, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000, tz_aware=True)
    try:
        hello = client.admin.command("hello")
        if hello.get("setName") != REPLICA_SET or not hello.get("isWritablePrimary"):
            raise RuntimeError("Wrong test replica set or no elected primary")
        database = client[name]
        marker = database["__test_guard"].find_one({"_id": "a03"})
        if marker != {"_id": "a03", "purpose": "cryptobot-a03-tests", "runId": name.rsplit("_", 1)[1]}:
            raise RuntimeError("Missing isolated test database marker; refusing writes")
        return client, database
    except Exception:
        client.close()
        raise
