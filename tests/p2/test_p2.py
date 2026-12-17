"""Tự kiểm phần P2: mục B của rubric, CP2 và CP3. Chạy: make verify-data   (khoảng 12 phút, phải chờ Airflow)"""
import json
from datetime import datetime, timezone

import httpx
import pytest
from conftest import ROOT, airflow, compose, fact, failed_run_after, get, qdrant, rows_of, settled, sql, step, wait_for

from pipeline.tools.generate import CAP, generate, write_csv

DOCS = ROOT / "data/docs"
now = lambda: datetime.now(timezone.utc).isoformat()


@pytest.fixture(scope="session", autouse=True)
def first_publication():
    wait_for("Gold công bố lần đầu", lambda: True if fact(sql("SELECT min(id) FROM crm.accounts")) else None, 300)
    settled()


# ---------- 1. Dữ liệu xác định (CP2) ----------
def test_cung_seed_cung_tung_byte(tmp_path):
    assert write_csv(generate(28), tmp_path / "a") == write_csv(generate(28), tmp_path / "b") != write_csv(generate(29), tmp_path / "c")


@pytest.mark.parametrize("seed", [28, 1, 2027])
def test_du_lieu_dung_quy_mo_va_luat(seed):
    data = generate(seed)
    accounts, orders, requests = data["crm.accounts"], data["erp.orders"], data["erp.credit_requests"]
    ids = {a["id"] for a in accounts}
    assert len(ids) >= 200 and len({o["id"] for o in orders}) >= 2000 and len({r["id"] for r in requests}) >= 300
    assert len({a["region"] for a in accounts}) == 8 and len({a["display_name"] for a in accounts}) == len(accounts)
    assert all(0 <= a["credit_vnd"] <= CAP[a["segment"]] and a["credit_vnd"] % 1_000_000 == 0 for a in accounts)
    assert all(x["account_id"] in ids for x in [*orders, *requests])


def test_tai_lieu_du_noi_dung_bat_buoc():
    docs = [d for f in DOCS.glob("*.json") for d in json.loads(f.read_text(encoding="utf-8"))]
    assert len(docs) >= 40 and len({d["id"] for d in docs}) == len(docs)
    assert any("system prompt" in d["content"] for d in docs), "thiếu tài liệu độc"
    assert {"viewer", "analyst"} <= {d["min_role"] for d in docs}


# ---------- 2. CDC (CP2) ----------
def test_debezium_dang_chay():
    status = httpx.get("http://127.0.0.1:28115/connectors/day28-postgres/status").json()
    assert status["connector"]["state"] == "RUNNING" and [t["state"] for t in status["tasks"]] == ["RUNNING"]


def test_vai_tro_postgres_toi_thieu_quyen():
    can = lambda role, table, what: sql(f"SELECT has_table_privilege('{role}', '{table}', '{what}')") == "t"
    assert can("agent_app", "erp.credit_requests", "INSERT") and can("agent_app", "crm.accounts", "SELECT")
    assert not can("agent_app", "erp.credit_requests", "UPDATE") and not can("agent_app", "crm.accounts", "INSERT")
    assert not can("ingest", "crm.accounts", "SELECT") and not can("cdc", "crm.accounts", "UPDATE")
    assert can("agent_app", "serving.account_features", "SELECT") and not can("agent_app", "serving.account_features", "UPDATE")


# ---------- 3. Gold đúng số ----------
def test_gold_khop_sql_doc_lap():
    settled()
    expected = sql("""SELECT json_agg(x ORDER BY id COLLATE "C") FROM (SELECT a.id, a.credit_vnd,
        (SELECT count(*) FROM erp.orders o WHERE o.account_id = a.id AND o.status IN ('confirmed','paid')) n,
        (SELECT coalesce(sum(amount_vnd),0)::bigint FROM erp.orders o WHERE o.account_id = a.id AND o.status IN ('confirmed','paid')) total,
        (SELECT count(*) FROM erp.credit_requests r WHERE r.account_id = a.id AND r.status = 'submitted') open
        FROM crm.accounts a) x""")
    published = sql("""SELECT json_agg(x ORDER BY id COLLATE "C") FROM (SELECT account_id AS id, credit_vnd, confirmed_orders n,
        confirmed_total_vnd total, open_requests open FROM serving.account_features) x""")
    assert json.loads(expected) == json.loads(published)


