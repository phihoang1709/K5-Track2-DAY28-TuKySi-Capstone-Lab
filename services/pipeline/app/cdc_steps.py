"""Năm bước của dòng số liệu: bronze → silver → contract → gold → publish. Bước nào cũng chạy lại được."""
import json
import os
import re
import time
from datetime import datetime, timezone

import duckdb
import psycopg
import pyarrow as pa
from confluent_kafka import Consumer, KafkaError, TopicPartition
from deltalake import CommitProperties, Transaction

from pipeline.app import lake
from pipeline.app.contract import check

BRONZE = "bronze/cdc"
BRONZE_SCHEMA = pa.schema([("topic", pa.string()), ("offset_id", pa.int64()), ("key_id", pa.string()),
                           ("op", pa.string()), ("after_json", pa.string()), ("source_ms", pa.int64())])
MAX_EVENTS = 50_000          # mỗi topic, mỗi lượt; còn dư thì lượt sau đọc tiếp

# topic → (tên bảng Silver, dạng mã hợp lệ, các cột và kiểu)
SOURCES = {
    "vin.crm.accounts": ("accounts", r"C-\d+", {"id": "VARCHAR", "display_name": "VARCHAR", "region": "VARCHAR",
                         "segment": "VARCHAR", "status": "VARCHAR", "credit_vnd": "BIGINT", "updated_at": "VARCHAR"}),
    "vin.erp.orders": ("orders", r"O-\d+", {"id": "VARCHAR", "account_id": "VARCHAR", "amount_vnd": "BIGINT",
                       "status": "VARCHAR", "updated_at": "VARCHAR"}),
    "vin.erp.credit_requests": ("credit_requests", r"R-\d+", {"id": "VARCHAR", "account_id": "VARCHAR",
                                "requested_vnd": "BIGINT", "reason": "VARCHAR", "status": "VARCHAR", "updated_at": "VARCHAR"}),
}


# ---------- 1. Bronze ----------
def _parse(topic: str, message) -> tuple[dict | None, str | None]:
    """Một tin Kafka → (dòng Bronze, None) hoặc (None, lý do bị cách ly)."""
    try:
        key_id = json.loads(message.key())["id"]
        if not re.fullmatch(SOURCES[topic][1], key_id):
            return None, f"mã '{key_id}' sai dạng {SOURCES[topic][1]}"
        row = {"topic": topic, "offset_id": message.offset(), "key_id": key_id}
        if message.value() is None:                      # tombstone: tin rỗng đi sau tin xóa
            return row | {"op": "tombstone", "after_json": None, "source_ms": message.timestamp()[1]}, None
        value = json.loads(message.value())
        op, after = value["op"], value["after"]
        if op not in ("c", "u", "r", "d"):
            return None, f"op '{op}' không hợp lệ"
        if op != "d" and (after is None or after["id"] != key_id):
            return None, "phần after thiếu hoặc khác mã khóa"
        after_json = json.dumps(after, ensure_ascii=False) if after else None
        return row | {"op": op, "after_json": after_json, "source_ms": value["source"]["ts_ms"]}, None
    except (TypeError, KeyError, ValueError) as e:
        return None, f"phong bì hỏng: {type(e).__name__} {e}"


def _read_topic(consumer: Consumer, topic: str, start: int) -> list:
    """Đọc từ offset `start` tới cuối topic tại thời điểm này."""
    part = TopicPartition(topic, 0, start)
    low, high = consumer.get_watermark_offsets(part, timeout=10)
    if start > high or start < low:
        # Kafka bị xóa hoặc đã mất tin cũ. Không đoán: báo lỗi để người vận hành xử lý (xem docs/INTEGRATION-P2.md)
        raise RuntimeError(f"{topic}: cần đọc từ offset {start} nhưng Kafka chỉ còn [{low}, {high})")
    end = min(high, start + MAX_EVENTS)
    if start == end:
        return []
    consumer.assign([part])
    messages, deadline = [], time.monotonic() + 60
    while not messages or messages[-1].offset() < end - 1:
        if time.monotonic() > deadline:
            raise RuntimeError(f"{topic}: đọc Kafka quá 60 giây")
        for m in consumer.consume(num_messages=1000, timeout=1):
            if m.error():
                if m.error().code() == KafkaError._PARTITION_EOF:
                    continue
                raise RuntimeError(f"{topic}: {m.error()}")
            messages.append(m)
    return [m for m in messages if m.offset() < end]


