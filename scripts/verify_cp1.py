"""Tu kiem CP1 (guides/PHASES.md) — ghi bang chung vao evidence/cp1-core.txt (mask bi mat).

1. pg_isready; \\dx co `vector`; publication day28_publication
2. Qdrant tu choi khi thieu api-key (401)
3. LiteLLM /health/liveliness OK; key sai -> 401
4. Mot lenh chat qua alias llm tra loi duoc (can key that; chua co key -> SKIP)
5. POST /v1/embeddings model embed -> 384 chieu, spend duoc ghi
6. /metrics/ (co dau / cuoi) co chuoi litellm_*
7. MinIO co 3 bucket lake/artifacts/langfuse
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from init_env import _parse, _read  # noqa: E402

ENV = _parse(_read(os.path.join(ROOT, ".env")))
LLM_ENV = _parse(_read(os.path.join(ROOT, ".llm.env")))
MASTER = ENV["LITELLM_MASTER_KEY"]
AGENT_KEY = ENV.get("LITELLM_AGENT_KEY", "")
QDRANT_KEY = ENV.get("QDRANT_API_KEY", "")
LITELLM = "http://127.0.0.1:28108"
QDRANT = "http://127.0.0.1:28107"

# moi dong: (ten kiem, PASS/FAIL/SKIP, chi tiet)
RESULTS: list[tuple[str, str, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, "PASS" if ok else "FAIL", detail))


def req(url: str, headers: dict | None = None, body: dict | None = None) -> tuple[int, str]:
    all_headers = dict(headers or {})
    if body:
        all_headers.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(
        url, data=json.dumps(body).encode() if body else None,
        headers=all_headers, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def run_retry(cmd: list[str], tries: int = 3, delay: int = 3) -> str:
    """Chay lenh docker, thu lai khi host dang cao RAM (WinError 1455 / loi transient)."""
    for i in range(tries):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, timeout=120)
            if out.returncode == 0:
                return out.stdout
        except OSError:
            pass
        time.sleep(delay)
    return ""


def check_postgres() -> None:
    # 1 lan exec duy nhat, 4 cau SQL — giam rui ro spawn loi khi host cao RAM
    out = run_retry([
        "docker", "compose", "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "capstone",
        "-tA",
        "-c", "SELECT 'accepting connections'",
        "-c", "SELECT extname FROM pg_extension WHERE extname='vector'",
        "-c", "SELECT pubname FROM pg_publication",
        "-c", "SELECT count(*) FROM pg_roles WHERE rolcanlogin AND rolname <> 'postgres'",
    ])
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    if len(lines) < 4:
        record("Postgres (1 lan psql)", False, f"chi doc duoc {len(lines)}/4 dong: {lines}")
        return
    record("pg_isready", lines[0] == "accepting connections", lines[0])
    record("pgvector (\\dx co vector)", lines[1] == "vector", "extension: " + lines[1])
    record("publication day28_publication", lines[2] == "day28_publication", lines[2])
    record("7 role toi thieu quyen", lines[3] == "7", f"{lines[3]}/7 role login")


def check_qdrant() -> None:
    code, _ = req(QDRANT + "/collections")
    record("Qdrant tu choi khi thieu api-key (401)", code == 401, f"HTTP {code}")
    code, body = req(QDRANT + "/collections", headers={"api-key": QDRANT_KEY})
    record("Qdrant chap nhan api-key dung", code == 200, f"HTTP {code}")


def check_minio() -> None:
    out = run_retry(
        ["docker", "compose", "run", "--rm", "--entrypoint", "/bin/sh", "minio-init", "-c",
         "mc alias set local http://minio:9000 $MINIO_ROOT_USER $MINIO_ROOT_PASSWORD >/dev/null && mc ls local/"])
    have = [b for b in ("lake", "artifacts", "langfuse") if b in out]
    record("MinIO 3 bucket lake/artifacts/langfuse", len(have) == 3, "co: " + ", ".join(have))


def check_litellm() -> None:
    code, _ = req(LITELLM + "/health/liveliness")
    record("LiteLLM /health/liveliness", code == 200, f"HTTP {code}")
    code, _ = req(LITELLM + "/chat/completions",
                  headers={"Authorization": "Bearer key-sai-000000000000"},
                  body={"model": "llm", "messages": [{"role": "user", "content": "hi"}]})
    record("LiteLLM key sai -> 401", code == 401, f"HTTP {code}")


def check_chat() -> None:
    if not LLM_ENV.get("LLM_API_KEY"):
        record("Chat qua alias llm", False, "SKIP: .llm.env chua co LLM_API_KEY (nhom tu dien)")
        RESULTS[-1] = ("Chat qua alias llm", "SKIP", ".llm.env chua co key — chay lai khi da dien")
        return
    code, body = req(LITELLM + "/chat/completions",
                     headers={"Authorization": f"Bearer {AGENT_KEY}"},
                     body={"model": "llm", "max_tokens": 200,
                           "messages": [{"role": "user", "content": "Tra loi mot cau: ban la ai?"}]})
    content = ""
    try:
        content = json.loads(body)["choices"][0]["message"]["content"] or ""
    except Exception:
        pass
    record("Chat qua alias llm", code == 200 and len(content.strip()) > 0,
           f"HTTP {code}, do dai cau tra loi {len(content.strip())}")


def check_embeddings() -> None:
    code, body = req(LITELLM + "/v1/embeddings",
                     headers={"Authorization": f"Bearer {AGENT_KEY}"},
                     body={"model": "embed", "input": "han muc tin dung"})
    dims = 0
    try:
        dims = len(json.loads(body)["data"][0]["embedding"])
    except Exception:
        pass
    record("Embeddings alias embed -> 384 chieu", code == 200 and dims == 384,
           f"HTTP {code}, {dims} chieu")


def check_spend() -> None:
    # spend ghi theo lo ~1 phut (TROUBLESHOOTING.md) — doi roi doc key info tung key
    for _ in range(12):
        try:
            _, body = req(LITELLM + "/key/list", headers={"Authorization": f"Bearer {MASTER}"})
            hashes = json.loads(body)["keys"]
            for h in hashes:
                code, info_raw = req(LITELLM + f"/key/info?key={h}",
                                     headers={"Authorization": f"Bearer {MASTER}"})
                info = json.loads(info_raw).get("info", {})
                if info.get("key_alias") == "agent" and "spend" in info and info["spend"] is not None \
                        and float(info["spend"]) > 0:
                    record("Virtual key agent co spend duoc ghi", True,
                           f"spend={info['spend']} USD (chat > 0, embed = 0 nhu cau hinh)")
                    return
        except Exception:
            pass
        time.sleep(10)
    record("Virtual key agent co spend duoc ghi", False, "khong doc duoc spend sau 2 phut")


def check_metrics() -> None:
    code, body = req(LITELLM + "/metrics/", headers={"Authorization": f"Bearer {MASTER}"})
    record("/metrics/ co litellm_*", code == 200 and "litellm_" in body, f"HTTP {code}")


def scrub(text: str) -> str:
    for val in list(ENV.values()) + list(LLM_ENV.values()):
        if val and len(val) >= 12:
            text = text.replace(val, "***MASKED***")
    return text


def main() -> int:
    check_postgres()
    check_qdrant()
    check_minio()
    check_litellm()
    check_chat()
    check_embeddings()
    check_spend()
    check_metrics()

    lines = [f"CP1 core — tu kiem luc {time.strftime('%Y-%m-%d %H:%M:%S')}", "=" * 60]
    fails = skips = 0
    for name, status, detail in RESULTS:
        lines.append(f"[{status}] {name}" + (f" — {detail}" if detail else ""))
        fails += status == "FAIL"
        skips += status == "SKIP"
    lines.append("=" * 60)
    lines.append(f"Tong: {len(RESULTS)} kiem, {len(RESULTS)-fails-skips} PASS, {fails} FAIL, {skips} SKIP")
    text = scrub("\n".join(lines) + "\n")
    os.makedirs(os.path.join(ROOT, "evidence"), exist_ok=True)
    with open(os.path.join(ROOT, "evidence", "cp1-core.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(text)
    # SKIP khong coi la FAIL (chua co key mo hinh la viec cua nhom), nhung ghi ro
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
