"""Collect live runtime metrics and evidence snippets for submission/REPORT.md."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from run_acceptance import SimpleHttpClient, get_cfg_value, load_env_files  # noqa: E402


def run_cmd(cmd: list[str]) -> str:
    """Run local inspection command without raising on non-zero exit."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
        return res.stdout.strip() or res.stderr.strip()
    except Exception as exc:
        return f"<error: {exc}>"


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    env_map = load_env_files(repo_root)

    parser = argparse.ArgumentParser(description="Collect docker stats, git contributions, and health snapshots.")
    parser.add_argument("--out", default=str(repo_root / "evidence" / "report-snapshot.md"))
    parser.add_argument("--prometheus-url", default="http://127.0.0.1:28106")
    parser.add_argument("--pipeline-url", default="http://127.0.0.1:28116")
    parser.add_argument("--agent-url", default="http://127.0.0.1:28101")
    args = parser.parse_args()

    client = SimpleHttpClient(timeout=10.0)
    pipeline_token = get_cfg_value(env_map, "PIPELINE_TOKEN")
    headers = {"Authorization": f"Bearer {pipeline_token}"} if pipeline_token else {}

    docker_stats = run_cmd(
        ["docker", "stats", "--no-stream", "--format", "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}"]
    )
    git_authors = run_cmd(["git", "log", "--format=%an"])
    author_counts: dict[str, int] = {}
    for line in git_authors.splitlines():
        name = line.strip()
        if name:
            author_counts[name] = author_counts.get(name, 0) + 1

    sections = [
        f"# Runtime Snapshot ({datetime.now(timezone.utc).isoformat()})",
        "## 1. Docker Stats",
        f"```\n{docker_stats}\n```",
        "## 2. Git Commits by Author",
        "\n".join(f"- {author}: {count}" for author, count in sorted(author_counts.items())),
    ]

    for label, url, hdr in (
        ("Pipeline Publication", f"{args.pipeline_url}/publication", headers),
        ("Pipeline Tables", f"{args.pipeline_url}/tables", headers),
        ("Prometheus Targets", f"{args.prometheus_url}/api/v1/targets", {}),
    ):
        try:
            resp = client.get(url, headers=hdr)
            body = json.dumps(resp.json(), ensure_ascii=False, indent=2) if resp.status_code == 200 else resp.text
            sections.append(f"## {label} (HTTP {resp.status_code})\n```json\n{body[:4000]}\n```")
        except Exception as exc:
            sections.append(f"## {label}\nUnavailable: {exc}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n\n".join(sections) + "\n", encoding="utf-8")
    print(f"Wrote runtime snapshot to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