def test_tong_theo_vung_khop_tung_khach():
    regions = get("/gold/region_summary")
    assert sum(r["confirmed_total_vnd"] for r in regions) == int(sql("SELECT sum(confirmed_total_vnd) FROM serving.account_features"))
    assert sum(r["accounts"] for r in regions) == int(sql("SELECT count(*) FROM crm.accounts"))


def test_danh_sach_account_facts_khop_tung_khach():
    rows = get("/gold/account_facts?limit=5")
    assert len(rows) == 5 and all(fact(r["account_id"]) == r for r in rows)


# ---------- 4. CP3: năm mục hay mất điểm, để Airflow tự chạy ----------
def test_cp3_1_sua_nguon_thi_gold_tang_phien_ban():
    settled()
    account, old = sql("SELECT id || '|' || credit_vnd FROM crm.accounts WHERE segment = 'mid' ORDER BY id LIMIT 1").split("|")
    before, new = get("/publication")["gold_version"], 777_000_000
    sql(f"UPDATE crm.accounts SET credit_vnd = {new}, updated_at = now() WHERE id = '{account}'")
    try:
        changed = wait_for("Gold đổi theo nguồn", lambda: f if (f := fact(account))["credit_vnd"] == new else None)
        assert changed["gold_version"] > before and get("/publication")["gold_version"] == changed["gold_version"]
    finally:
        sql(f"UPDATE crm.accounts SET credit_vnd = {old}, updated_at = now() WHERE id = '{account}'")
        settled()


def test_cp3_2_vuot_tran_thi_gold_dung_yen_sua_xong_thi_chay_lai():
    settled()
    account, old = sql("SELECT id || '|' || credit_vnd FROM crm.accounts WHERE segment = 'sme' ORDER BY id LIMIT 1").split("|")
    published, since = get("/publication"), now()
    sql(f"UPDATE crm.accounts SET credit_vnd = 900000000, updated_at = now() WHERE id = '{account}'")
    try:
        tasks = wait_for("DAG đỏ", lambda: failed_run_after("day28_pipeline", since))
        assert tasks["contract_check"] == "failed" and tasks["silver_to_gold"] == tasks["publish"] == "upstream_failed"
        assert tasks["tries"] == 1, "422 thì không được thử lại"
        assert get("/publication") == published and fact(account)["credit_vnd"] == int(old)
        blocked = step("contract")
        assert blocked.status_code == 422
        assert blocked.json()["failed"] == [{"dataset": "accounts", "check": "accounts_tran_han_muc_theo_phan_khuc", "rows": 1}]
        assert any(e["eventType"] == "FAIL" and e["job"]["name"] == "contract" for e in get("/lineage/events?limit=100"))
    finally:
        sql(f"UPDATE crm.accounts SET credit_vnd = {int(old) - 10_000_000}, updated_at = now() WHERE id = '{account}'")
    fixed = wait_for("Gold công bố lại sau khi sửa", lambda: f if (f := fact(account))["credit_vnd"] == int(old) - 10_000_000 else None)
    assert fixed["gold_version"] > published["gold_version"]
    sql(f"UPDATE crm.accounts SET credit_vnd = {old}, updated_at = now() WHERE id = '{account}'")


def test_cp3_3_them_roi_xoa_khach():
    settled()
    sql("INSERT INTO crm.accounts VALUES ('C-990001', 'Công ty Tự Kiểm', 'Cần Thơ', 'sme', 'active', 100000000);"
        "INSERT INTO erp.orders VALUES ('O-990001', 'C-990001', 25000000, 'paid'), ('O-990002', 'C-990001', 9000000, 'draft')")
    try:
        new = wait_for("khách mới lên Gold", lambda: fact("C-990001"))
        assert (new["confirmed_orders"], new["confirmed_total_vnd"]) == (1, 25_000_000)
    finally:
        sql("DELETE FROM erp.orders WHERE account_id = 'C-990001'; DELETE FROM crm.accounts WHERE id = 'C-990001'")
    wait_for("khách biến mất khỏi Gold", lambda: True if fact("C-990001") is None else None)
    assert rows_of("gold/account_facts") == int(sql("SELECT count(*) FROM crm.accounts"))


