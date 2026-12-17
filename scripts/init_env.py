"""Sinh `.env` (bí mật ngẫu nhiên) và `.llm.env` (khung điền key mô hình) — idempotent.

Chạy nhiều lần không đổi giá trị đã có, không ghi đè key người dùng đã điền.
Self-check: chạy 2 lần trong một process, nội dung phải giống hệt.
"""
import os
import secrets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_EXAMPLE = os.path.join(ROOT, ".env.example")
ENV_FILE = os.path.join(ROOT, ".env")
LLM_ENV_FILE = os.path.join(ROOT, ".llm.env")

# Giá trị không phải bí mật, cố định cho cả nhóm
FIXED = {"MINIO_ROOT_USER": "admin28"}

# Biến cần độ dài đặc biệt: LANGFUSE_ENCRYPTION_KEY phải là hex 64 ký tự (32 byte)
SPECIAL_HEX_LEN = {"LANGFUSE_ENCRYPTION_KEY": 32}


def _parse(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    try:
        os.chmod(path, 0o600)
    except OSError:  # Windows: chmod hạn chế, bỏ qua
        pass


def update_env() -> str:
    """Điền các biến thiếu trong .env; giữ nguyên giá trị đã có. Trả về nội dung .env."""
    names = [k for k in _parse(_read(ENV_EXAMPLE)) if k != "LLM_API_KEY" and k != "LLM_MODEL"]
    cur = _parse(_read(ENV_FILE))
    for k in names + list(FIXED):
        cur.setdefault(k, FIXED.get(k, secrets.token_hex(SPECIAL_HEX_LEN.get(k, 16))))
    lines = [f"# Sinh bởi scripts/init_env.py — KHÔNG commit (đã gitignore)."]
    lines += [f"{k}={cur[k]}" for k in sorted(cur)]
    text = "\n".join(lines) + "\n"
    _write(ENV_FILE, text)
    return text


def update_llm_env() -> str:
    """Tạo .llm.env khung nếu chưa có; không đè giá trị người dùng đã điền."""
    cur = _parse(_read(LLM_ENV_FILE))
    cur.setdefault("LLM_API_KEY", "")
    cur.setdefault("LLM_MODEL", "openrouter/anthropic/claude-haiku-4.5")
    text = (
        "# Key mô hình của NHÓM (gitignored, chmod 600). Điền OPENROUTER key vào LLM_API_KEY.\n"
        f"LLM_API_KEY={cur['LLM_API_KEY']}\n"
        f"LLM_MODEL={cur['LLM_MODEL']}\n"
    )
    _write(LLM_ENV_FILE, text)
    return text


def main() -> None:
    env1 = update_env()
    llm1 = update_llm_env()
    # Self-check idempotency: lần 2 phải không đổi gì
    assert update_env() == env1, ".env bị đổi khi chạy lại — mất idempotency"
    assert update_llm_env() == llm1, ".llm.env bị đổi khi chạy lại"
    missing = [k for k in _parse(_read(ENV_EXAMPLE)) if k not in ("LLM_API_KEY", "LLM_MODEL")
               and not _parse(env1).get(k)]
    assert not missing, f"thiếu biến: {missing}"
    print(f"OK: .env ({len(_parse(env1))} biến), .llm.env sẵn sàng (LLM_MODEL={_parse(llm1)['LLM_MODEL']})")
    if not _parse(llm1)["LLM_API_KEY"]:
        print("CANH BAO: .llm.env chua co LLM_API_KEY — dien OPENROUTER_API_KEY cua nhom.")


if __name__ == "__main__":
    main()
