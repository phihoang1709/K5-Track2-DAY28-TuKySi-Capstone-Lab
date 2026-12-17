import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "services"))
for line in (ROOT / ".env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        os.environ.setdefault(*line.split("=", 1))

COMPOSE = ["docker", "compose"]
pipeline = httpx.Client(base_url="http://127.0.0.1:28116", timeout=120,
                        headers={"Authorization": f"Bearer {os.environ['PIPELINE_TOKEN']}"})
airflow = httpx.Client(base_url="http://127.0.0.1:28102/api/v1", timeout=30, auth=("admin", os.environ["AIRFLOW_ADMIN_PASSWORD"]))
qdrant = httpx.Client(base_url="http://127.0.0.1:28107", timeout=30, headers={"api-key": os.environ["QDRANT_API_KEY"]})


def compose(*args: str, stdin: str = "") -> str:
    r = subprocess.run([*COMPOSE, *args], cwd=ROOT, input=stdin, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def sql(query: str) -> str:
    """Chạy SQL thẳng trong Postgres, đóng vai hệ thống nguồn và đối chiếu độc lập."""
    return compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "capstone", "-qAt", "-v", "ON_ERROR_STOP=1", "-c", query)


def get(path: str):
    r = pipeline.get(path)
    assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
    return r.json()


def step(name: str) -> httpx.Response:
    return pipeline.post(f"/steps/{name}", json={"airflow_run_id": "tu-kiem"})


def rows_of(table: str) -> int:
    return next(t["rows"] for t in get("/tables") if t["table"] == table)


def wait_for(what: str, check, seconds: int = 200):
    """Chờ Airflow tự chạy (mỗi phút một lượt), không tự tay gọi hộ."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if (value := check()) is not None:
            return value
        time.sleep(3)
    raise AssertionError(f"quá {seconds} giây vẫn chưa: {what}")


SERVING_MATCHES_SOURCE = """
    WITH source AS (SELECT a.id, display_name, region, segment, a.status, credit_vnd,
                           (SELECT count(*) FROM erp.orders o WHERE o.account_id = a.id AND o.status IN ('confirmed', 'paid')),
                           (SELECT count(*) FROM erp.credit_requests r WHERE r.account_id = a.id AND r.status = 'submitted')
                    FROM crm.accounts a),
         serving AS (SELECT account_id, display_name, region, segment, status, credit_vnd, confirmed_orders, open_requests
                     FROM serving.account_features)
    SELECT NOT EXISTS (TABLE source EXCEPT TABLE serving) AND NOT EXISTS (TABLE serving EXCEPT TABLE source)"""


def settled():
    """Chờ tới khi mọi thay đổi đã lên Gold, để test sau bắt đầu từ trạng thái sạch.
    Phải so với nguồn: hỏi riêng bronze thì có thể hỏi đúng lúc Debezium chưa kịp chuyển tin sang Kafka."""
    def quiet():
        r = step("bronze").json()
        return True if not r["changed"] and not r["pending"] and sql(SERVING_MATCHES_SOURCE) == "t" else None
    wait_for("pipeline yên", quiet)


def fact(account_id: str) -> dict | None:
    r = pipeline.get(f"/facts/{account_id}")
    return r.json() if r.status_code == 200 else None


def failed_run_after(dag: str, since: str) -> dict[str, str] | None:
    """Trạng thái từng task của lượt chạy đỏ đầu tiên bắt đầu sau thời điểm `since`."""
    runs = airflow.get(f"/dags/{dag}/dagRuns", params={"state": "failed", "start_date_gte": since, "limit": 1}).json()["dag_runs"]
    if not runs:
        return None
    tasks = airflow.get(f"/dags/{dag}/dagRuns/{runs[0]['dag_run_id']}/taskInstances").json()["task_instances"]
    return {t["task_id"]: t["state"] for t in tasks} | {"tries": next(t["try_number"] for t in tasks if t["task_id"].endswith("contract_check"))}
