"""Tao virtual key LiteLLM co ngan sach (agent 1.0 USD, research 0.5 USD, knowledge va pipeline moi key 0.1 USD).

Key alias da ton tai thi dung lai; key moi duoc luu vao .env (gitignored).
Rieng key `pipeline` co gia tri dinh truoc trong .env: container pipeline can no ngay luc khoi dong.
"""
import hashlib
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
    ("knowledge", 0.1, ["embed"]),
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
    changed = False
    for alias, budget, models in KEYS:
        env_name = "PIPELINE_LITELLM_KEY" if alias == "pipeline" else f"LITELLM_{alias.upper()}_KEY"
        key = f"sk-{cur[env_name]}" if alias == "pipeline" else cur.get(env_name)
        if key:
            digest = hashlib.sha256(key.encode()).hexdigest()
            status, result = call("GET", f"/key/info?key={digest}")
            info = result.get("info") or {}
            if status == 200 and info.get("key_alias") == alias:
                if info.get("max_budget") != budget or set(info.get("models", [])) != set(models):
                    raise RuntimeError(f"Sai ngan sach hoac model cho key {alias}")
                print(f"OK: key '{alias}' da ton tai")
                continue
        body = {"key_alias": alias, "max_budget": budget, "models": models}
        if alias == "pipeline":
            body["key"] = key
        code, resp = call("POST", "/key/generate", body)
        if code != 200:
            raise RuntimeError(f"tao key {alias} that bai: HTTP {code}")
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