def bronze(run_id: str, outputs: dict) -> dict:
    current = lake.table(BRONZE)
    rows, quarantined, progress = [], 0, []
    consumer = Consumer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"], "group.id": "pipeline-bronze",
                         "enable.auto.commit": False, "auto.offset.reset": "error"})
    try:
        for topic in SOURCES:
            # Offset đã đọc tới đâu được ghi CÙNG commit Delta với dữ liệu, nên không bao giờ lệch nhau
            done = current.transaction_version(topic) if current else None
            messages = _read_topic(consumer, topic, 0 if done is None else done + 1)
            for m in messages:
                row, problem = _parse(topic, m)
                if row:
                    rows.append(row)
                else:
                    quarantined += 1
                    lake.put_json(f"quarantine/cdc/{topic}-{m.offset()}.json", {
                        "topic": topic, "offset": m.offset(), "reason": problem,
                        "key": repr(m.key())[:500], "value": repr(m.value())[:2000]})
            if messages:
                progress.append(Transaction(app_id=topic, version=messages[-1].offset()))
    finally:
        consumer.close()
    if progress:
        lake.append(BRONZE, pa.Table.from_pylist(rows, schema=BRONZE_SCHEMA), CommitProperties(app_transactions=progress))
        current = lake.table(BRONZE)
    outputs[BRONZE] = len(rows)
    manifest = lake.get_json("manifests/latest.json")
    # pending: còn dữ liệu đã vào Bronze nhưng chưa lên Gold (lượt trước hỏng giữa chừng) → DAG phải chạy tiếp
    pending = current is not None and (manifest is None or manifest["bronze_version"] != current.version())
    return {"changed": bool(rows), "pending": pending, "rows": len(rows), "quarantined": quarantined}


# ---------- 2. Silver ----------
def silver(run_id: str, outputs: dict) -> dict:
    current = lake.table(BRONZE)
    if current is None:
        raise RuntimeError("Bronze chưa có dữ liệu")
    db, changed = duckdb.connect(), False
    db.register("cdc", current.to_pyarrow_table())
    for topic, (name, _, columns) in SOURCES.items():
        picked = ", ".join(f"json_extract_string(after_json, '$.{c}')::{t} AS {c}" for c, t in columns.items())
        latest = db.execute(f"""
            SELECT {picked} FROM (
                SELECT *, row_number() OVER (PARTITION BY key_id ORDER BY offset_id DESC) AS newest
                FROM cdc WHERE topic = ? AND op <> 'tombstone')
            WHERE newest = 1 AND op <> 'd' ORDER BY id""", [topic]).to_arrow_table()
        _, wrote = lake.overwrite_if_changed(f"silver/{name}", latest)
        outputs[f"silver/{name}"], changed = latest.num_rows, changed or wrote
    lake.put_json("manifests/silver.json", {"bronze_version": current.version()})
    return {"changed": changed, "rows": dict(outputs)}


# ---------- 3. Contract ----------
def contract(run_id: str, outputs: dict) -> dict:
    source = lake.get_json("manifests/silver.json")["bronze_version"]
    return check(["accounts", "orders", "credit_requests"], run_id, source)


