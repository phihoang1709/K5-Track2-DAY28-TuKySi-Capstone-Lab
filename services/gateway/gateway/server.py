"""Stateless MCP transport. Every HTTP request has its own verified identity."""

import logging
import os
from contextvars import ContextVar
from functools import wraps

import jwt
from mcp.server.fastmcp import FastMCP
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

USERS = {"viewer", "analyst", "admin"}
ALL = USERS | {"research"}
WRITERS = {"analyst", "admin"}
PERMISSIONS = {
    "describe_dataset": ALL,
    "read_crm": USERS,
    "read_erp": WRITERS,
    "query_gold": USERS,
    "get_lineage": USERS,
    "search_documents": ALL,
    "get_document": ALL,
    "create_credit_request": WRITERS,
}
role = ContextVar("role")
calls = Counter("day28_mcp_calls_total", "MCP calls", ["tool", "role", "outcome"])


class ToolError(Exception):
    """Only messages safe to return to the caller."""


def secret(name):
    value = os.environ[name]
    if not value.strip():
        raise RuntimeError(f"Missing {name}")
    return value


async def health(request):
    return JSONResponse({"status": "ok"})


async def metrics(request):
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


def verify(header):
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ValueError
    claims = jwt.decode(
        token,
        secret("JWT_SECRET"),
        algorithms=["HS256"],
        issuer="vin-day28",
        options={"require": ["sub", "role", "exp"]},
    )
    if not claims["sub"].strip() or not isinstance(claims["role"], str):
        raise ValueError
    return claims["role"]


class JWTMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in {"/health", "/metrics"}:
            return await self.app(scope, receive, send)
        try:
            identity = verify(Headers(scope=scope).get("authorization", ""))
        except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
            return await JSONResponse({"detail": "Invalid JWT"}, 401)(scope, receive, send)
        if identity not in ALL:
            return await JSONResponse({"detail": "Forbidden"}, 403)(scope, receive, send)
        marker = role.set(identity)
        try:
            await self.app(scope, receive, send)
        finally:
            role.reset(marker)


def secured(fn):
    name = fn.__name__

    @wraps(fn)
    async def call(**kwargs):
        caller = role.get()
        if caller not in PERMISSIONS[name]:
            calls.labels(name, caller, "denied").inc()
            raise ToolError("403 Forbidden")
        try:
            data = await fn(**kwargs)
        except ToolError:
            calls.labels(name, caller, "error").inc()
            raise
        except Exception as exc:  # noqa: BLE001 - never send upstream errors to the model
            calls.labels(name, caller, "error").inc()
            logging.getLogger(__name__).warning("Failed %s (%s)", name, type(exc).__name__)
            raise ToolError("Không thể đọc hoặc ghi dữ liệu nguồn.") from None
        calls.labels(name, caller, "ok").inc()
        return data

    return call


def create_mcp(service):
    from . import data, knowledge

    tools = {
        "mcp-data": [data.describe_dataset, data.read_crm, data.read_erp, data.query_gold, data.get_lineage],
        "mcp-actions": [data.create_credit_request],
        "mcp-knowledge": [knowledge.search_documents, knowledge.get_document],
    }
    secret("JWT_SECRET")
    server = FastMCP(service, host="0.0.0.0", stateless_http=True, json_response=True)
    for tool in tools[service]:
        server.add_tool(secured(tool))
    server.custom_route("/health", methods=["GET"])(health)
    server.custom_route("/metrics", methods=["GET"])(metrics)
    app = server.streamable_http_app()
    app.add_middleware(JWTMiddleware)
    return app
