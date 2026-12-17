"""Live CP6 checks: Prometheus 10/10 up, SLO rules, Grafana >= 12 panels, Langfuse health.

Chạy khi hệ đã `make up`. In từng dòng PASS/FAIL, thoát mã khác 0 nếu có FAIL.
Lưu bằng chứng: `make verify-obs > evidence/cp6-observability.txt` (tự thêm trong Makefile
khi có --evidence? — giữ đơn giản: tự redirect như các bộ verify khác).
"""
import json
import sys
import urllib.request

from init_env import ROOT, _parse, _read

ENV = _parse(_read(f"{ROOT}/.env"))
PROM = "http://127.0.0.1:28106"
GRAFANA = "http://127.0.0.1:28105"
LANGFUSE = "http://127.0.0.1:28109"

EXPECTED_TARGETS = 10
EXPECTED_RULES = {"ScrapeDown", "PipelineStalled", "ChatLatencyHigh"}


def get(url: str, auth: str | None = None) -> tuple[int, object]:
    req = urllib.request.Request(url)
    if auth:
        req.add_header("Authorization", "Basic " + auth)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, json.loads(r.read())


def main() -> None:
    failures = 0

    def check(name: str, ok: bool, detail: str) -> None:
        nonlocal failures
        print(f"{'PASS' if ok else 'FAIL'}: {name} — {detail}")
        if not ok:
            failures += 1

    # 1) Prometheus targets 10/10 up
    _, data = get(f"{PROM}/api/v1/targets")
    targets = [t for t in data["data"]["activeTargets"] if t["health"] == "up"]
    total = len(data["data"]["activeTargets"])
    check("prometheus targets", total == EXPECTED_TARGETS and len(targets) == total,
          f"{len(targets)}/{total} up (mong đợi {EXPECTED_TARGETS}/10): " +
          ", ".join(sorted(t["labels"]["job"] for t in targets)))

    # 2) SLO rules nạp đủ
    _, data = get(f"{PROM}/api/v1/rules")
    names = {r["name"] for g in data["data"]["groups"] for r in g["rules"]}
    check("slo rules", EXPECTED_RULES <= names, f"nap {sorted(names & EXPECTED_RULES)}")

    # 3) Alert trạng thái hiện tại (in ra để đối chiếu khi tắt/bật pipeline)
    _, data = get(f"{PROM}/api/v1/alerts")
    firing = [a["labels"]["alertname"] for a in data["data"]["alerts"]
              if a["state"] == "firing"]
    print(f"INFO: alert dang firing: {firing or 'khong co'}")

    # 4) Grafana dashboard >= 12 panels
    import base64
    auth = base64.b64encode(f"admin:{ENV['GRAFANA_ADMIN_PASSWORD']}".encode()).decode()
    _, dash = get(f"{GRAFANA}/api/dashboards/uid/day28-overview", auth)
    panels = len(dash["dashboard"]["panels"])
    check("grafana panels", panels >= 12, f"dashboard 'day28-overview' co {panels} panels (>= 12)")

    # 5) Langfuse health
    status = get(f"{LANGFUSE}/api/public/health")[0]
    check("langfuse health", status == 200, f"GET /api/public/health -> {status}")

    if failures:
        sys.exit(1)
    print("OK: CP6 Observability 5/5")


if __name__ == "__main__":
    main()