# ---------- 4. Gold ----------
def gold(run_id: str, outputs: dict) -> dict:
    db = duckdb.connect()
    for name in ("accounts", "orders", "credit_requests"):
        db.register(name, lake.read(f"silver/{name}"))
    # Định nghĩa của nhóm (docs/INTEGRATION-P2.md): đơn xác nhận = confirmed + paid; yêu cầu mở = submitted
    facts = db.execute("""
        SELECT a.id AS account_id, a.display_name, a.region, a.segment, a.status, a.credit_vnd,
               coalesce(o.n, 0)::BIGINT AS confirmed_orders, coalesce(o.total, 0)::BIGINT AS confirmed_total_vnd,
               coalesce(r.n, 0)::BIGINT AS open_requests
        FROM accounts a
        LEFT JOIN (SELECT account_id, count(*) n, sum(amount_vnd) total FROM orders
                   WHERE status IN ('confirmed', 'paid') GROUP BY 1) o ON o.account_id = a.id
        LEFT JOIN (SELECT account_id, count(*) n FROM credit_requests WHERE status = 'submitted' GROUP BY 1) r
               ON r.account_id = a.id
        ORDER BY a.id""").to_arrow_table()
    db.register("facts", facts)
    regions = db.execute("""
        SELECT region, count(*)::BIGINT AS accounts, sum(credit_vnd)::BIGINT AS credit_vnd,
               sum(confirmed_orders)::BIGINT AS confirmed_orders, sum(confirmed_total_vnd)::BIGINT AS confirmed_total_vnd,
               sum(open_requests)::BIGINT AS open_requests
        FROM facts GROUP BY region ORDER BY region""").to_arrow_table()
    version, changed = lake.overwrite_if_changed("gold/account_facts", facts)
    lake.overwrite_if_changed("gold/region_summary", regions)
    outputs["gold/account_facts"], outputs["gold/region_summary"] = facts.num_rows, regions.num_rows
    return {"changed": changed, "version": version}


# ---------- 5. Publish ----------
def prepare_serving() -> None:
    """Bảng đọc nhanh của bản Gold đang công bố. Vai `ingest` tạo nên cũng là chủ bảng; agent_app chỉ được đọc."""
    with psycopg.connect(os.environ["INGEST_DATABASE_URL"]) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serving.account_features (
              account_id text PRIMARY KEY, display_name text NOT NULL, region text NOT NULL, segment text NOT NULL,
              status text NOT NULL, credit_vnd bigint NOT NULL, confirmed_orders bigint NOT NULL,
              confirmed_total_vnd bigint NOT NULL, open_requests bigint NOT NULL, gold_version bigint NOT NULL)""")


def publish(run_id: str, outputs: dict) -> dict:
    facts_table, regions_table = lake.table("gold/account_facts"), lake.table("gold/region_summary")
    version, facts = facts_table.version(), facts_table.to_pyarrow_table()
    columns = facts.column_names
    with psycopg.connect(os.environ["INGEST_DATABASE_URL"]) as conn:      # MỘT transaction: hoặc đổi hết, hoặc không đổi gì
        conn.execute("DELETE FROM serving.account_features WHERE account_id <> ALL(%s)", (facts["account_id"].to_pylist(),))
        conn.cursor().executemany(
            f"INSERT INTO serving.account_features ({', '.join(columns)}, gold_version)"
            f" VALUES ({', '.join(['%s'] * (len(columns) + 1))}) ON CONFLICT (account_id) DO UPDATE SET "
            + ", ".join(f"{c} = excluded.{c}" for c in [*columns[1:], "gold_version"]),
            [(*row.values(), version) for row in facts.to_pylist()])
    outputs["serving.account_features"] = facts.num_rows

    manifest = lake.get_json("manifests/latest.json")
    changed = manifest is None or manifest["gold_version"] != version
    if changed:
        now = datetime.now(timezone.utc)
        newest_ms = duckdb.connect().register("cdc", lake.read(BRONZE)).execute(
            "SELECT max(source_ms) FROM cdc").fetchone()[0]
        manifest = {"gold_version": version, "region_summary_version": regions_table.version(),
                    "published_at": now.isoformat(), "cdc_delay_seconds": round(now.timestamp() - newest_ms / 1000, 1)}
    manifest["bronze_version"] = lake.get_json("manifests/silver.json")["bronze_version"]
    lake.put_json("manifests/latest.json", manifest)
    return {"changed": changed, **manifest}
