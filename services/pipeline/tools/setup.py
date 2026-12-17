"""Chạy MỘT lần khi dựng hệ: nạp dữ liệu mẫu, đăng ký Debezium, chờ ảnh chụp đầu tiên xong.
Chạy lại không hỏng gì: cái gì đã có thì bỏ qua."""
import os
import time

import httpx
import psycopg
from confluent_kafka import Consumer, TopicPartition

from pipeline.tools.generate import generate

CONNECT, NAME = os.environ["CONNECT_URL"], "day28-postgres"
CONNECTOR = {
    "connector.class": "io.debezium.connector.postgresql.PostgresConnector", "tasks.max": "1", "plugin.name": "pgoutput",
    "database.hostname": "postgres", "database.port": "5432", "database.dbname": "capstone",
    "database.user": "cdc", "database.password": os.environ["CDC_PASSWORD"],
    "topic.prefix": "vin", "slot.name": "day28_slot", "publication.name": "day28_publication",
    "publication.autocreate.mode": "disabled", "snapshot.mode": "initial",
    "table.include.list": "crm.accounts,erp.orders,erp.credit_requests",
    "key.converter": "org.apache.kafka.connect.json.JsonConverter", "key.converter.schemas.enable": "false",
    "value.converter": "org.apache.kafka.connect.json.JsonConverter", "value.converter.schemas.enable": "false",
    "topic.creation.default.partitions": "1", "topic.creation.default.replication.factor": "1",
    "topic.creation.default.retention.ms": "-1",
    # Nhịp tim (Day 18, M4): airflow và litellm cũng ghi WAL, không có nhịp thì slot đứng yên và WAL phình to
    "heartbeat.interval.ms": "30000", "heartbeat.action.query": "SELECT pg_logical_emit_message(false, 'heartbeat', now()::text)",
}


def wait(what: str, ready, seconds: int = 180):
    deadline = time.monotonic() + seconds
    while True:
        try:
            if (value := ready()) is not None:
                return value
            problem = "chưa sẵn sàng"
        except (httpx.HTTPError, OSError) as e:
            problem = e
        if time.monotonic() > deadline:
            raise SystemExit(f"{what}: quá {seconds} giây, {problem}")
        time.sleep(2)


with psycopg.connect(os.environ["ADMIN_DATABASE_URL"]) as db:
    if db.execute("SELECT count(*) FROM crm.accounts").fetchone()[0] == 0:
        for name, rows in generate(int(os.environ["DATA_SEED"])).items():
            with db.cursor().copy(f"COPY {name} ({', '.join(rows[0])}) FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(tuple(row.values()))
    tables = ("crm.accounts", "erp.orders", "erp.credit_requests")
    counts = {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
print("dữ liệu nguồn:", counts)

wait("Debezium", lambda: httpx.get(f"{CONNECT}/connectors").raise_for_status())
httpx.put(f"{CONNECT}/connectors/{NAME}/config", json=CONNECTOR, timeout=60).raise_for_status()


def running():
    r = httpx.get(f"{CONNECT}/connectors/{NAME}/status")
    if r.status_code == 404:
        return None
    states = [r.json()["connector"]["state"], *(t["state"] for t in r.json()["tasks"])]
    if "FAILED" in states:
        raise SystemExit(f"connector hỏng: {r.text[:1500]}")
    return True if len(states) == 2 and set(states) == {"RUNNING"} else None


wait("connector RUNNING", running)
consumer = Consumer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"], "group.id": "setup"})


def snapshot_done():
    known = consumer.list_topics(timeout=10).topics
    if any(f"vin.{t}" not in known for t in tables):
        return None
    sizes = {t: consumer.get_watermark_offsets(TopicPartition(f"vin.{t}", 0), timeout=10)[1] for t in tables}
    return sizes if all(sizes[t] >= counts[t] for t in tables) else None


print("connector RUNNING, số tin trong Kafka:", wait("ảnh chụp đầu tiên", snapshot_done))
consumer.close()
