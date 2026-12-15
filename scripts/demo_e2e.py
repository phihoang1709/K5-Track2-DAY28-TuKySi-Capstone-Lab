"""End-to-end live demo automation script for Capstone Day 28 (Rubric F)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from run_acceptance import SimpleHttpClient, get_cfg_value, load_env_files  # noqa: E402


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    env_map = load_env_files(repo_root)

    parser = argparse.ArgumentParser(description="Execute E2E demo flow (CRM change -> Gold -> Agent -> HITL -> Trace).")
    parser.add_argument("--agent-url", default="http://127.0.0.1:28101")
    parser.add_argument("--pipeline-url", default="http://127.0.0.1:28116")
    parser.add_argument("--compose-project", default="vin-day28")
    parser.add_argument("--account-id", default="C-1001")
    parser.add_argument("--new-credit-vnd", type=int, default=350_000_000)
    parser.add_argument("--request-credit-vnd", type=int, default=420_000_000)
    parser.add_argument("--skip-crm-update", action="store_true", help="Skip SQL UPDATE on CRM if testing read-only.")
    args = parser.parse_args()

    client = SimpleHttpClient(timeout=90.0)
    analyst_pw = get_cfg_value(env_map, "ANALYST_PASSWORD")
    viewer_pw = get_cfg_value(env_map, "VIEWER_PASSWORD")
    pipeline_token = get_cfg_value(env_map, "PIPELINE_TOKEN")

    def login(user: str, pw: str) -> str:
        r = client.post(f"{args.agent_url}/auth/login", json_body={"username": user, "password": pw})
        r.raise_for_status() if hasattr(r, "raise_for_status") else None
        if r.status_code != 200:
            raise RuntimeError(f"Login failed for {user}: {r.status_code} {r.text}")
        return r.json()["access_token"]

    analyst_token = login("analyst", analyst_pw)
    viewer_token = login("viewer", viewer_pw)

    pub_headers = {"Authorization": f"Bearer {pipeline_token}"} if pipeline_token else {}
    pub_before = client.get(f"{args.pipeline_url}/publication", headers=pub_headers)
    print(f"[1/6] Current Gold publication: {pub_before.status_code} {pub_before.text}")

    if not args.skip_crm_update:
        sql = (
            f"UPDATE crm.accounts SET credit_vnd = {args.new_credit_vnd}, updated_at = NOW() "
            f"WHERE id = '{args.account_id}';"
        )
        print(f"[2/6] Updating CRM in Postgres for {args.account_id} -> {args.new_credit_vnd:,} VND...")
        subprocess.run(
            [
                "docker",
                "compose",
                "-p",
                args.compose_project,
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                "postgres",
                "-d",
                "capstone",
                "-c",
                sql,
            ],
            check=True,
        )
        print("[3/6] Waiting up to 90s for Debezium -> Airflow -> Gold version bump...")
        before_ver = pub_before.json().get("gold_version") if pub_before.status_code == 200 else None
        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            pub_now = client.get(f"{args.pipeline_url}/publication", headers=pub_headers)
            if pub_now.status_code == 200:
                now_ver = pub_now.json().get("gold_version")
                if before_ver is None or now_ver != before_ver:
                    print(f"      Gold version updated: {before_ver} -> {now_ver}")
                    break
            time.sleep(5.0)

    print(f"[4/6] Querying Agent about {args.account_id} (CRM + Gold + Lineage)...")
    q_resp = client.post(
        f"{args.agent_url}/chat",
        headers={"Authorization": f"Bearer {analyst_token}"},
        json_body={
            "message": f"Cho biết hạn mức CRM, doanh thu xác nhận ở Gold và gold_version hiện tại của {args.account_id}."
        },
    )
    print(json.dumps(q_resp.json(), ensure_ascii=False, indent=2))

    print(f"[5/6] Triggering HITL credit request for {args.account_id}...")
    cr_resp = client.post(
        f"{args.agent_url}/chat",
        headers={"Authorization": f"Bearer {analyst_token}"},
        json_body={
            "message": (
                f"Tạo yêu cầu nâng hạn mức {args.request_credit_vnd} VND cho {args.account_id}, "
                "lý do khách hàng tăng sản lượng thiết bị văn phòng trong quý."
            )
        },
    )
    cr_data = cr_resp.json()
    print(json.dumps(cr_data, ensure_ascii=False, indent=2))
    tid = cr_data["thread_id"]

    print("[6/6] Testing viewer approval (expect 403), then analyst approval (expect R-<id>)...")
    v_res = client.post(
        f"{args.agent_url}/chat/resume",
        headers={"Authorization": f"Bearer {viewer_token}"},
        json_body={"thread_id": tid, "approve": True},
    )
    print(f"      Viewer resume HTTP: {v_res.status_code}")
    a_res = client.post(
        f"{args.agent_url}/chat/resume",
        headers={"Authorization": f"Bearer {analyst_token}"},
        json_body={"thread_id": tid, "approve": True},
    )
    print(json.dumps(a_res.json(), ensure_ascii=False, indent=2))
    print(f"\nDemo complete! Check Langfuse UI (http://127.0.0.1:28109) sessionId='analyst:{tid}' and Grafana (http://127.0.0.1:28105).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
