"""Live CP4 checks. --fixtures uses a temporary CRM account and removes only its own rows."""

import argparse
import asyncio
import json
import secrets
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
from init_env import ROOT, _parse, _read
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

sys.path.insert(0, str(Path(ROOT) / "services/agent-api"))
from app.auth import is_tool_allowed, issue_token
from app.config import Settings

env = _parse(_read(str(Path(ROOT) / ".env")))
settings = Settings(jwt_secret=env["JWT_SECRET"])
HOST = "http://127.0.0.1:"
TOOLS = {
    "read_erp",
    "read_crm",
    "query_gold",
    "describe_dataset",
    "get_lineage",
    "create_credit_request",
    "search_documents",
    "get_document",
}


def headers(role, gateway):
    bearer = "Bearer " + issue_token("cp4", role, settings)
    if not gateway:
        return {"Authorization": bearer}
    key = env["LITELLM_AGENT_KEY"]
    return {
        "Authorization": "Bearer " + key,
        "x-litellm-api-key": key,
        **{f"x-mcp-{name}-authorization": bearer for name in settings.configured_mcp_servers()},
    }


async def mcp(port, role, tool=None, args=None):
    async with (
        streamablehttp_client(
            HOST + str(port) + "/mcp",
            headers=headers(role, port == 28108),
        ) as (read, write, _),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        if tool is None:
            return [t.name for t in (await client.list_tools()).tools]
        return await client.call_tool(tool, args or {})


def payload(result):
    assert not result.isError, result.content[0].text[:100]
    return result.structuredContent or json.loads(result.content[0].text)


def sql(statement):
    return subprocess.check_output(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "postgres",
            "psql",
            "-XAtq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            "capstone",
            "-c",
            statement,
        ],
        text=True,
        cwd=ROOT,
    ).strip()


async def fixture_checks(names):
    # All interpolated values are locally generated hexadecimal or decimal digits.
    account = f"C-{secrets.randbits(60)}"
    key = secrets.token_hex(16)
    sql(f"""INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd)
            VALUES ('{account}', 'CP4 fixture', 'test', 'sme', 'active', 1000000)""")
    try:
        crm = await mcp(28108, "viewer", names["read_crm"], {"account_id": account})
        assert payload(crm)["rows"][0]["id"] == account
        print("PASS viewer read_crm via gateway")
        args = {
            "account_id": account,
            "requested_vnd": 2000000,
            "reason": "CP4 fixture",
            "idempotency_key": key,
        }
        denied = await mcp(28114, "viewer", "create_credit_request", args)
        assert denied.isError and "403" in denied.content[0].text
        assert sql(f"SELECT count(*) FROM erp.credit_requests WHERE account_id='{account}'") == "0"
        print("PASS viewer create_credit_request denied, 0 rows")
        results = await asyncio.gather(
            *[mcp(28108, "analyst", names["create_credit_request"], args) for _ in range(2)]
        )
        rows = [payload(r) for r in results]
        assert len({r["request_id"] for r in rows}) == 1
        assert sorted(r["created"] for r in rows) == [False, True]
        assert all(r["idempotent_replay"] != r["created"] and r["status"] == "submitted" for r in rows)
        assert sql(f"SELECT count(*) FROM erp.credit_requests WHERE account_id='{account}'") == "1"
        print("PASS concurrent identical calls, 1 SQL row", rows[0]["request_id"])
        conflict = await mcp(28114, "analyst", "create_credit_request", {**args, "requested_vnd": 3000000})
        assert conflict.isError
        print("PASS same key with changed amount rejected")
        missing = await mcp(
            28114,
            "analyst",
            "create_credit_request",
            {**args, "account_id": account + "0", "idempotency_key": secrets.token_hex(16)},
        )
        assert missing.isError and "không tồn tại" in missing.content[0].text
        print("PASS unknown account rejected")
    finally:
        sql(f"""BEGIN; DELETE FROM erp.credit_requests WHERE account_id='{account}' AND idempotency_key='{key}';
                DELETE FROM crm.accounts WHERE id='{account}'; COMMIT;""")
        print("Removed CP4 fixture")


