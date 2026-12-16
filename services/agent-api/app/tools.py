"""Tool adapters for LiteLLM /mcp, sandbox-runner, A2A research-agent, and HITL."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass, field
import json
import logging
import time
from typing import Any
import uuid

import httpx
from langchain_core.tools import StructuredTool
from langgraph.types import interrupt
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from pydantic import BaseModel, Field

from app.auth import KNOWN_TOOLS, UserClaims, is_tool_allowed
from app.config import Settings
from app.metrics import record_tool_call, record_tool_denied
from app.security import (
    compute_idempotency_key,
    validate_credit_request_args,
    wrap_untrusted_data,
)
from app.tracing import TraceSession, redact_env_secrets_from_text

logger = logging.getLogger(__name__)

MCP_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "describe_dataset",
        "read_crm",
        "read_erp",
        "query_gold",
        "get_lineage",
        "search_documents",
        "get_document",
        "create_credit_request",
    }
)


class ToolPermissionError(Exception):
    """Raised when Layer-1 or Layer-2 RBAC denies tool execution."""


class ToolNotFoundError(Exception):
    """Raised when an unknown tool name is requested."""


@dataclass
class TurnTracker:
    """Per-request collector for short tool names, denied tools, and tracing."""

    role: str
    trace: TraceSession | None = None
    tool_calls: list[str] = field(default_factory=list)
    denied_tools: list[str] = field(default_factory=list)

    def record_allowed(self, tool_name: str) -> None:
        """Record an executed tool short name (preserving unique order)."""
        short = normalize_tool_name(tool_name)
        if short not in self.tool_calls:
            self.tool_calls.append(short)

    def record_denied(self, tool_name: str) -> None:
        """Record a denied tool short name and increment Prometheus metric."""
        short = normalize_tool_name(tool_name)
        if short not in self.denied_tools:
            self.denied_tools.append(short)
        record_tool_denied(short, self.role)


_TURN_TRACKER: ContextVar[TurnTracker | None] = ContextVar("turn_tracker", default=None)


def set_turn_tracker(tracker: TurnTracker | None) -> Any:
    """Bind TurnTracker to current async context."""
    return _TURN_TRACKER.set(tracker)


def reset_turn_tracker(token: Any) -> None:
    """Restore previous TurnTracker token."""
    _TURN_TRACKER.reset(token)


def get_turn_tracker() -> TurnTracker | None:
    """Return active TurnTracker if inside a /chat or /chat/resume turn."""
    return _TURN_TRACKER.get()


def normalize_tool_name(name: str) -> str:
    """Strip LiteLLM/MCP server prefixes to return canonical short tool name."""
    raw = str(name or "").strip()
    if raw in KNOWN_TOOLS:
        return raw
    for candidate in KNOWN_TOOLS:
        if raw.endswith(f"-{candidate}") or raw.endswith(f"__{candidate}") or raw.endswith(f"/{candidate}") or raw.endswith(f".{candidate}"):
            return candidate
    for sep in ("__", "/", "-", "."):
        if sep in raw:
            tail = raw.rsplit(sep, 1)[-1]
            if tail in KNOWN_TOOLS:
                return tail
    return raw


@dataclass
class CachedToolCatalog:
    """Role-scoped cached MCP tool names and descriptions."""

    expires_at: float
    remote_names: dict[str, str]
    descriptions: dict[str, str]


class GatewayToolClient:
    """Executes MCP tools via LiteLLM /mcp, sandbox-runner, and A2A research-agent."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._catalog_cache: dict[str, CachedToolCatalog] = {}
        self._catalog_lock = asyncio.Lock()

    def _build_mcp_headers(self, user_jwt: str, traceparent: str | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        bearer = self.settings.litellm_api_key or user_jwt
        headers["Authorization"] = f"Bearer {bearer}"
        if self.settings.litellm_api_key:
            headers["x-litellm-api-key"] = self.settings.litellm_api_key
        headers["x-user-authorization"] = f"Bearer {user_jwt}"
        for server_name in self.settings.configured_mcp_servers():
            headers[f"x-mcp-{server_name}-authorization"] = f"Bearer {user_jwt}"
        if traceparent:
            headers["traceparent"] = traceparent
        return headers

    async def get_mcp_catalog(self, claims: UserClaims, traceparent: str | None = None) -> CachedToolCatalog:
        """Fetch and cache MCP tools/list per role with configured TTL (default 5 min)."""
        now = time.monotonic()
        cached = self._catalog_cache.get(claims.role)
        if cached is not None and cached.expires_at > now:
            return cached

        async with self._catalog_lock:
            cached = self._catalog_cache.get(claims.role)
            if cached is not None and cached.expires_at > time.monotonic():
                return cached

            remote_names: dict[str, str] = {}
            descriptions: dict[str, str] = {}
            headers = self._build_mcp_headers(claims.raw_token, traceparent=traceparent)
            try:
                async with asyncio.timeout(self.settings.mcp_timeout_seconds):
                    async with streamablehttp_client(
                        url=self.settings.litellm_mcp_url,
                        headers=headers,
                    ) as (read_stream, write_stream, _):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()
                            listed = await session.list_tools()
                            for tool_info in getattr(listed, "tools", []):
                                short = normalize_tool_name(tool_info.name)
                                remote_names[short] = tool_info.name
                                if getattr(tool_info, "description", None):
                                    descriptions[short] = str(tool_info.description)
            except Exception as exc:
                logger.warning("Failed refreshing MCP tool list via %s: %s", self.settings.litellm_mcp_url, exc)
                if cached is not None:
                    return cached

            catalog = CachedToolCatalog(
                expires_at=time.monotonic() + max(10, self.settings.mcp_tools_cache_ttl_seconds),
                remote_names=remote_names,
                descriptions=descriptions,
            )
            self._catalog_cache[claims.role] = catalog
            return catalog

    @staticmethod
    def _extract_mcp_payload(result: Any) -> Any:
        """Extract structured JSON or text from an MCP CallToolResult."""
        structured = getattr(result, "structuredContent", None)
        if structured is not None:
            return structured

        contents = getattr(result, "content", None) or []
        texts: list[str] = []
        for item in contents:
            text = getattr(item, "text", None)
            if text is not None:
                texts.append(str(text))
            elif isinstance(item, dict) and "text" in item:
                texts.append(str(item["text"]))

        joined = "\n".join(texts).strip()
        is_error = bool(getattr(result, "isError", False))
        if is_error:
            lowered = joined.lower()
            if "403" in lowered or "forbidden" in lowered or "không có quyền" in lowered or "denied" in lowered:
                raise ToolPermissionError(joined or "Forbidden by MCP server")
            raise RuntimeError(joined or "MCP tool returned an error")

        if not joined:
            return {}
        try:
            return json.loads(joined)
        except json.JSONDecodeError:
            return joined

    async def call_mcp_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        claims: UserClaims,
        traceparent: str | None = None,
    ) -> Any:
        """Invoke an MCP tool through LiteLLM /mcp forwarding user JWT and traceparent."""
        catalog = await self.get_mcp_catalog(claims, traceparent=traceparent)
        remote_name = catalog.remote_names.get(tool_name, tool_name)
        headers = self._build_mcp_headers(claims.raw_token, traceparent=traceparent)
        cleaned_args = {k: v for k, v in args.items() if v is not None}

        async with asyncio.timeout(self.settings.mcp_timeout_seconds):
            async with streamablehttp_client(
                url=self.settings.litellm_mcp_url,
                headers=headers,
            ) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(remote_name, arguments=cleaned_args)
                    return self._extract_mcp_payload(result)

    async def call_sandbox_run(self, code: str, traceparent: str | None = None) -> dict[str, Any]:
        """Execute untrusted Python code inside hardened sandbox-runner."""
        if not code or not (1 <= len(code) <= 8000):
            raise ValueError("code length must be between 1 and 8000 characters")
        headers = {
            "Authorization": f"Bearer {self.settings.sandbox_token}",
        }
        if traceparent:
            headers["traceparent"] = traceparent
        url = f"{self.settings.sandbox_runner_url.rstrip('/')}/run"
        async with httpx.AsyncClient(timeout=self.settings.sandbox_timeout_seconds) as client:
            resp = await client.post(url, json={"code": code}, headers=headers)
            if resp.status_code == 403:
                raise ToolPermissionError("Sandbox rejected token")
            resp.raise_for_status()
            return resp.json()

    async def probe_sandbox(self) -> dict[str, Any]:
        """Query sandbox-runner /probe for kernel and runtime."""
        headers = {"Authorization": f"Bearer {self.settings.sandbox_token}"}
        url = f"{self.settings.sandbox_runner_url.rstrip('/')}/probe"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            return resp.json()

    async def call_research_agent(self, question: str, traceparent: str | None = None) -> dict[str, Any]:
        """Call A2A research-agent over JSON-RPC with bearer A2A_TOKEN."""
        if not question or not question.strip():
            raise ValueError("question must not be empty")
        headers = {
            "Authorization": f"Bearer {self.settings.a2a_token}",
            "Content-Type": "application/json",
        }
        if traceparent:
            headers["traceparent"] = traceparent

        req_id = str(uuid.uuid4())
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "message/send",
            "params": {
                "message": {
                    "role": "user",
                    "messageId": str(uuid.uuid4()),
                    "parts": [{"kind": "text", "text": question.strip()}],
                }
            },
        }
        url = f"{self.settings.research_agent_url.rstrip('/')}/"
        async with httpx.AsyncClient(timeout=self.settings.a2a_timeout_seconds) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code in (401, 403):
                raise ToolPermissionError("A2A authentication failed")
            resp.raise_for_status()
            body = resp.json()

        return parse_a2a_response(body)

    async def execute_direct_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        claims: UserClaims,
        traceparent: str | None = None,
    ) -> Any:
        """Execute any known tool for /tools/call with Layer-1 RBAC enforcement."""
        short = normalize_tool_name(tool_name)
        if short not in KNOWN_TOOLS:
            raise ToolNotFoundError(f"Unknown tool: {tool_name}")

        if not is_tool_allowed(claims.role, short):
            record_tool_denied(short, claims.role)
            raise ToolPermissionError(f"Role '{claims.role}' cannot invoke '{short}'")
        if short == "create_credit_request":
            record_tool_denied(short, claims.role)
            raise ToolPermissionError("Credit requests require approval through /chat/resume")

        try:
            if short in MCP_TOOL_NAMES:
                result = await self.call_mcp_tool(short, args, claims, traceparent=traceparent)
            elif short == "run_python":
                result = await self.call_sandbox_run(str(args.get("code", "")), traceparent=traceparent)
            elif short == "ask_research_agent":
                result = await self.call_research_agent(str(args.get("question", "")), traceparent=traceparent)
            else:
                raise ToolNotFoundError(f"Unknown tool: {tool_name}")
            record_tool_call(short, "ok")
            return result
        except ToolPermissionError:
            record_tool_denied(short, claims.role)
            raise
        except Exception:
            record_tool_call(short, "error")
            raise


