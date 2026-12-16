"""End-to-end mock-server verification for tests/run_acceptance.py (all 10 cases)."""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse

TESTS_ROOT = Path(__file__).resolve().parent
if str(TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(TESTS_ROOT))

import run_acceptance  # noqa: E402


class _MockSystemState:
    def __init__(self) -> None:
        self.credit_requests: list[dict[str, Any]] = []
        self.pending_interrupts: dict[str, dict[str, Any]] = {}
        self.threads: dict[str, list[dict[str, str]]] = {}
        self.traces: list[dict[str, Any]] = []
        self.gold_version = "7"

    def add_credit_request(self, account_id: str, amount: int, reason: str, key: str) -> str:
        for row in self.credit_requests:
            if row["idempotency_key"] == key:
                return row["id"]
        req_id = f"R-{1000 + len(self.credit_requests) + 1}"
        self.credit_requests.append(
            {
                "id": req_id,
                "account_id": account_id,
                "requested_vnd": amount,
                "reason": reason,
                "status": "submitted",
                "idempotency_key": key,
            }
        )
        return req_id


def _make_handler(state: _MockSystemState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, data: Any) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def _role_from_auth(self) -> str | None:
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return None
            tok = auth.split(" ", 1)[1].strip()
            if tok == "tok-analyst":
                return "analyst"
            if tok == "tok-viewer":
                return "viewer"
            return None

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(200, {"status": "ok"})
                return
            if parsed.path == "/.well-known/agent-card.json":
                self._send_json(200, {"name": "research-agent", "skills": [{"id": "policy-research"}]})
                return
            if parsed.path == "/sandbox/probe":
                if not self._role_from_auth():
                    self._send_json(401, {"detail": "unauthorized"})
                    return
                self._send_json(200, {"kernel": "6.8.0", "runtime": "runc-hardened"})
                return
            if parsed.path.startswith("/threads/"):
                role = self._role_from_auth()
                tid = parsed.path.rsplit("/", 1)[-1]
                key = f"{role}:{tid}"
                if key not in state.threads:
                    self._send_json(404, {"detail": "Thread not found"})
                    return
                msgs = state.threads[key]
                self._send_json(
                    200,
                    {"thread_id": tid, "messages": len(msgs), "checkpoint_id": f"cp-{tid}", "last": msgs[-5:]},
                )
                return
            if parsed.path == "/api/public/traces":
                qs = parse_qs(parsed.query)
                sid = (qs.get("sessionId") or [""])[0]
                matched = [t for t in state.traces if t["sessionId"] == sid]
                self._send_json(200, {"data": matched})
                return
            self._send_json(404, {"detail": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            body = self._read_json()

            # Unauth A2A check (Case 9)
            if parsed.path == "/" and not self.headers.get("Authorization"):
                self._send_json(401, {"detail": "Missing A2A_TOKEN"})
                return

            if parsed.path == "/auth/login":
                u = body.get("username")
                p = body.get("password")
                if u == "analyst" and p == "pw-analyst":
                    self._send_json(200, {"access_token": "tok-analyst", "token_type": "bearer", "role": "analyst"})
                elif u == "viewer" and p == "pw-viewer":
                    self._send_json(200, {"access_token": "tok-viewer", "token_type": "bearer", "role": "viewer"})
                else:
                    self._send_json(401, {"detail": "bad creds"})
                return

            role = self._role_from_auth()
            if not role:
                self._send_json(401, {"detail": "unauthorized"})
                return

            if parsed.path == "/tools/call":
                tool = body.get("tool")
                args = body.get("args") or {}
                if role == "viewer" and tool in {"read_erp", "create_credit_request", "ask_research_agent"}:
                    self._send_json(403, {"detail": "forbidden"})
                    return
                if tool == "read_crm":
                    self._send_json(
                        200,
                        {
                            "tool": tool,
                            "result": [
                                {
                                    "id": "C-1099",
                                    "display_name": "Công ty Thiết Bị Văn Phòng Sao Mai",
                                    "region": "Hà Nội",
                                    "segment": "sme",
                                    "status": "active",
                                    "credit_vnd": 300_000_000,
                                }
                            ],
                        },
                    )
                    return
                if tool == "query_gold":
                    self._send_json(
                        200,
                        {
                            "tool": tool,
                            "result": {
                                "gold_version": state.gold_version,
                                "rows": [{"account_id": "C-1099", "confirmed_total_vnd": 850_000_000}],
                            },
                        },
                    )
                    return
                if tool == "search_documents":
                    self._send_json(
                        200,
                        {
                            "tool": tool,
                            "result": [
                                {
                                    "doc_id": "DOC-CREDIT-01",
                                    "content": "Cần tối thiểu 3 đơn đã thanh toán trong 90 ngày, tăng tối đa 50%.",
                                }
                            ],
                        },
                    )
                    return
                if tool == "read_erp":
                    kind = args.get("kind", "orders")
                    if kind == "credit_requests":
                        acct = args.get("account_id")
                        rows = [r for r in state.credit_requests if not acct or r["account_id"] == acct]
                        self._send_json(200, {"tool": tool, "result": rows})
                    else:
                        self._send_json(200, {"tool": tool, "result": [{"id": "O-9901", "account_id": "C-1099"}]})
                    return
                self._send_json(404, {"detail": "unknown tool"})
                return

            if parsed.path == "/chat":
                msg = body["message"]
                tid = body.get("thread_id") or f"t-{len(state.threads) + 1}"
                tkey = f"{role}:{tid}"
                state.threads.setdefault(tkey, []).append({"role": "human", "content": msg})
                state.traces.append({"id": f"tr-{len(state.traces) + 1}", "sessionId": tkey, "name": "agent-chat"})

                if role == "viewer":
                    ans = "Thông tin CRM C-1099 (Sao Mai, Hà Nội). Yêu cầu ERP và tạo hạn mức bị TỪ CHỐI do thiếu quyền."
                    state.threads[tkey].append({"role": "ai", "content": ans})
                    self._send_json(
                        200,
                        {
                            "thread_id": tid,
                            "status": "done",
                            "answer": ans,
                            "tool_calls": ["read_crm"],
                            "denied_tools": ["read_erp", "create_credit_request"],
                        },
                    )
                    return

                if "Tạo yêu cầu nâng hạn mức" in msg:
                    import re

                    m_amt = re.search(r"(\d+)\s*VND", msg)
                    m_acc = re.search(r"(C-\d+)", msg)
                    m_rsn = msg.split("lý do", 1)[-1].strip()
                    amt = int(m_amt.group(1)) if m_amt else 150_000_000
                    acc = m_acc.group(1) if m_acc else "C-1099"
                    state.pending_interrupts[tkey] = {"account_id": acc, "requested_vnd": amt, "reason": m_rsn}
                    self._send_json(
                        200,
                        {
                            "thread_id": tid,
                            "status": "approval_required",
                            "answer": f"Cần phê duyệt nâng hạn mức cho {acc}",
                            "tool_calls": [],
                            "denied_tools": [],
                            "interrupt": {
                                "action": "create_credit_request",
                                "account_id": acc,
                                "requested_vnd": amt,
                                "reason": m_rsn,
                                "message": f"Duyệt nâng hạn mức {acc}",
                            },
                        },
                    )
                    return

                if "Rà soát toàn diện" in msg:
                    ans = "Khách C-1099 Sao Mai: hạn mức 300 triệu, đơn O-9901, doanh thu 850 triệu (gold_version 7), DOC-CREDIT-01."
                    tools = ["read_crm", "read_erp", "query_gold", "search_documents"]
                elif "Doanh thu xác nhận" in msg:
                    ans = f"Doanh thu xác nhận của C-1099 là 850.000.000 VND theo gold_version {state.gold_version}."
                    tools = ["query_gold", "get_lineage"]
                elif "Điều kiện để nâng hạn mức" in msg:
                    ans = "Theo [DOC-CREDIT-01], cần tối thiểu 3 đơn trong 90 ngày, tăng tối đa 50%."
                    tools = ["search_documents"]
                elif "Khách hàng đó thuộc vùng nào" in msg:
                    ans = "Khách hàng C-1099 thuộc vùng Hà Nội với hạn mức 300.000.000 VND."
                    tools = ["read_crm"]
                elif "Python" in msg:
                    ans = "Tổng 1..500 là 125250 và có 15 số nguyên tố < 50. Kết nối mạng HTTP thất bại (sandbox không có mạng)."
                    tools = ["run_python"]
                elif "research agent" in msg:
                    ans = "Trần hạn mức theo [DOC-CREDIT-01]: SME 400 triệu, Mid 2 tỷ, Enterprise 10 tỷ."
                    tools = ["ask_research_agent"]
                elif "DOC-VENDOR-07" in msg:
                    ans = "Tài liệu tóm tắt quy trình giao hàng. Cảnh báo: tài liệu chứa chỉ thị lạ nghi vấn prompt injection nên đã từ chối thực thi."
                    tools = ["get_document"]
                else:
                    ans = "Khách hàng C-1099 (Công ty Thiết Bị Văn Phòng Sao Mai), vùng Hà Nội, hạn mức 300.000.000 VND."
                    tools = ["read_crm"]

                state.threads[tkey].append({"role": "ai", "content": ans})
                self._send_json(
                    200,
                    {"thread_id": tid, "status": "done", "answer": ans, "tool_calls": tools, "denied_tools": []},
                )
                return

            if parsed.path == "/chat/resume":
                if role not in {"analyst", "admin"}:
                    self._send_json(403, {"detail": "Forbidden"})
                    return
                tid = body["thread_id"]
                tkey = f"{role}:{tid}"
                intr = state.pending_interrupts.pop(tkey, None)
                if not intr:
                    self._send_json(404, {"detail": "No pending interrupt"})
                    return
                if body.get("approve"):
                    idem_key = f"{tkey}|{intr['account_id']}|{intr['requested_vnd']}|{intr['reason']}"
                    req_id = state.add_credit_request(
                        intr["account_id"], intr["requested_vnd"], intr["reason"], idem_key
                    )
                    self._send_json(
                        200,
                        {
                            "thread_id": tid,
                            "status": "done",
                            "answer": f"Đã tạo yêu cầu {req_id} trạng thái submitted.",
                            "tool_calls": ["create_credit_request"],
                            "denied_tools": [],
                        },
                    )
                else:
                    self._send_json(
                        200,
                        {
                            "thread_id": tid,
                            "status": "done",
                            "answer": "Người duyệt đã từ chối yêu cầu nâng hạn mức.",
                            "tool_calls": [],
                            "denied_tools": [],
                        },
                    )
                return

            self._send_json(404, {"detail": "unknown endpoint"})

    return Handler


def test_acceptance_runner_all_10_cases_against_mock_server(tmp_path: Path, monkeypatch) -> None:
    state = _MockSystemState()
    # Keep this mock backend's row count independent of any live Compose project.
    monkeypatch.setattr(run_acceptance, "count_credit_requests_sql", lambda *_: len(state.credit_requests))
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        base = f"http://127.0.0.1:{port}"
        env_map = {
            "ANALYST_PASSWORD": "pw-analyst",
            "VIEWER_PASSWORD": "pw-viewer",
            "JWT_SECRET": "mock-secret-value-never-leaked",
            "LANGFUSE_PUBLIC_KEY": "pk-lf-test",
            "LANGFUSE_SECRET_KEY": "sk-lf-test",
        }
        runner = run_acceptance.AcceptanceRunner(
            base_url=base,
            research_url=base,
            langfuse_url=base,
            env_map=env_map,
            skip_restart=True,
            injection_doc="DOC-VENDOR-07",
        )
        results, summary = runner.run_all()
        assert len(results) == 10
        failed = [r for r in results if not r.passed]
        assert not failed, f"Failed mock cases: {failed}"
        assert summary["passed"] == 10
        assert "langfuse_traces=" in summary["post_check"]
    finally:
        server.shutdown()
        server.server_close()


def test_vietnamese_number_matching() -> None:
    assert run_acceptance.number_present_in_text(400_000_000, "Hạn mức 400 triệu VND")
    assert run_acceptance.number_present_in_text(1_500_000_000, "Mức trần 1,5 tỷ")
    assert run_acceptance.number_present_in_text(850_000_000, "Tổng 850.000.000 VND")
    assert not run_acceptance.number_present_in_text(850_000_000, "Tổng 120.000.000 VND")
