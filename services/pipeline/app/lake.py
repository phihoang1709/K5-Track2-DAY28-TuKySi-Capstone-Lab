"""Kho dữ liệu: đọc và ghi bảng Delta, file JSON trên MinIO (bucket lake). Mọi trạng thái của pipeline nằm ở đây."""
import io
import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import pyarrow as pa
from deltalake import CommitProperties, DeltaTable, write_deltalake
from minio import Minio
from minio.error import S3Error

ENDPOINT = os.environ["S3_ENDPOINT"]                 # vd. http://minio:9000
BUCKET = "lake"
STORAGE = {
    "AWS_ENDPOINT_URL": ENDPOINT, "AWS_ALLOW_HTTP": "true", "AWS_REGION": "us-east-1",
    "AWS_ACCESS_KEY_ID": os.environ["S3_ACCESS_KEY"], "AWS_SECRET_ACCESS_KEY": os.environ["S3_SECRET_KEY"],
}
s3 = Minio(urlparse(ENDPOINT).netloc, access_key=os.environ["S3_ACCESS_KEY"], secret_key=os.environ["S3_SECRET_KEY"],
           secure=ENDPOINT.startswith("https"), region="us-east-1")


# ---------- bảng Delta ----------
def table(name: str, version: int | None = None) -> DeltaTable | None:
    uri = f"s3://{BUCKET}/{name}"
    if not DeltaTable.is_deltatable(uri, storage_options=STORAGE):
        return None
    return DeltaTable(uri, version=version, storage_options=STORAGE)


def read(name: str, version: int | None = None) -> pa.Table | None:
    found = table(name, version)
    return found.to_pyarrow_table() if found else None


def append(name: str, data: pa.Table, commit: CommitProperties | None = None) -> None:
    write_deltalake(f"s3://{BUCKET}/{name}", data, mode="append", storage_options=STORAGE, commit_properties=commit)


def overwrite_if_changed(name: str, data: pa.Table) -> tuple[int, bool]:
    """Ghi đè bằng phiên bản mới, nhưng chỉ khi nội dung thật sự khác. Chạy lại cùng dữ liệu thì version giữ nguyên.
    `data` phải được sắp xếp sẵn theo khóa."""
    current = table(name)
    if current is not None:
        old = current.to_pyarrow_table().select(data.column_names)
        key = data.column_names[0]
        if old.cast(data.schema).sort_by(key).equals(data.sort_by(key)):
            return current.version(), False
    write_deltalake(f"s3://{BUCKET}/{name}", data, mode="overwrite", schema_mode="overwrite", storage_options=STORAGE)
    return table(name).version(), True


# ---------- file JSON ----------
def put_json(key: str, value: dict) -> None:
    body = json.dumps(value, ensure_ascii=False, indent=1, default=str).encode()
    s3.put_object(BUCKET, key, io.BytesIO(body), len(body), content_type="application/json")


def get_json(key: str) -> dict | None:
    try:
        response = s3.get_object(BUCKET, key)
    except S3Error as e:
        if e.code == "NoSuchKey":
            return None
        raise
    with response:
        return json.loads(response.read())


# ---------- lineage (OpenLineage RunEvent) ----------
def _event(kind: str, step: str, run_id: str, airflow_run_id: str, **facets) -> None:
    now = datetime.now(timezone.utc)
    put_json(f"lineage/{now:%Y%m%d}/{time.time_ns()}-{step}-{kind}.json", {
        "eventType": kind, "eventTime": now.isoformat(), "producer": "day28/pipeline",
        "schemaURL": "https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent",
        "run": {"runId": run_id, "facets": {"airflow": {"runId": airflow_run_id}}},
        "job": {"namespace": "vin-day28", "name": step}, "inputs": [],
        "outputs": [{"namespace": "lake", "name": name, "facets": {"outputStatistics": {"rowCount": rows}}}
                    for name, rows in facets.get("outputs", {}).items()],
        **({"error": facets["error"]} if "error" in facets else {}),
    })


@contextmanager
def lineage(step: str, airflow_run_id: str):
    """Ghi START khi vào, COMPLETE khi xong (kèm số dòng), FAIL khi lỗi. Bên trong gán outputs[tên bảng] = số dòng."""
    run_id, outputs = str(uuid.uuid4()), {}
    _event("START", step, run_id, airflow_run_id)
    try:
        yield outputs
    except Exception as e:
        _event("FAIL", step, run_id, airflow_run_id, error=str(e)[:500])
        raise
    _event("COMPLETE", step, run_id, airflow_run_id, outputs=outputs)


def recent_events(limit: int) -> list[dict]:
    keys: list[str] = []
    for days_ago in range(7):
        day = datetime.now(timezone.utc) - timedelta(days=days_ago)
        found = [o.object_name for o in s3.list_objects(BUCKET, prefix=f"lineage/{day:%Y%m%d}/", recursive=True)]
        keys += sorted(found, reverse=True)
        if len(keys) >= limit:
            break
    return [get_json(k) for k in keys[:limit]]
