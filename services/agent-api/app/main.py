"""FastAPI entrypoint for agent-api (port 28101)."""

import asyncio
from contextlib import asynccontextmanager
import logging
import time
from typing import Any
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import AliasChoices, BaseModel, Field

from app.agent import AgentService
from app.auth import (
    APPROVER_ROLES,
    AuthError,
    UserClaims,
    authenticate_user,
    extract_bearer_token,
    issue_token,
    verify_token,
)
from app.config import Settings, get_settings
from app.metrics import record_chat_outcome, record_tool_denied, render_metrics
from app.tools import GatewayToolClient, ToolNotFoundError, ToolPermissionError
from app.tracing import TraceSession, create_langfuse_client, redact_env_secrets_from_text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Request / Response Schemas (matching docs/API-SPEC.md)
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=16000)
    thread_id: str | None = Field(default=None, min_length=1, max_length=128)


class ChatResumeRequest(BaseModel):
    thread_id: str = Field(min_length=1, max_length=128)
    approve: bool = Field(validation_alias=AliasChoices("approve", "approved"))


class ChatResponse(BaseModel):
    thread_id: str
    status: str
    answer: str
    tool_calls: list[str]
    denied_tools: list[str]
    interrupt: dict[str, Any] | None = None


class ToolCallRequest(BaseModel):
    tool: str = Field(min_length=1, max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Lifespan & Dependency Helpers
# ---------------------------------------------------------------------------


async def _init_postgres_checkpointer(settings: Settings) -> tuple[AsyncConnectionPool, AsyncPostgresSaver]:
    """Open Postgres connection pool and run LangGraph checkpointer setup with retries."""
    conninfo = settings.resolved_database_url()
    last_exc: Exception | None = None
    for attempt in range(1, 16):
        pool = AsyncConnectionPool(
            conninfo=conninfo,
            min_size=1,
            max_size=10,
            open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        try:
            await pool.open(wait=True)
            checkpointer = AsyncPostgresSaver(pool)
            await checkpointer.setup()
            logger.info("Postgres checkpointer initialized (attempt %d)", attempt)
            return pool, checkpointer
        except Exception as exc:
            last_exc = exc
            await pool.close()
            wait_s = min(3.0, 0.5 * attempt)
            logger.warning("Waiting for Postgres checkpointer (%d/15): %s", attempt, type(exc).__name__)
            await asyncio.sleep(wait_s)
    raise RuntimeError(f"Could not connect to Postgres checkpointer: {last_exc}")


def create_app(
    settings: Settings | None = None,
    checkpointer_override: Any | None = None,
    gateway_override: GatewayToolClient | None = None,
) -> FastAPI:
    """Create FastAPI application instance with optional dependency overrides for testing."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        pool: AsyncConnectionPool | None = None
        if checkpointer_override is not None:
            checkpointer = checkpointer_override
        else:
            pool, checkpointer = await _init_postgres_checkpointer(cfg)

        gateway = gateway_override or GatewayToolClient(cfg)
        langfuse_client = create_langfuse_client(cfg)
        agent_service = AgentService(settings=cfg, gateway=gateway, checkpointer=checkpointer)

        application.state.settings = cfg
        application.state.gateway = gateway
        application.state.langfuse = langfuse_client
        application.state.agent_service = agent_service

        try:
            yield
        finally:
            if langfuse_client is not None and hasattr(langfuse_client, "shutdown"):
                try:
                    langfuse_client.shutdown()
                except Exception:
                    pass
            if pool is not None:
                await pool.close()

    app = FastAPI(title="Capstone Day 28 Agent API", version="1.0.0", lifespan=lifespan)

    def _get_claims(authorization: str | None = Header(default=None)) -> UserClaims:
        try:
            raw = extract_bearer_token(authorization)
            return verify_token(raw, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics")
    async def metrics() -> Response:
        payload, content_type = render_metrics()
        return Response(content=payload, media_type=content_type)

    @app.post("/auth/login", response_model=LoginResponse)
    async def auth_login(body: LoginRequest) -> LoginResponse:
        try:
            role = authenticate_user(body.username, body.password, cfg)
            token = issue_token(sub=body.username.strip(), role=role, settings=cfg)
            return LoginResponse(access_token=token, token_type="bearer", role=role)
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/chat", response_model=ChatResponse)
    async def chat(
        body: ChatRequest,
        claims: UserClaims = Depends(_get_claims),
    ) -> ChatResponse:
        thread_id = (body.thread_id or str(uuid.uuid4())).strip()
        trace = TraceSession(
            client=app.state.langfuse,
            settings=cfg,
            user_sub=claims.sub,
            role=claims.role,
            thread_id=thread_id,
            action_name="agent-chat",
        )
        t0 = time.perf_counter()
        outcome_label = "error"
        try:
            res = await app.state.agent_service.run_chat(
                claims=claims,
                thread_id=thread_id,
                message=body.message,
                trace=trace,
            )
            outcome_label = res.status
            trace.finish(output_data={"status": res.status, "tool_calls": res.tool_calls}, status=res.status)
            return ChatResponse(
                thread_id=thread_id,
                status=res.status,
                answer=res.answer,
                tool_calls=res.tool_calls,
                denied_tools=res.denied_tools,
                interrupt=res.interrupt,
            )
        except Exception as exc:
            safe_err = redact_env_secrets_from_text(str(exc), cfg)
            logger.exception("Error during /chat for thread=%s: %s", thread_id, safe_err)
            trace.finish(output_data={"error": safe_err}, status="error")
            raise HTTPException(status_code=500, detail=f"Agent execution failed: {safe_err}") from exc
        finally:
            record_chat_outcome(outcome_label, time.perf_counter() - t0)

    @app.post("/chat/resume", response_model=ChatResponse)
    async def chat_resume(
        body: ChatResumeRequest,
        claims: UserClaims = Depends(_get_claims),
    ) -> ChatResponse:
        if claims.role not in APPROVER_ROLES:
            record_tool_denied("create_credit_request", claims.role)
            raise HTTPException(
                status_code=403,
                detail="Forbidden: only analyst or admin can approve credit requests",
            )

        thread_id = body.thread_id.strip()
        trace = TraceSession(
            client=app.state.langfuse,
            settings=cfg,
            user_sub=claims.sub,
            role=claims.role,
            thread_id=thread_id,
            action_name="agent-chat",
        )
        t0 = time.perf_counter()
        outcome_label = "error"
        try:
            res = await app.state.agent_service.resume_chat(
                claims=claims,
                thread_id=thread_id,
                approve=body.approve,
                trace=trace,
            )
            outcome_label = res.status
            trace.finish(output_data={"status": res.status, "tool_calls": res.tool_calls}, status=res.status)
            return ChatResponse(
                thread_id=thread_id,
                status=res.status,
                answer=res.answer,
                tool_calls=res.tool_calls,
                denied_tools=res.denied_tools,
                interrupt=res.interrupt,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            safe_err = redact_env_secrets_from_text(str(exc), cfg)
            logger.exception("Error during /chat/resume for thread=%s: %s", thread_id, safe_err)
            trace.finish(output_data={"error": safe_err}, status="error")
            raise HTTPException(status_code=500, detail=f"Resume failed: {safe_err}") from exc
        finally:
            record_chat_outcome(outcome_label, time.perf_counter() - t0)

    @app.get("/threads/{thread_id}")
    async def get_thread(
        thread_id: str,
        claims: UserClaims = Depends(_get_claims),
    ) -> dict[str, Any]:
        info = await app.state.agent_service.get_thread_info(claims=claims, thread_id=thread_id)
        if info is None:
            raise HTTPException(status_code=404, detail="Thread not found")
        return info

    @app.post("/tools/call")
    async def call_tool_direct(
        body: ToolCallRequest,
        claims: UserClaims = Depends(_get_claims),
    ) -> dict[str, Any]:
        try:
            result = await app.state.gateway.execute_direct_tool(
                tool_name=body.tool,
                args=body.args,
                claims=claims,
            )
            return {"tool": body.tool, "result": result}
        except ToolNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ToolPermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            safe_err = redact_env_secrets_from_text(str(exc), cfg)
            raise HTTPException(status_code=502, detail=f"Tool error: {safe_err}") from exc

    @app.get("/sandbox/probe")
    async def sandbox_probe(
        _: UserClaims = Depends(_get_claims),
    ) -> dict[str, Any]:
        try:
            return await app.state.gateway.probe_sandbox()
        except Exception as exc:
            safe_err = redact_env_secrets_from_text(str(exc), cfg)
            raise HTTPException(status_code=502, detail=f"Sandbox probe failed: {safe_err}") from exc

    return app


app = create_app()
