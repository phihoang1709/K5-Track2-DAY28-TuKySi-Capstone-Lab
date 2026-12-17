"""Sinh dữ liệu mẫu XÁC ĐỊNH: cùng seed thì ra cùng từng byte. Mọi công ty đều hư cấu.

    python -m pipeline.tools.generate --seed 28 --out /tmp/data      ghi 3 file CSV và in mã SHA-256
"""
import argparse
import csv
import hashlib
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

TRIEU = 1_000_000
CAP = {"sme": 400 * TRIEU, "mid": 2_000 * TRIEU, "enterprise": 10_000 * TRIEU}          # trần theo phân khúc
CREDIT_STEP = {"sme": (50, 400, 10), "mid": (300, 2_000, 50), "enterprise": (2_000, 10_000, 250)}   # triệu: từ, đến, bước
ORDER_RANGE = {"sme": (2, 60), "mid": (15, 300), "enterprise": (80, 1_500)}                 # triệu
REGIONS = ["Hà Nội", "Hải Phòng", "Quảng Ninh", "Nghệ An", "Đà Nẵng", "TP. Hồ Chí Minh", "Bình Dương", "Cần Thơ"]
KINDS = ["Công ty TNHH", "Công ty Cổ phần", "Công ty TNHH MTV", "Doanh nghiệp tư nhân"]
FIELDS = ["Nội Thất", "Thiết Bị Giáo Dục", "Thương Mại", "Xây Dựng", "Dịch Vụ Văn Phòng", "In Ấn", "Logistics", "Công Nghệ",
          "Dược Phẩm", "Thực Phẩm"]
FIRST = ["An", "Bình", "Minh", "Hoàng", "Đại", "Tân", "Phú", "Thịnh", "Hưng", "Vạn", "Kim", "Thiên", "Đông", "Nam", "Gia", "Quang"]
LAST = ["Phát", "Khang", "Long", "Thành", "Lợi", "Tiến", "Vượng", "Hải", "Sơn", "Đạt", "Anh", "Nguyên", "Lâm", "Phong"]
REASONS = ["Mở thêm chi nhánh", "Chuẩn bị hàng mùa khai giảng", "Nhận dự án trang bị văn phòng mới", "Mở rộng kho hàng",
           "Đơn hàng lớn cuối năm", "Bổ sung máy in cho hệ thống cửa hàng", "Thay mới thiết bị họp trực tuyến"]
START = datetime(2026, 9, 1, tzinfo=timezone.utc)          # mốc cố định, không dùng giờ hiện tại


def generate(seed: int, accounts: int = 240, orders: int = 2400, requests: int = 320) -> dict[str, list[dict]]:
    r = random.Random(seed)
    when = lambda: (START + timedelta(minutes=r.randrange(90 * 24 * 60))).isoformat()
    names = [f"{kind} {field} {a} {b}" for kind in KINDS for field in FIELDS for a in FIRST for b in LAST]
    people = []
    for i, name in enumerate(r.sample(names, accounts)):
        segment = r.choices(["sme", "mid", "enterprise"], weights=[60, 30, 10])[0]
        low, high, step = CREDIT_STEP[segment]
        people.append({"id": f"C-{1001 + i}", "display_name": name, "region": r.choice(REGIONS), "segment": segment,
                       "status": r.choices(["active", "paused", "pending"], weights=[85, 8, 7])[0],
                       "credit_vnd": r.randrange(low, high + 1, step) * TRIEU, "updated_at": when()})
    bought = []
    for i in range(orders):
        buyer = r.choice(people)
        bought.append({"id": f"O-{10001 + i}", "account_id": buyer["id"],
                       "amount_vnd": r.randint(*ORDER_RANGE[buyer["segment"]]) * TRIEU,
                       "status": r.choices(["draft", "confirmed", "paid"], weights=[15, 30, 55])[0], "updated_at": when()})
    asked = []
    for i in range(requests):
        who = r.choice(people)
        wanted = min(who["credit_vnd"] * r.randint(105, 130) // 100 // TRIEU * TRIEU, CAP[who["segment"]])
        asked.append({"id": f"R-{1 + i}", "account_id": who["id"], "requested_vnd": wanted, "reason": r.choice(REASONS),
                      "status": r.choices(["submitted", "approved", "rejected"], weights=[25, 55, 20])[0],
                      "idempotency_key": f"seed-{seed}-{1 + i:05d}", "updated_at": when()})
    return {"crm.accounts": people, "erp.orders": bought, "erp.credit_requests": asked}


def write_csv(data: dict[str, list[dict]], out: Path) -> dict[str, str]:
    """Ghi CSV, trả về mã SHA-256 của từng file."""
    out.mkdir(parents=True, exist_ok=True)
    sums = {}
    for name, rows in data.items():
        path = out / f"{name}.csv"
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        sums[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return sums


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, default=28)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    data = generate(args.seed)
    for name, checksum in write_csv(data, args.out).items():
        print(f"{checksum}  {name}  {len(data[name])} dòng")
