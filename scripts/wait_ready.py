"""Cho he thong san sang sau `docker compose up -d` (KHONG dung `compose up --wait`
vi co one-shot service — dung TROUBLESHOOTING.md).

Kiem: cac service co healthcheck deu healthy, service chay mot lan thoat 0, qdrant /readyz.
Timeout 10 phut (keo image lan dau + vllm khoi dong cham).
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from init_env import _parse, _read  # noqa: E402

ENV = _parse(_read(os.path.join(ROOT, ".env")))
QDRANT_KEY = ENV.get("QDRANT_API_KEY", "")
TIMEOUT_S = 600


def compose_ps() -> dict:
    out = subprocess.run(
        ["docker", "compose", "ps", "-a", "--format", "json"],
        capture_output=True, text=True, cwd=ROOT,
    ).stdout.strip()
    # `docker compose ps --format json` phat JSON-lines (moi dong mot object)
    services = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        try:
            c = json.loads(line)
            services[c.get("Service", "")] = c
        except json.JSONDecodeError:
            continue
    return services


def status() -> dict:
    ps = compose_ps()
    checks = {}
    for svc in ("postgres", "minio", "vllm-embedding", "litellm",
                "kafka", "connect", "pipeline", "airflow", "airflow-scheduler",
                "mcp-data", "mcp-knowledge", "mcp-actions", "research-agent", "sandbox-runner",
                "agent-api", "prometheus", "grafana", "clickhouse", "redis",
                "langfuse-web", "langfuse-worker"):
        checks[svc] = ps.get(svc, {}).get("Health", "") == "healthy"
    for svc in ("minio-init", "register-cdc", "airflow-init"):
        checks[svc] = ps.get(svc, {}).get("State", "") == "exited" and \
            ps.get(svc, {}).get("ExitCode", "-1") == 0
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:28107/readyz", headers={"api-key": QDRANT_KEY})
        checks["qdrant"] = urllib.request.urlopen(req, timeout=5).status == 200
    except Exception:
        checks["qdrant"] = False
    return checks


def main() -> None:
    start = time.time()
    while True:
        ok = status()
        if all(ok.values()):
            print("OK: he thong san sang —", ", ".join(sorted(ok)))
            return
        if time.time() - start > TIMEOUT_S:
            print("TIMEOUT sau", TIMEOUT_S, "giay. Trang thai hien tai:")
            for k, v in ok.items():
                print(f"  {k}: {'OK' if v else 'CHUA'}")
            sys.exit(1)
        time.sleep(5)


if __name__ == "__main__":
    main()
