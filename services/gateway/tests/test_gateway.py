import asyncio
import os
import secrets
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import jwt
import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "services/gateway"))
sys.path.insert(0, str(ROOT / "services/agent-api"))

from app.auth import TOOL_ROLES, is_tool_allowed, issue_token
from app.config import Settings
from gateway import data, research, server


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for name in [
        "JWT_SECRET",
        "A2A_TOKEN",
        "QDRANT_API_KEY",
        "LITELLM_KNOWLEDGE_KEY",
        "LITELLM_RESEARCH_KEY",
    ]:
        monkeypatch.setenv(name, secrets.token_hex(32))


def bearer(role):
    token = issue_token("test", role, Settings(jwt_secret=os.environ["JWT_SECRET"]))
    return {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}


def call(client, name, role="viewer", **arguments):
    response = client.post(
        "/mcp",
        headers=bearer(role),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert response.status_code == 200
    return response.json()["result"]


def test_permissions_match_backend():
    assert len(server.PERMISSIONS) == 8
    for name, roles in server.PERMISSIONS.items():
        assert roles == TOOL_ROLES[name]
    assert not is_tool_allowed("viewer", "read_erp")
    assert not is_tool_allowed("viewer", "create_credit_request")


@pytest.mark.parametrize("service", ["mcp-data", "mcp-actions", "mcp-knowledge"])
def test_verify_every_server(service):
    with TestClient(server.create_mcp(service)) as client:
        assert client.post("/mcp").status_code == 401
        claims = {"sub": "a", "role": "viewer", "exp": int(time.time()) + 90, "iss": "vin-day28"}
        for changes in [
            {"sub": ""},
            {"exp": 1},
            {"iss": "other"},
            {"role": None},
            {"exp": None},
            {"role": "unknown"},
        ]:
            token = jwt.encode({**claims, **changes}, os.environ["JWT_SECRET"], algorithm="HS256")
            response = client.post("/mcp", headers={"Authorization": "Bearer " + token})
            assert response.status_code == (403 if changes.get("role") == "unknown" else 401)
        token = jwt.encode(claims, secrets.token_hex(32), algorithm="HS256")
        assert client.post("/mcp", headers={"Authorization": "Bearer " + token}).status_code == 401


def test_rbac_denies_before_sql():
    with (
        TestClient(server.create_mcp("mcp-data")) as client,
        patch.object(data, "select", return_value=[]) as sql,
    ):
        for role, name in [("viewer", "read_erp"), ("research", "read_crm"), ("research", "read_erp")]:
            assert "403" in call(client, name, role)["content"][0]["text"]
        assert call(client, "read_crm", limit=201)["isError"]
        assert call(client, "read_erp", "admin", kind="unknown")["isError"]
        sql.assert_not_called()
        assert call(client, "read_erp", "analyst")["structuredContent"] == {"rows": []}
        assert "403" in call(client, "read_erp")["content"][0]["text"]
        sql.assert_awaited_once()


def test_credit_constraints():
    args = {"account_id": "C-1234", "requested_vnd": 123, "reason": "sample", "idempotency_key": "key12345"}
    with TestClient(server.create_mcp("mcp-actions")) as client, patch.object(data, "connect") as connect:
        assert "403" in call(client, "create_credit_request", **args)["content"][0]["text"]
        for invalid in [{"requested_vnd": n} for n in (0, -1, 5_000_000_001, True, 4.5)] + [
            {"idempotency_key": "short"},
            {"idempotency_key": "x" * 81},
            {"account_id": "../"},
            {"reason": "   "},
        ]:
            assert call(client, "create_credit_request", "analyst", **{**args, **invalid})["isError"]
        connect.assert_not_called()


def test_gold_follows_pipeline():
    with patch.object(data, "pipeline", return_value={"gold_version": 0, "account_id": "C-9"}) as api:
        assert asyncio.run(data.query_gold(account_id="C-9"))["rows"][0]["account_id"] == "C-9"
        api.assert_awaited_once_with("/facts/C-9")
        api.return_value = [{"account_id": "C-9", "gold_version": 0}]
        assert asyncio.run(data.query_gold()) == {"gold_version": 0, "rows": api.return_value}
        api.assert_awaited_with("/gold/account_facts?limit=200")
        api.return_value = [{"gold_version": 5}, {"gold_version": 4}]
        with pytest.raises(server.ToolError):
            asyncio.run(data.query_gold())
        api.return_value = [{"event": "COMPLETE"}]
        assert asyncio.run(data.get_lineage())["events"] == api.return_value


def test_region_summary_uses_stable_publication():
    manifest = {"gold_version": 0, "region_summary_version": 1}
    rows = [{"region": "HN", "confirmed_total_vnd": 123}]
    with patch.object(data, "pipeline", side_effect=[manifest, rows, manifest]) as api:
        assert asyncio.run(data.query_gold(view="region_summary")) == {"gold_version": 0, "rows": rows}
        assert [call.args[0] for call in api.await_args_list] == [
            "/publication", "/gold/region_summary", "/publication"
        ]
    with (
        patch.object(data, "pipeline", side_effect=[manifest, rows, {"gold_version": 1}]),
        pytest.raises(server.ToolError),
    ):
        asyncio.run(data.query_gold(view="region_summary"))


@pytest.mark.parametrize(
    "role,visible",
    [
        ("viewer", ["viewer"]),
        ("research", ["viewer"]),
        ("analyst", ["viewer", "analyst"]),
        ("admin", ["viewer", "analyst", "admin"]),
    ],
)
def test_filters_in_both_qdrant_queries(role, visible):
    async def post(url, headers, json):
        if "embeddings" in url:
            assert json["model"] == "embed"
            body = {"data": [{"embedding": [0.1] * 384}]}
        else:
            must = json["filter"]["must"]
            assert must[0] == {"key": "min_role", "match": {"any": visible}}
            assert must[1]["key"] == ("category" if url.endswith("/query") else "doc_id")
            body = {"result": {"points": [{"payload": {"doc_id": "DOC-TEST-01"}}]}}
        return httpx.Response(200, request=httpx.Request("POST", url), json=body)

    with (
        TestClient(server.create_mcp("mcp-knowledge")) as client,
        patch.object(httpx.AsyncClient, "post", side_effect=post),
    ):
        assert call(client, "get_document", role, doc_id="DOC-TEST-01")["structuredContent"]["doc_id"]
        assert call(client, "search_documents", role, query="policy", category="credit")["structuredContent"][
            "documents"
        ]


@pytest.mark.parametrize("fail", [False, True])
def test_a2a_jsonrpc(fail):
    rpc = {
        "id": 1,
        "jsonrpc": "2.0",
        "method": "message/send",
        "params": {
            "message": {"messageId": "1", "role": "user", "parts": [{"kind": "text", "text": "policy"}]}
        },
    }
    answer = "[DOC-FAKE-1]" if fail else "Trích dẫn [DOC-TEST-1]"
    response = httpx.Response(
        200,
        request=httpx.Request("POST", "http://test"),
        json={"choices": [{"message": {"content": answer}}]},
    )
    with (
        TestClient(research.create_agent()) as client,
        patch.object(research, "search", return_value=[{"doc_id": "DOC-TEST-1"}]),
        patch.object(httpx.AsyncClient, "post", return_value=response),
    ):
        assert client.get(research.CARD_PATH).json()["skills"][0]["id"] == "policy-research"
        assert client.post("/", json=rpc).status_code == 401
        headers = {"Authorization": "Bearer " + os.environ["A2A_TOKEN"]}
        task = client.post("/", json=rpc, headers=headers).json()["result"]
        assert task["status"]["state"] == ("failed" if fail else "completed")
        if not fail:
            assert [a["name"] for a in task["artifacts"]] == ["answer", "sources"]
            assert task["artifacts"][0]["parts"][0]["text"] == answer
