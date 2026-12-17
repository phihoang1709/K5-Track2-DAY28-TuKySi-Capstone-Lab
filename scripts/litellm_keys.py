"""Tao virtual key LiteLLM co ngan sach (agent 1.0 USD, research 0.5 USD, pipeline 0.1 USD) — idempotent.

Key alias da ton tai thi dung lai; key moi duoc luu vao .env (gitignored).
Rieng key `pipeline` co gia tri dinh truoc trong .env: container pipeline can no ngay luc khoi dong.
"""
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from init_env import _parse, _read  # noqa: E402

ENV_FILE = os.path.join(ROOT, ".env")
ENV = _parse(_read(ENV_FILE))
MASTER = ENV["LITELLM_MASTER_KEY"]
BASE = "http://127.0.0.1:28108"

KEYS = [
    # (alias, max_budget USD, models duoc dung)
    ("agent", 1.0, ["llm", "embed"]),
    ("research", 0.5, ["llm"]),
    ("pipeline", 0.1, ["embed"]),
]


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {MASTER}", "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main() -> None:
    cur = _parse(_read(ENV_FILE))
    _, existing = call("GET", "/key/list?return_full_object=true")     # mac dinh chi tra ma bam, khong co alias
    aliases = {k["key_alias"] for k in existing["keys"]}
    changed = False
    for alias, budget, models in KEYS:
        env_name = "PIPELINE_LITELLM_KEY" if alias == "pipeline" else f"LITELLM_{alias.upper()}_KEY"
        if alias in aliases and cur.get(env_name):
            print(f"OK: key '{alias}' da ton tai")
            continue
        body = {"key_alias": alias, "max_budget": budget, "models": models}
        if alias == "pipeline":
            body["key"] = f"sk-{cur[env_name]}"
        code, resp = call("POST", "/key/generate", body)
        assert code == 200, f"tao key {alias} that bai: {code} {resp}"
        if alias != "pipeline":
            cur[env_name] = resp["key"]
            changed = True
        print(f"OK: tao key '{alias}' (ngan sach {budget} USD, models {models})")
    if changed:
        lines = [f"{k}={cur[k]}" for k in sorted(cur)]
        with open(ENV_FILE, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Sinh boi scripts/init_env.py — KHONG commit (da gitignore).\n"
                    + "\n".join(lines) + "\n")
        print("OK: luu key vao .env")


if __name__ == "__main__":
    main()
