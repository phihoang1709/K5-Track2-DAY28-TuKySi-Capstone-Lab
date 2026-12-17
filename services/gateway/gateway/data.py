import hashlib
import os
from typing import Annotated, Any, Literal

import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import Field, StringConstraints

from .server import ToolError, secret

Account = Annotated[str, Field(pattern=r"^C-[0-9]+$", max_length=64)]
Limit = Annotated[int, Field(strict=True, ge=1, le=200)]
DATASETS = {
    "crm.accounts": "id, display_name, region, segment, status, credit_vnd, updated_at",
    "erp.orders": "id, account_id, amount_vnd, status, updated_at",
    "erp.credit_requests": "id, account_id, requested_vnd, reason, status, updated_at",
    "gold.account_facts": "account_id, credit_vnd, confirmed_total_vnd, gold_version",
    "gold.region_summary": "Tổng hợp theo vùng của bản Gold đã công bố.",
    "docs": "doc_id, title, category, min_role, content",
}


async def connect(*, write=False):
    return await psycopg.AsyncConnection.connect(
        host=os.getenv("PG_HOST", "postgres"),
        dbname="capstone",
        user="agent_app",
        password=secret("APP_DB_PASSWORD"),
        connect_timeout=4,
        row_factory=dict_row,
        options="-c statement_timeout=6000" + ("" if write else " -c default_transaction_read_only=on"),
    )


async def select(query, args=()):
    async with await connect() as db:
        return await (await db.execute(query, args)).fetchall()


async def describe_dataset(name: str | None = None) -> dict[str, Any]:
    """Mọi vai trò. Liệt kê bộ dữ liệu hoặc mô tả một bảng theo name, ví dụ crm.accounts."""
    if not name:
        return DATASETS
    for key, value in DATASETS.items():
        if name in {key, key.split(".")[-1]}:
            return {key: value}
    raise ToolError("Không có bộ dữ liệu này.")


async def read_crm(
    account_id: Account | None = None,
    region: Annotated[str, Field(min_length=1, max_length=100)] | None = None,
    segment: Literal["sme", "mid", "enterprise"] | None = None,
    limit: Limit = 20,
) -> dict[str, Any]:
    """Viewer, analyst, admin. Đọc tên, vùng và hạn mức CRM theo mã C-..., vùng hoặc phân khúc, tối đa 200 dòng."""
    rows = await select(
        """SELECT id, display_name, region, segment, status, credit_vnd, updated_at
           FROM crm.accounts WHERE (%(id)s::text IS NULL OR id=%(id)s)
           AND (%(region)s::text IS NULL OR region=%(region)s)
           AND (%(segment)s::text IS NULL OR segment=%(segment)s)
           ORDER BY id LIMIT %(limit)s""",
        {"id": account_id, "region": region, "segment": segment, "limit": limit},
    )
    return {"rows": rows}


async def read_erp(
    account_id: Account | None = None,
    kind: Literal["orders", "credit_requests"] = "orders",
    status: Literal["draft", "confirmed", "paid", "submitted", "approved", "rejected"] | None = None,
    limit: Limit = 20,
) -> dict[str, Any]:
    """Analyst/admin. Đọc orders hoặc credit_requests ERP theo account_id, status, tối đa 200 dòng mới nhất."""
    query = (
        "SELECT id, account_id, amount_vnd, status, updated_at FROM erp.orders"
        if kind == "orders"
        else "SELECT id, account_id, requested_vnd, reason, status, updated_at FROM erp.credit_requests"
    )
    rows = await select(
        query
        + """ WHERE (%(id)s::text IS NULL OR account_id=%(id)s)
                   AND (%(status)s::text IS NULL OR status=%(status)s)
                   ORDER BY updated_at DESC, id LIMIT %(limit)s""",
        {"id": account_id, "status": status, "limit": limit},
    )
    return {"rows": rows}


async def pipeline(path):
    async with httpx.AsyncClient(
        timeout=8, base_url=os.getenv("PIPELINE_URL", "http://pipeline:8000")
    ) as client:
        result = await client.get(path, headers={"Authorization": "Bearer " + secret("PIPELINE_TOKEN")})
        if result.status_code == 404:
            raise ToolError("Không tìm thấy dữ liệu đã công bố.")
        return result.raise_for_status().json()


