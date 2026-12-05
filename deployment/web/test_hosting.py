"""Exercise the production image against disposable MongoDB, with no Internet access.

Run from repository root: python deployment/web/test_hosting.py
Build trendiepilot-web:hosting-test first. Requires a locally available mongo:7.0 image.
"""
import json
import io
import subprocess
import time
import urllib.error
import urllib.request
import uuid


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def main():
    suffix = uuid.uuid4().hex[:10]
    network, mongo, api = [f"web-test-{part}-{suffix}" for part in ("net", "mongo", "api")]
    image = "trendiepilot-web:hosting-test"
    origin = "https://frontend.example.com"
    for environment, message in (
        ([], "MongoDB connection must be supplied"),
        (["-e", "MongoDB__ConnectionString=mongodb://localhost:27017", "-e",
          "Cors__AllowedOrigins__0=https://frontend.example.com/path"], "exact HTTPS frontend origins"),
    ):
        failed = subprocess.run(["docker", "run", "--rm", "--network", "none", *environment, image],
            capture_output=True, text=True, timeout=20)
        assert failed.returncode != 0 and message in failed.stdout + failed.stderr
    try:
        docker("network", "create", "--internal", network)
        docker("run", "-d", "--name", mongo, "--network", network, "--network-alias", "mongo", "mongo:7.0")
        docker("run", "-d", "--name", api, "--network", network, "--network-alias", "api",
               "-e", "MongoDB__ConnectionString=mongodb://mongo:27017/?serverSelectionTimeoutMS=2000",
               "-e", "MongoDB__DatabaseName=hosting_test", "-e", f"Cors__AllowedOrigins__0={origin}", image)
        def request(path, origin_value=None, method="GET"):
            headers = {"Origin": origin_value} if origin_value else {}
            if method == "OPTIONS":
                headers["Access-Control-Request-Method"] = "GET"
            # Probe from the same internal network: no published port or Internet route.
            code = """import urllib.request, urllib.error, json, sys
request = urllib.request.Request('http://api:8080' + sys.argv[1], headers=json.loads(sys.argv[2]), method=sys.argv[3])
try:
    response = urllib.request.urlopen(request, timeout=5)
except urllib.error.HTTPError as error:
    response = error
print(json.dumps({'status':response.status,'headers':dict(response.headers),'body':response.read().decode()}))
"""
            result = json.loads(docker("run", "--rm", "--network", network, "--entrypoint", "python3",
                "public.ecr.aws/lambda/python:3.11", "-c", code, path, json.dumps(headers), method))
            response = io.BytesIO(result["body"].encode())
            response.status = result["status"]
            response.headers = result["headers"]
            return response
        for _ in range(30):
            try:
                if request("/health").status == 200:
                    break
            except (OSError, TimeoutError, subprocess.CalledProcessError):
                pass
            time.sleep(1)
        else:
            raise AssertionError("Production container did not become ready")
        assert request("/health/live").status == 200
        assert request("/swagger/index.html").status == 404
        assert request("/api/dev/bist-preview").status == 404
        assert request("/health", origin).headers.get("Access-Control-Allow-Origin") == origin
        assert request("/health", "https://untrusted.example.com").headers.get("Access-Control-Allow-Origin") is None
        assert request("/api/v1/signals", origin, "OPTIONS").status == 204
        for market in ("spot", "usdt_perpetual"):
            for timeframe in ("15m", "1h", "4h", "1d"):
                response = request(f"/api/v1/signals/filtered?market={market}&timeframe={timeframe}")
                assert response.status == 200
                assert json.load(response)["items"] == []
        today = json.load(request("/api/v1/bist/today"))
        assert today["rows"] == [] and today["preview"] is False
        files = docker("exec", api, "find", "/app", "-name", "appsettings*.json").splitlines()
        assert files == ["/app/appsettings.Production.json"], files
        assert "ConnectionString" not in docker("exec", api, "cat", "/app/appsettings.Production.json")
        assert docker("exec", api, "id", "-u") != "0"
        docker("stop", mongo)
        assert request("/health").status == 503
        assert request("/health/live").status == 200
        print("PASS: startup validation, production image, eight market/timeframe reads, CORS, BIST, secret exclusion, non-root and database outage health checks")
    except Exception:
        subprocess.run(["docker", "logs", api], check=False)
        raise
    finally:
        for name in (api, mongo):
            subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)


if __name__ == "__main__":
    main()