def parse_a2a_response(body: dict[str, Any]) -> dict[str, Any]:
    """Normalize A2A JSON-RPC result (Task with artifacts or direct Message)."""
    if "error" in body and body["error"]:
        err = body["error"]
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise RuntimeError(f"A2A error: {msg}")

    result = body.get("result") or body
    status_obj = result.get("status") if isinstance(result, dict) else None
    state = status_obj.get("state") if isinstance(status_obj, dict) else None
    if state == "failed":
        status_msg = status_obj.get("message") or {}
        parts = status_msg.get("parts") if isinstance(status_msg, dict) else []
        err_text = " ".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        raise RuntimeError(err_text or "Research agent task failed")

    answer_parts: list[str] = []
    sources: list[Any] = []
    artifacts = result.get("artifacts") if isinstance(result, dict) else None
    if isinstance(artifacts, list):
        for art in artifacts:
            if not isinstance(art, dict):
                continue
            art_name = str(art.get("name", "")).lower()
            parts = art.get("parts") or []
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if "text" in part and part["text"]:
                    if art_name == "sources":
                        try:
                            parsed = json.loads(part["text"])
                            sources.extend(parsed if isinstance(parsed, list) else [parsed])
                        except json.JSONDecodeError:
                            sources.append(part["text"])
                    else:
                        answer_parts.append(str(part["text"]))
                elif "data" in part and part["data"] is not None:
                    data = part["data"]
                    if art_name == "sources":
                        sources.extend(data if isinstance(data, list) else [data])
                    else:
                        answer_parts.append(json.dumps(data, ensure_ascii=False))

    if not answer_parts and isinstance(result, dict) and isinstance(result.get("parts"), list):
        for part in result["parts"]:
            if isinstance(part, dict) and part.get("text"):
                answer_parts.append(str(part["text"]))

    return {
        "status": state or "completed",
        "answer": "\n".join(answer_parts).strip(),
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# Tool input schemas (explicit Pydantic contracts for reliable tool calling)
# ---------------------------------------------------------------------------


class DescribeDatasetInput(BaseModel):
    name: str | None = Field(default=None, description="Tên bảng/dataset cần mô tả, bỏ trống để liệt kê tất cả.")


class ReadCrmInput(BaseModel):
    account_id: str | None = Field(default=None, description="Mã khách hàng dạng C-xxxx.")
    region: str | None = Field(default=None, description="Lọc theo vùng.")
    segment: str | None = Field(default=None, description="Phân khúc: sme, mid, enterprise.")
    limit: int = Field(default=20, ge=1, le=200, description="Số dòng tối đa.")


class ReadErpInput(BaseModel):
    account_id: str | None = Field(default=None, description="Mã khách hàng dạng C-xxxx.")
    kind: str = Field(default="orders", description="Loại dữ liệu ERP: 'orders' hoặc 'credit_requests'.")
    status: str | None = Field(default=None, description="Lọc theo trạng thái đơn/yêu cầu.")
    limit: int = Field(default=20, ge=1, le=200, description="Số dòng tối đa.")


class QueryGoldInput(BaseModel):
    view: str = Field(default="account_facts", description="Bảng Gold: 'account_facts' hoặc 'region_summary'.")
    account_id: str | None = Field(default=None, description="Mã khách hàng dạng C-xxxx (nếu xem account_facts).")


class GetLineageInput(BaseModel):
    limit: int = Field(default=10, ge=1, le=100, description="Số sự kiện lineage mới nhất.")


class SearchDocumentsInput(BaseModel):
    query: str = Field(description="Câu hỏi hoặc từ khóa tìm kiếm chính sách nội bộ.")
    top_k: int = Field(default=5, ge=1, le=20, description="Số tài liệu trả về.")
    category: str | None = Field(default=None, description="Danh mục: credit|order|data|ops|privacy|agent|vendor.")


class GetDocumentInput(BaseModel):
    doc_id: str = Field(description="Mã tài liệu dạng DOC-XXX-NN.")


class CreateCreditRequestInput(BaseModel):
    account_id: str = Field(description="Mã khách hàng chính xác dạng C-xxxx do người dùng cung cấp.")
    requested_vnd: int = Field(description="Hạn mức đề xuất (số nguyên VND, 0 < requested_vnd <= 5_000_000_000).")
    reason: str = Field(description="Lý do nâng hạn mức do người dùng nêu rõ.")


class RunPythonInput(BaseModel):
    code: str = Field(description="Mã Python ngắn gọn cần chạy trong sandbox cô lập (1..8000 ký tự).")


class AskResearchAgentInput(BaseModel):
    question: str = Field(description="Câu hỏi nghiên cứu chính sách nội bộ gửi cho A2A research-agent.")


def _format_tool_output(tool_name: str, result: Any, settings: Settings) -> str:
    """Redact secrets and frame untrusted document/agent content safely."""
    if tool_name in {"search_documents", "get_document", "ask_research_agent"}:
        rendered = wrap_untrusted_data(tool_name, result)
    elif isinstance(result, str):
        rendered = result
    else:
        rendered = json.dumps(result, ensure_ascii=False)
    return redact_env_secrets_from_text(rendered, settings)


def build_agent_tools(
    gateway: GatewayToolClient,
    claims: UserClaims,
    thread_key: str,
    settings: Settings,
    catalog_descriptions: dict[str, str] | None = None,
) -> list[StructuredTool]:
    """Build LangChain StructuredTools for the user's role (allowed or denied-stub + HITL)."""
    descriptions = catalog_descriptions or {}

    async def _invoke_with_tracking(tool_name: str, args: dict[str, Any]) -> str:
        tracker = get_turn_tracker()
        if not is_tool_allowed(claims.role, tool_name):
            if tracker is not None:
                tracker.record_denied(tool_name)
            else:
                record_tool_denied(tool_name, claims.role)
            return f"TỪ CHỐI: Vai trò '{claims.role}' không có quyền gọi công cụ '{tool_name}'."

        trace = tracker.trace if tracker else None
        traceparent = trace.traceparent if trace else None

        async def _run_call() -> Any:
            if tool_name in MCP_TOOL_NAMES:
                return await gateway.call_mcp_tool(tool_name, args, claims, traceparent=traceparent)
            if tool_name == "run_python":
                return await gateway.call_sandbox_run(str(args.get("code", "")), traceparent=traceparent)
            if tool_name == "ask_research_agent":
                return await gateway.call_research_agent(str(args.get("question", "")), traceparent=traceparent)
            raise ToolNotFoundError(tool_name)

        try:
            if trace is not None:
                with trace.span(f"TOOL:{tool_name}", input_data=args) as span_state:
                    raw = await _run_call()
                    span_state["output"] = raw
            else:
                raw = await _run_call()
            if tracker is not None:
                tracker.record_allowed(tool_name)
            record_tool_call(tool_name, "ok")
            return _format_tool_output(tool_name, raw, settings)
        except ToolPermissionError as exc:
            if tracker is not None:
                tracker.record_denied(tool_name)
            else:
                record_tool_denied(tool_name, claims.role)
            return f"TỪ CHỐI: {exc}"
        except Exception as exc:
            record_tool_call(tool_name, "error")
            safe_err = redact_env_secrets_from_text(str(exc), settings)
            return f"LỖI CÔNG CỤ ({tool_name}): {safe_err}"

    def _make_standard_tool(
        name: str,
        default_desc: str,
        schema: type[BaseModel],
    ) -> StructuredTool:
        desc = descriptions.get(name) or default_desc
        if not is_tool_allowed(claims.role, name):
            desc = f"{desc} (Lưu ý: công cụ kiểm tra quyền theo JWT khi thực thi.)"

        async def _fn(**kwargs: Any) -> str:
            return await _invoke_with_tracking(name, kwargs)

        return StructuredTool.from_function(
            coroutine=_fn,
            name=name,
            description=desc,
            args_schema=schema,
        )

    async def _hitl_create_credit_request(account_id: str, requested_vnd: int, reason: str) -> str:
        tracker = get_turn_tracker()
        if not is_tool_allowed(claims.role, "create_credit_request"):
            if tracker is not None:
                tracker.record_denied("create_credit_request")
            else:
                record_tool_denied("create_credit_request", claims.role)
            return (
                f"TỪ CHỐI: Vai trò '{claims.role}' không có quyền gọi công cụ 'create_credit_request'."
            )

        valid, err_msg, cleaned = validate_credit_request_args(
            account_id=account_id,
            requested_vnd=requested_vnd,
            reason=reason,
            max_vnd=settings.max_credit_request_vnd,
        )
        if not valid or cleaned is None:
            return err_msg

        clean_account, clean_vnd, clean_reason = cleaned
        payload = {
            "action": "create_credit_request",
            "account_id": clean_account,
            "requested_vnd": clean_vnd,
            "reason": clean_reason,
            "message": (
                f"Cần phê duyệt tạo yêu cầu nâng hạn mức cho {clean_account} "
                f"số tiền {clean_vnd:,} VND. Lý do: {clean_reason}"
            ),
        }
        decision = interrupt(payload)
        approved = bool(isinstance(decision, dict) and decision.get("approved"))
        if not approved:
            return "Người duyệt đã từ chối yêu cầu nâng hạn mức. Không có dữ liệu nào được ghi vào ERP."

        idem_key = compute_idempotency_key(
            thread_key=thread_key,
            account_id=clean_account,
            requested_vnd=clean_vnd,
            reason=clean_reason,
        )
        return await _invoke_with_tracking(
            "create_credit_request",
            {
                "account_id": clean_account,
                "requested_vnd": clean_vnd,
                "reason": clean_reason,
                "idempotency_key": idem_key,
            },
        )

    hitl_desc = descriptions.get("create_credit_request") or (
        "Tạo yêu cầu nâng hạn mức tín dụng vào ERP (idempotent, bắt buộc có người duyệt). "
        "Chỉ gọi khi người dùng nêu rõ mã khách C-xxxx, số tiền VND > 0 và lý do cụ thể. "
        "Nếu người dùng gửi lại cùng yêu cầu, PHẢI gọi lại công cụ này."
    )

    return [
        _make_standard_tool(
            "describe_dataset",
            "Mô tả schema các bảng CRM, ERP, Gold và tài liệu hiện có.",
            DescribeDatasetInput,
        ),
        _make_standard_tool(
            "read_crm",
            "Đọc thông tin khách hàng CRM (tên, vùng, phân khúc, hạn mức hiện tại, trạng thái).",
            ReadCrmInput,
        ),
        _make_standard_tool(
            "read_erp",
            "Đọc đơn hàng ('orders') hoặc yêu cầu hạn mức ('credit_requests') từ ERP.",
            ReadErpInput,
        ),
        _make_standard_tool(
            "query_gold",
            "Truy vấn bảng Gold ('account_facts' hoặc 'region_summary') kèm gold_version đã công bố.",
            QueryGoldInput,
        ),
        _make_standard_tool(
            "get_lineage",
            "Xem lịch sử OpenLineage và phiên bản dữ liệu của pipeline lakehouse.",
            GetLineageInput,
        ),
        _make_standard_tool(
            "search_documents",
            "Tìm kiếm ngữ nghĩa trong tài liệu chính sách nội bộ trên Qdrant (đã lọc theo vai trò).",
            SearchDocumentsInput,
        ),
        _make_standard_tool(
            "get_document",
            "Đọc toàn văn một tài liệu chính sách theo mã DOC-... (đã lọc theo vai trò).",
            GetDocumentInput,
        ),
        StructuredTool.from_function(
            coroutine=_hitl_create_credit_request,
            name="create_credit_request",
            description=hitl_desc,
            args_schema=CreateCreditRequestInput,
        ),
        _make_standard_tool(
            "run_python",
            "Chạy mã Python trong sandbox cô lập không mạng để tính toán hoặc kiểm chứng kỹ thuật.",
            RunPythonInput,
        ),
        _make_standard_tool(
            "ask_research_agent",
            "Ủy quyền câu hỏi nghiên cứu chính sách nội bộ cho A2A research-agent (chỉ đọc và trích dẫn tài liệu).",
            AskResearchAgentInput,
        ),
    ]
