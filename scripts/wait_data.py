"""Chờ dữ liệu sẵn sàng sau `make up`: Gold đã công bố lần đầu và tài liệu đã vào Qdrant.

Airflow tự nạp tài liệu 10 phút một lần; ở đây gọi luôn bốn bước đó để khỏi phải chờ. Gọi lại không hỏng gì.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from init_env import _parse, _read  # noqa: E402

TOKEN = _parse(_read(os.path.join(ROOT, ".env")))["PIPELINE_TOKEN"]
TIMEOUT_S = 300


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(
        f"http://127.0.0.1:28116{path}", method=method, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main() -> None:
    start = time.time()
    while (found := call("GET", "/publication"))[0] == 404:
        if time.time() - start > TIMEOUT_S:
            sys.exit(f"TIMEOUT: {TIMEOUT_S} giây chưa có Gold. Xem DAG day28_pipeline tại http://127.0.0.1:28102")
        time.sleep(3)
    code, gold = found
    if code != 200:
        sys.exit(f"/publication trả HTTP {code}: {gold}")
    print(f"OK: Gold phiên bản {gold['gold_version']} đã công bố")
    for step in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        code, result = call("POST", f"/steps/{step}", {"airflow_run_id": "make-up"})
        if code != 200:
            sys.exit(f"{step} trả HTTP {code}: {result}")
    print(f"OK: {result['rows']} tài liệu trong Qdrant")


if __name__ == "__main__":
    main()