async def check_knowledge(names):
    # Two temporary points with the same vector isolate the effect of min_role.
    question = "Ai được phê duyệt hạn mức tín dụng?"
    async with httpx.AsyncClient(timeout=30) as client:
        result = await client.post(
            HOST + "28108/v1/embeddings",
            headers={"Authorization": "Bearer " + env["LITELLM_KNOWLEDGE_KEY"]},
            json={"model": "embed", "input": ["query: " + question]},
        )
        vector = result.raise_for_status().json()["data"][0]["embedding"]
        assert len(vector) == 384
        print("PASS LiteLLM embed, 384 dimensions")
        url = HOST + "28107/collections/docs"
        auth = {"api-key": env["QDRANT_API_KEY"]}
        if (await client.get(url, headers=auth)).status_code == 404:
            (
                await client.put(url, headers=auth, json={"vectors": {"size": 384, "distance": "Cosine"}})
            ).raise_for_status()
        points = []
        for level in ["viewer", "analyst"]:
            points.append(
                {
                    "id": str(uuid.uuid4()),
                    "vector": vector,
                    "payload": {
                        "doc_id": "DOC-CP4-" + secrets.token_hex(6),
                        "title": "CP4",
                        "content": question,
                        "min_role": level,
                        "category": "credit",
                    },
                }
            )
        ids = [p["payload"]["doc_id"] for p in points]
        try:
            (
                await client.put(url + "/points?wait=true", headers=auth, json={"points": points})
            ).raise_for_status()
            for role in ["viewer", "research", "analyst", "admin"]:
                docs = payload(
                    await mcp(
                        28108,
                        role,
                        names["search_documents"],
                        {"query": question, "category": "credit", "top_k": 20},
                    )
                )
                hits = {doc["doc_id"] for doc in docs["documents"]}
                assert ids[0] in hits and ((ids[1] in hits) == (role in {"analyst", "admin"}))
                doc = await mcp(28113, role, "get_document", {"doc_id": ids[1]})
                assert doc.isError == (role in {"viewer", "research"})
                print("PASS Qdrant search/get role", role)
            # Exercise the exact short-lived token and MCP client used by A2A, without a paid chat.
            await asyncio.to_thread(
                subprocess.run,
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    "research-agent",
                    "python",
                    "-c",
                    (
                        "import asyncio,sys; from gateway.research import search; "
                        "hits=asyncio.run(search(sys.argv[1])); "
                        "assert sys.argv[2] in {d['doc_id'] for d in hits} and all(d['min_role']=='viewer' for d in hits)"
                    ),
                    question,
                    ids[0],
                ],
                cwd=ROOT,
                check=True,
                timeout=35,
            )
            print("PASS research-agent -> mcp-knowledge with short-lived research JWT")
        finally:
            (
                await client.post(
                    url + "/points/delete?wait=true", headers=auth, json={"points": [p["id"] for p in points]}
                )
            ).raise_for_status()
            print("Removed CP4 points")


async def verify(fixtures):
    print(datetime.now(UTC).isoformat())
    async with httpx.AsyncClient() as client:
        for port in [28112, 28113, 28114]:
            assert (await client.post(HOST + str(port) + "/mcp")).status_code == 401
    print("PASS 3 MCP endpoints reject missing JWT")
    assert not is_tool_allowed("viewer", "read_erp")
    denied = await mcp(28112, "viewer", "read_erp")
    assert denied.isError and "403" in denied.content[0].text
    print("PASS P4 permission function and direct MCP deny viewer read_erp")
    catalog = await mcp(28108, "analyst")
    print("LiteLLM tools/list", sorted(catalog))
    names = {
        name: remote
        for name in TOOLS
        for remote in catalog
        if remote == name or remote.endswith(("-" + name, "__" + name))
    }
    assert names.keys() == TOOLS
    allowed = await mcp(28108, "analyst", names["read_erp"])
    assert "rows" in payload(allowed)
    denied = await mcp(28108, "viewer", names["read_erp"])
    assert denied.isError and "403" in denied.content[0].text
    print("PASS LiteLLM forwards JWT, analyst allowed and viewer denied")
    if fixtures:
        await fixture_checks(names)
        await check_knowledge(names)
    async with httpx.AsyncClient(base_url=HOST + "28111") as client:
        card = (await client.get("/.well-known/agent-card.json")).raise_for_status().json()
        assert card["skills"][0]["id"] == "policy-research"
        assert (await client.post("/", json={})).status_code == 401
        print("PASS A2A public agent card and unauthorized POST rejected")
        rpc = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "message/send",
            "params": {
                "message": {
                    "messageId": str(uuid.uuid4()),
                    "role": "user",
                    "parts": [{"kind": "text", "text": " "}],
                }
            },
        }
        response = await client.post("/", json=rpc, headers={"Authorization": "Bearer " + env["A2A_TOKEN"]})
        assert response.raise_for_status().json()["result"]["status"]["state"] == "failed"
        print("PASS authenticated A2A message/send, blank question ends in failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", action="store_true")
    asyncio.run(verify(parser.parse_args().fixtures))
