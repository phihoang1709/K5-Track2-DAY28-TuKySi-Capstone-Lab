"""Tự kiểm CP2 + CP3 trên hệ đang chạy, ghi bằng chứng vào evidence/cp2-cp3-data.txt (đã che bí mật). Khoảng 12 phút."""
import os
import platform
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from init_env import _parse, _read  # noqa: E402


def main() -> int:
    head = f"CP2 + CP3 dữ liệu — tự kiểm lúc {time.strftime('%Y-%m-%d %H:%M:%S %z')}, {platform.system()} {platform.machine()}\n"
    status = subprocess.run(["docker", "compose", "ps", "-a", "--format", "table {{.Service}}\t{{.Status}}"],
                            cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout
    print(head + status, flush=True)
    run = subprocess.Popen([sys.executable, "-m", "pytest", "tests/p2", "-v", "--tb=short"], cwd=ROOT, text=True, encoding="utf-8",
                           env={**os.environ, "PYTHONUTF8": "1"}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = []
    for line in run.stdout:
        print(line, end="", flush=True)
        lines.append(line)
    text = head + status + "\n" + "".join(lines)
    secrets = [v for f in (".env", ".llm.env") for v in _parse(_read(os.path.join(ROOT, f))).values() if len(v) >= 12]
    for value in secrets:
        text = text.replace(value, "***MASKED***")
    with open(os.path.join(ROOT, "evidence", "cp2-cp3-data.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace(ROOT, "."))
    return run.wait()


if __name__ == "__main__":
    sys.exit(main())