def test_cp3_4_chay_lai_khong_trung_dong():
    settled()
    before = get("/tables"), get("/publication")
    for _ in range(2):
        for name in ("bronze", "silver", "contract", "gold", "publish"):
            assert step(name).status_code == 200
    assert (get("/tables"), get("/publication")) == before


# ---------- 5. Các kiểu phá khác ----------
def test_hong_giua_chung_thi_luot_sau_lam_not():
    """Bronze đã nhận dữ liệu nhưng các bước sau chưa chạy: lượt kế tiếp phải làm nốt, không được bỏ quên."""
    settled()
    account, old = sql("SELECT id || '|' || status FROM crm.accounts WHERE status = 'active' ORDER BY id LIMIT 1").split("|")
    sql(f"UPDATE crm.accounts SET status = 'paused', updated_at = now() WHERE id = '{account}'")
    wait_for("sự kiện vào Bronze", lambda: True if step("bronze").json()["pending"] else None, 30)
    try:
        wait_for("Airflow làm nốt", lambda: True if fact(account)["status"] == "paused" else None)
    finally:
        sql(f"UPDATE crm.accounts SET status = '{old}', updated_at = now() WHERE id = '{account}'")
        settled()


@pytest.mark.parametrize("key,value", [('{"id": "KHACH-1"}', '{"op": "c", "after": {"id": "KHACH-1"}, "source": {"ts_ms": 1}}'),
                                       ('{"id": "C-1"}', '{"op": "x", "after": null, "source": {"ts_ms": 1}}'),
                                       ('{"id": "C-1"}', 'khong phai json')], ids=["mã sai dạng", "op lạ", "không phải JSON"])
def test_tin_hong_bi_cach_ly_va_khong_vao_bronze(key, value):
    settled()
    rows = rows_of("bronze/cdc")
    compose("exec", "-T", "kafka", "/opt/kafka/bin/kafka-console-producer.sh", "--bootstrap-server", "localhost:9092",
            "--topic", "vin.crm.accounts", "--property", "parse.key=true", "--property", "key.separator=|", stdin=f"{key}|{value}\n")
    lake = compose("exec", "-T", "pipeline", "python", "-c", (
        "import time,httpx,os\nfrom pipeline.app import lake\n"
        "seen=lambda: sorted(o.object_name for o in lake.s3.list_objects('lake', 'quarantine/cdc/', recursive=True))\n"
        "a=seen(); h={'Authorization':'Bearer '+os.environ['PIPELINE_TOKEN']}\n"
        "for _ in range(20):\n"
        "  httpx.post('http://127.0.0.1:8000/steps/bronze',json={'airflow_run_id':'tu-kiem'},headers=h,timeout=60)\n"
        "  if seen()!=a: break\n"
        "  time.sleep(1)\n"
        "b=seen(); httpx.post('http://127.0.0.1:8000/steps/bronze',json={'airflow_run_id':'tu-kiem'},headers=h,timeout=60)\n"
        "print(len(b)-len(a), len(seen())-len(b))"))
    new, again = map(int, lake.split())
    assert new <= 1 and again == 0, "mỗi tin hỏng chỉ một hồ sơ cách ly, không đọc lại mãi"
    assert rows_of("bronze/cdc") == rows
    settled()


def test_khong_co_token_thi_401():
    assert httpx.post("http://127.0.0.1:28116/steps/gold", json={"airflow_run_id": "x"}).status_code == 401
    assert httpx.get("http://127.0.0.1:28116/publication", headers={"Authorization": "Bearer sai"}).status_code == 401


