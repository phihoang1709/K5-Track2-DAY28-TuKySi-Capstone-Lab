"""Chạy hợp đồng dữ liệu. Mỗi kiểm tra tìm các dòng VI PHẠM; có dù chỉ một dòng thì cả bước bị chặn (HTTP 422)."""
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import yaml

from pipeline.app import lake

CONTRACT = yaml.safe_load((Path(__file__).parents[1] / "contract.yaml").read_text(encoding="utf-8"))


class ContractViolation(Exception):
    def __init__(self, failed: list[dict]):
        super().__init__("vi phạm hợp đồng: " + ", ".join(f["check"] for f in failed))
        self.failed = failed


def check(datasets: list[str], run_id: str, source_version: int) -> dict:
    db = duckdb.connect()
    for name in {d for group in CONTRACT["schema"] for d in [group["name"], *group.get("uses", [])]}:
        if (data := lake.read(f"silver/{name}")) is not None:
            db.register(name, data)
    failed, total = [], 0
    for group in CONTRACT["schema"]:
        if group["name"] not in datasets:
            continue
        for rule in group["quality"]:
            total += 1
            count = db.execute(f"SELECT count(*) FROM ({rule['violations']})").fetchone()[0]
            if count:
                sample = db.execute(f"{rule['violations']} LIMIT 20").to_arrow_table().to_pylist()
                failed.append({"dataset": group["name"], "check": rule["name"], "rows": count, "sample": sample})
    report = {"run_id": run_id, "checked_at": datetime.now(timezone.utc).isoformat(), "contract": CONTRACT["version"],
              "datasets": datasets, "source_version": source_version, "checks": total, "failed": failed}
    label = "docs" if "documents" in datasets else "cdc"
    lake.put_json(f"contracts/{label}/latest.json", report)
    if failed:
        # Tên theo phiên bản nguồn: cùng một lỗi kiểm lại nhiều lần vẫn chỉ là một hồ sơ cách ly
        lake.put_json(f"quarantine/contract/{label}-v{source_version}.json", report)
        raise ContractViolation([{k: f[k] for k in ("dataset", "check", "rows")} for f in failed])
    return {"changed": False, "ok": True, "checks": total}
