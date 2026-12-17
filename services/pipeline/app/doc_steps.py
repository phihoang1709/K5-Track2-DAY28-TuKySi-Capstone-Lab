"""Bốn bước của dòng tài liệu: docs_bronze → docs_silver → docs_contract → docs_embed (Qdrant)."""
import hashlib
import json
import os
import uuid
from pathlib import Path

import duckdb
import httpx
import pyarrow as pa

from pipeline.app import lake
from pipeline.app.contract import check

BRONZE = "bronze/documents"
FIELDS = ["doc_id", "title", "category", "min_role", "content"]
SCHEMA = pa.schema([("seq", pa.int64()), ("op", pa.string()), ("revision", pa.string()), *((f, pa.string()) for f in FIELDS)])
DIMENSIONS, BATCH = 384, 16


def _latest(data: pa.Table | None) -> dict[str, dict]:
    """Bản mới nhất của từng tài liệu đang có trong Bronze."""
    if data is None:
        return {}
    rows = duckdb.connect().register("docs", data).execute(
        "SELECT * FROM docs QUALIFY row_number() OVER (PARTITION BY doc_id ORDER BY seq DESC) = 1").to_arrow_table().to_pylist()
    return {r["doc_id"]: r for r in rows if r["op"] != "d"}


def docs_bronze(run_id: str, outputs: dict) -> dict:
    files = {}
    for path in sorted(Path(os.environ["DOCS_DIR"]).glob("*.json")):
        for d in json.loads(path.read_text(encoding="utf-8")):
            if d["id"] in files:
                raise RuntimeError(f"{path.name}: trùng mã {d['id']}")
            files[d["id"]] = {"doc_id": d["id"], **{f: d.get(f) for f in FIELDS[1:]}}
    current = lake.table(BRONZE)
    known = _latest(current.to_pyarrow_table() if current else None)
    seq = current.version() + 1 if current else 0
    rows = []
    for doc_id, doc in files.items():
        revision = hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if doc_id not in known or known[doc_id]["revision"] != revision:
            rows.append({"seq": seq, "op": "u", "revision": revision, **doc})
    rows += [{"seq": seq, "op": "d", "doc_id": doc_id} for doc_id in known if doc_id not in files]      # file đã bị gỡ
    if rows:
        lake.append(BRONZE, pa.Table.from_pylist(rows, schema=SCHEMA))
        current = lake.table(BRONZE)
    outputs[BRONZE] = len(rows)
    done = lake.get_json("manifests/docs.json")
    pending = current is not None and (done is None or done["bronze_version"] != current.version())
    return {"changed": bool(rows), "pending": pending, "rows": len(rows)}


def docs_silver(run_id: str, outputs: dict) -> dict:
    current = lake.table(BRONZE)
    docs = sorted(_latest(current.to_pyarrow_table()).values(), key=lambda d: d["doc_id"])
    data = pa.Table.from_pylist(docs, schema=pa.schema([(f, pa.string()) for f in [*FIELDS, "revision"]]))
    _, changed = lake.overwrite_if_changed("silver/documents", data)
    lake.put_json("manifests/docs_silver.json", {"bronze_version": current.version()})
    outputs["silver/documents"] = len(docs)
    return {"changed": changed, "rows": len(docs)}


def docs_contract(run_id: str, outputs: dict) -> dict:
    return check(["documents"], run_id, lake.get_json("manifests/docs_silver.json")["bronze_version"])


def _embed(texts: list[str]) -> list[list[float]]:
    r = httpx.post(f"{os.environ['LITELLM_URL']}/v1/embeddings", timeout=120,
                   headers={"Authorization": f"Bearer {os.environ['LITELLM_KEY']}"}, json={"model": "embed", "input": texts})
    r.raise_for_status()
    vectors = [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
    if len(vectors) != len(texts) or any(len(v) != DIMENSIONS for v in vectors):
        raise RuntimeError(f"embedding phải trả {len(texts)} vector {DIMENSIONS} chiều")
    return vectors


def docs_embed(run_id: str, outputs: dict) -> dict:
    docs = lake.read("silver/documents").to_pylist()
    with httpx.Client(base_url=os.environ["QDRANT_URL"], headers={"api-key": os.environ["QDRANT_API_KEY"]}, timeout=30) as q:
        def call(method: str, path: str, body: dict | None = None) -> dict:
            return q.request(method, path, json=body).raise_for_status().json()["result"]

        if not call("GET", "/collections/docs/exists")["exists"]:
            call("PUT", "/collections/docs", {"vectors": {"size": DIMENSIONS, "distance": "Cosine"}})
        for field in ("doc_id", "category", "min_role"):
            call("PUT", "/collections/docs/index?wait=true", {"field_name": field, "field_schema": "keyword"})
        for i in range(0, len(docs), BATCH):
            part = docs[i:i + BATCH]
            vectors = _embed([f"{d['title']}\n{d['content']}" for d in part])
            call("PUT", "/collections/docs/points?wait=true", {"points": [
                {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, d["doc_id"])), "vector": v, "payload": d}
                for d, v in zip(part, vectors, strict=True)]})
        call("POST", "/collections/docs/points/delete?wait=true",
             {"filter": {"must_not": [{"key": "doc_id", "match": {"any": [d["doc_id"] for d in docs]}}]}})
    outputs["qdrant/docs"] = len(docs)
    lake.put_json("manifests/docs.json", lake.get_json("manifests/docs_silver.json"))
    return {"changed": True, "rows": len(docs)}
