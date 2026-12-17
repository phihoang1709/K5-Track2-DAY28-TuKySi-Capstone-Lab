"""API của pipeline (cổng 28116). Airflow gọi /steps/<bước>; MCP server đọc /facts, /publication..."""
import hmac
import logging
import os
import threading
import time
from datetime import datetime
from typing import Literal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from psycopg.rows import dict_row
from pydantic import BaseModel

from pipeline.app import cdc_steps, doc_steps, lake
from pipeline.app.contract import ContractViolation

log = logging.getLogger("pipeline")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

STEPS = {name: getattr(module, name) for module, names in (
    (cdc_steps, ("bronze", "silver", "contract", "gold", "publish")),
    (doc_steps, ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"))) for name in names}
TABLES = ["bronze/cdc", "bronze/documents", "silver/accounts", "silver/orders", "silver/credit_requests",
          "silver/documents", "gold/account_facts", "gold/region_summary"]

RUNS = Counter("day28_pipeline_steps_total", "Số lần chạy từng bước", ["step", "outcome"])
LAST_OK = Gauge("day28_pipeline_last_ok_timestamp_seconds", "Lần cuối bước chạy xong (nhịp tim)", ["step"])
GOLD_VERSION = Gauge("day28_pipeline_gold_version", "Phiên bản Gold đang công bố")
PUBLISHED = Gauge("day28_pipeline_published_seconds", "Thời điểm công bố gần nhất (giây Unix)")
CDC_DELAY = Gauge("day28_pipeline_cdc_delay_seconds", "Từ lúc nguồn đổi đến lúc Gold công bố")
one_at_a_time = threading.Lock()


def show_publication(manifest: dict | None) -> None:
    if manifest:
        GOLD_VERSION.set(manifest["gold_version"])
        PUBLISHED.set(datetime.fromisoformat(manifest["published_at"]).timestamp())
        CDC_DELAY.set(manifest["cdc_delay_seconds"])


def require_token(authorization: str = Header(default="")) -> None:
    if not hmac.compare_digest(authorization.encode(), f"Bearer {os.environ['PIPELINE_TOKEN']}".encode()):
        raise HTTPException(401, "cần Bearer PIPELINE_TOKEN")


app = FastAPI(title="pipeline")
guarded = [Depends(require_token)]
cdc_steps.prepare_serving()
show_publication(lake.get_json("manifests/latest.json"))       # khởi động lại vẫn báo đúng số


class StepRun(BaseModel):
    airflow_run_id: str


@app.post("/steps/{step}", dependencies=guarded)
def run_step(step: Literal["bronze", "silver", "contract", "gold", "publish", "docs_bronze", "docs_silver",
                           "docs_contract", "docs_embed"], body: StepRun):
    started = time.monotonic()
    with one_at_a_time:
        try:
            with lake.lineage(step, body.airflow_run_id) as outputs:
                result = STEPS[step](body.airflow_run_id, outputs)
        except ContractViolation as e:
            RUNS.labels(step, "failed").inc()
            log.warning("step=%s CHẶN: %s", step, e)
            return JSONResponse({"message": str(e), "failed": e.failed}, status_code=422)
        except Exception as e:
            RUNS.labels(step, "error").inc()
            log.exception("step=%s lỗi", step)
            return JSONResponse({"message": f"{type(e).__name__}: {e}"[:500]}, status_code=500)
    RUNS.labels(step, "ok").inc()
    LAST_OK.labels(step).set_to_current_time()
    if step == "publish":
        show_publication(result)
    log.info("step=%s ok %.1fs %s", step, time.monotonic() - started, result)
    return result


@app.get("/publication", dependencies=guarded)
def publication():
    manifest = lake.get_json("manifests/latest.json")
    if manifest is None:
        raise HTTPException(404, "chưa công bố Gold lần nào")
    return manifest


@app.get("/facts/{account_id}", dependencies=guarded)
def facts(account_id: str):
    with psycopg.connect(os.environ["INGEST_DATABASE_URL"], row_factory=dict_row) as conn:
        row = conn.execute("SELECT * FROM serving.account_features WHERE account_id = %s", (account_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"không có {account_id} trong Gold đang công bố")
    return row                                                  # có sẵn gold_version trong cùng dòng


@app.get("/gold/account_facts", dependencies=guarded)
def account_facts(limit: int = Query(default=50, ge=1, le=1000)):
    with psycopg.connect(os.environ["INGEST_DATABASE_URL"], row_factory=dict_row) as conn:
        return conn.execute("SELECT * FROM serving.account_features ORDER BY account_id LIMIT %s", (limit,)).fetchall()


@app.get("/gold/region_summary", dependencies=guarded)
def region_summary():
    return lake.read("gold/region_summary", publication()["region_summary_version"]).to_pylist()


@app.get("/tables", dependencies=guarded)
def tables():
    return [{"table": name, "version": t.version(), "rows": t.count()} for name in TABLES if (t := lake.table(name))]


@app.get("/lineage/events", dependencies=guarded)
def lineage_events(limit: int = Query(default=20, ge=1, le=200)):
    return lake.recent_events(limit)


@app.get("/health")
def health():
    return {"status": "ok", "service": "pipeline"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