async def query_gold(
    view: Literal["account_facts", "region_summary"] = "account_facts",
    account_id: Account | None = None,
) -> dict[str, Any]:
    """Viewer, analyst, admin. Doanh thu xác nhận theo account_id (account_facts) hoặc vùng (region_summary), kèm gold_version."""
    if view == "region_summary":
        if account_id:
            raise ToolError("region_summary không nhận account_id.")
        # P2 returns a bare list for regions. Avoid labeling it with a newer publication.
        before = await pipeline("/publication")
        rows = await pipeline("/gold/region_summary")
        after = await pipeline("/publication")
        if before != after or not isinstance(rows, list):
            raise ToolError("Không xác định được phiên bản tổng hợp vùng. Hãy thử lại.")
        result = {"gold_version": before.get("gold_version"), "rows": rows}
    elif account_id:
        result = await pipeline(f"/facts/{account_id}")
    else:
        rows = await pipeline("/gold/account_facts?limit=200")
        version = rows[0].get("gold_version") if rows else (await pipeline("/publication"))["gold_version"]
        result = {"gold_version": version, "rows": rows}
    if not isinstance(result, dict):
        raise ToolError("Pipeline chưa cung cấp phiên bản Gold.")
    rows = result.get("rows", result.get("data", result.get("facts", result)))
    if isinstance(rows, dict):
        rows = [rows]
    version = result.get("gold_version")
    if (
        version is None
        or not isinstance(rows, list)
        or any(r.get("gold_version", version) != version for r in rows)
    ):
        raise ToolError("Phiên bản Gold thiếu hoặc không nhất quán.")
    return {"gold_version": version, "rows": rows}


async def get_lineage(limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 10) -> dict[str, Any]:
    """Viewer, analyst, admin. Xem nguồn gốc dữ liệu qua 1–100 sự kiện pipeline mới nhất."""
    events = await pipeline(f"/lineage/events?limit={limit}")
    return events if isinstance(events, dict) else {"events": events}


async def create_credit_request(
    account_id: Account,
    requested_vnd: Annotated[int, Field(strict=True, gt=0, le=5_000_000_000)],
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)],
    idempotency_key: Annotated[str, Field(min_length=8, max_length=80, pattern=r"^\S+$")],
) -> dict[str, Any]:
    """Analyst/admin sau phê duyệt. Tạo yêu cầu ERP theo mã khách, số tiền từ 1 đồng đến 5 tỷ đồng, lý do và khóa 8–80 ký tự. Gửi lại dùng cùng khóa."""
    number = int.from_bytes(hashlib.sha256(idempotency_key.encode()).digest()[:16], "big")
    async with await connect(write=True) as db:
        try:
            row = await (
                await db.execute(
                    """INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key)
                   VALUES (%s, %s, %s, %s, 'submitted', %s)
                   ON CONFLICT (idempotency_key) DO NOTHING RETURNING id, status""",
                    (f"R-{number}", account_id, requested_vnd, reason, idempotency_key),
                )
            ).fetchone()
        except psycopg.errors.ForeignKeyViolation:
            raise ToolError("Tài khoản không tồn tại.") from None
        created = row is not None
        if not created:
            # A second statement sees the winning transaction under READ COMMITTED.
            row = await (
                await db.execute(
                    """SELECT id, status, reason FROM erp.credit_requests
                   WHERE idempotency_key=%s AND account_id=%s AND requested_vnd=%s""",
                    (idempotency_key, account_id, requested_vnd),
                )
            ).fetchone()
            # P4 normalizes whitespace and case before hashing the request.
            if not row or " ".join((row["reason"] or "").lower().split()) != " ".join(reason.lower().split()):
                raise ToolError("Khóa đã được dùng cho yêu cầu khác.")
        return {
            "request_id": row["id"],
            "status": row["status"],
            "created": created,
            "idempotent_replay": not created,
        }