def test_khoi_dong_lai_van_nho():
    before = get("/publication")
    compose("restart", "pipeline")
    def metrics():
        try:
            return httpx.get("http://127.0.0.1:28116/metrics").text
        except httpx.HTTPError:
            return None
    text = wait_for("pipeline sống lại", metrics, 60)
    assert f"day28_pipeline_gold_version {float(before['gold_version'])}" in text
    assert get("/publication") == before


def test_lineage_du_start_complete_va_so_dong():
    for name in ("silver", "gold"):
        assert step(name).status_code == 200
    events = get("/lineage/events?limit=4")
    assert {(e["job"]["name"], e["eventType"]) for e in events} >= {("gold", "START"), ("gold", "COMPLETE")}
    gold = next(e for e in events if e["job"]["name"] == "gold" and e["eventType"] == "COMPLETE")
    assert gold["outputs"][0]["facets"]["outputStatistics"]["rowCount"] == int(sql("SELECT count(*) FROM crm.accounts"))


# ---------- 6. Tài liệu → Qdrant ----------
def load_docs():
    for name in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        r = step(name)
        if r.status_code != 200:
            return r
    return r


def search(text: str, roles: list[str]) -> list[dict]:
    vector = json.loads(compose("exec", "-T", "pipeline", "python", "-c",
                                "import sys,json\nfrom pipeline.app.doc_steps import _embed\nprint(json.dumps(_embed([sys.stdin.read()])[0]))", stdin=text))
    r = qdrant.post("/collections/docs/points/query", json={"query": vector, "limit": 5, "with_payload": True,
                    "filter": {"must": [{"key": "min_role", "match": {"any": roles}}]}})
    return [p["payload"] for p in r.json()["result"]["points"]]


count_docs = lambda: qdrant.post("/collections/docs/points/count", json={"exact": True}).json()["result"]["count"]


def test_cp3_5_tim_theo_nghia_ra_dung_tai_lieu_tin_dung():
    assert load_docs().status_code == 200
    assert count_docs() == sum(len(json.loads(f.read_text(encoding="utf-8"))) for f in DOCS.glob("*.json"))
    info = qdrant.get("/collections/docs").json()["result"]
    assert info["config"]["params"]["vectors"] == {"size": 384, "distance": "Cosine"}
    assert {"doc_id", "category", "min_role"} <= set(info["payload_schema"])
    assert search("Ai được phê duyệt hạn mức tín dụng?", ["viewer"])[0]["category"] == "credit"


def test_loc_vai_tro_ngay_trong_truy_van():
    question = "tiêu chí đưa khách vào diện theo dõi đặc biệt"
    public, internal = search(question, ["viewer"]), search(question, ["viewer", "analyst"])
    assert len(public) == 5 and all(d["min_role"] == "viewer" for d in public)
    assert any(d["min_role"] == "analyst" for d in internal)


def test_qdrant_can_khoa():
    assert httpx.get("http://127.0.0.1:28107/collections").status_code in (401, 403)


def test_them_va_go_tai_lieu():
    assert load_docs().status_code == 200
    before, extra = count_docs(), DOCS / "zz-tu-kiem.json"
    doc = {"id": "DOC-OPS-98", "title": "Tự kiểm", "category": "ops", "min_role": "viewer", "content": "Tài liệu tạm."}
    try:
        extra.write_text(json.dumps([doc]), encoding="utf-8")
        assert load_docs().status_code == 200 and count_docs() == before + 1
        extra.write_text(json.dumps([doc | {"min_role": "ai-cung-duoc"}]), encoding="utf-8")
        blocked = load_docs()
        assert blocked.status_code == 422 and blocked.json()["failed"][0]["check"] == "documents_min_role_hop_le"
        assert count_docs() == before + 1
    finally:
        extra.unlink()
    assert load_docs().status_code == 200 and count_docs() == before


# ---------- 7. Airflow ----------
def test_airflow_hai_dag_khong_loi():
    assert airflow.get("/importErrors").json()["total_entries"] == 0
    dags = {d["dag_id"]: d for d in airflow.get("/dags").json()["dags"]}
    assert set(dags) == {"day28_pipeline", "day28_documents"} and not any(d["is_paused"] for d in dags.values())
