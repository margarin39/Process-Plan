#!/usr/bin/env python3
"""ダミーデータ(エンジンの PlanRequest と開発用 DB の seed)を作る。

決定的: 同じ版のこのスクリプトからは、いつも同じファイルができる。
出力:
  testdata/engine/<name>.plan_request.json   エンジンの入力(E1/E2 共通)
  db/seed/dev_seed.sql                        開発用 DB の初期データ(配布物には入れない)

使い方:  python3 tools/gen_dummy.py            # 書き出す
         python3 tools/gen_dummy.py --check    # 書き出した内容と一致するか確かめる(CI)
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jp_holidays import JP_HOLIDAYS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CONTRACT_VERSION = "0.3.0"
CAPACITY_G = 120000          # 既定: 1回の湯入れ 120kg
TOLERANCE = 0.03             # 既定: 余り許容 3%


def min_fill_g(capacity_g: int, tolerance: float) -> int:
    """下限 = 上限 × (1 − 許容率) を g 未満切り上げ。アプリ層と同じ式(contracts/engine/README.md)。"""
    return -(-capacity_g * round((1 - tolerance) * 10000) // 10000)
DEFAULT_SETTINGS = {
    "weights": {"unfilled": 1000000, "lateness": 1000, "remainder": 1},
    "random_seed": 12345,
    "max_iterations": 200000,
}


@dataclass
class Dataset:
    name: str
    description: str
    start: date
    end: date
    parts: list[dict] = field(default_factory=list)
    orders: list[dict] = field(default_factory=list)
    unblocked_saturdays: list[date] = field(default_factory=list)
    blocked_days: list[date] = field(default_factory=list)
    pricing: dict = field(default_factory=lambda: {"unit_price_yen_per_kg": 400, "remelt_loss_rate": 0.05})
    capacity_g: int = CAPACITY_G
    tolerance: float = TOLERANCE
    pours_per_day: int = 1

    def available_days(self, start: date | None = None) -> list[date]:
        """湯入れできる日。start を渡すとそこから数える(遅れ日数用の稼働日に使う)。"""
        days = []
        d = start or self.start
        while d <= self.end:
            working = d.weekday() < 5 and d not in JP_HOLIDAYS
            if d in self.unblocked_saturdays:
                working = True
            if d in self.blocked_days:
                working = False
            if working:
                days.append(d)
            d += timedelta(days=1)
        return days

    def to_request(self) -> dict:
        return {
            "contract_version": CONTRACT_VERSION,
            "request_id": f"dummy-{self.name}",
            "constraints": {"pour_capacity_g": self.capacity_g,
                            "min_fill_g": min_fill_g(self.capacity_g, self.tolerance),
                            "default_pours_per_day": self.pours_per_day},
            "parts": self.parts,
            "orders": self.orders,
            "available_days": [{"date": d.isoformat(), "pour_count": self.pours_per_day}
                               for d in self.available_days()],
            "working_days": [d.isoformat() for d in self.available_days(
                min([self.start] + [date.fromisoformat(o["due_date"]) for o in self.orders]))],
            "pricing": self.pricing,
            "settings": DEFAULT_SETTINGS,
        }


def make_parts(rng: random.Random, prefix: str, n: int, lo_g: int, hi_g: int) -> list[dict]:
    parts = []
    for i in range(1, n + 1):
        # 10g 単位に丸めた重量。小さい部品を多めにする(対数一様)。
        w = int(round(lo_g * (hi_g / lo_g) ** rng.random(), -1))
        w = max(lo_g, min(hi_g, w))
        parts.append({"part_id": f"{prefix}{i:04d}", "name": f"部品{prefix}{i:04d}", "weight_g": w})
    return parts


def make_orders(rng: random.Random, prefix: str, parts: list[dict], n: int, days: list[date],
                target_total_g: int) -> list[dict]:
    """合計重量がおよそ target_total_g になる受注を n 行作る。納期は期間に散らす。"""
    per_order = target_total_g / n
    orders = []
    for i in range(1, n + 1):
        p = rng.choice(parts)
        qty = max(1, round(per_order * rng.uniform(0.3, 1.7) / p["weight_g"]))
        # 納期は期間の 20% 地点以降(すぐ遅れになる受注ばかりにしない)
        due = days[min(len(days) - 1, int(len(days) * rng.uniform(0.2, 1.05)))]
        orders.append({"order_id": f"{prefix}{i:04d}", "part_id": p["part_id"], "quantity": qty,
                       "due_date": due.isoformat()})
    used = {o["part_id"] for o in orders}
    return orders, [p for p in parts if p["part_id"] in used]


def build() -> list[Dataset]:
    out: list[Dataset] = []

    # 1. 小さい工場: 2週間、受注 30 行、部品 0.5〜20kg
    rng = random.Random(1)
    ds = Dataset("small", "小さい工場(2人前後): 2週間、受注30行", date(2027, 1, 4), date(2027, 1, 15))
    parts = make_parts(rng, "S", 50, 500, 20000)
    ds.orders, ds.parts = make_orders(rng, "SO", parts, 30, ds.available_days(), len(ds.available_days()) * 110000)
    out.append(ds)

    # 2. 大きい工場: 3か月、受注 300 行、部品 0.2〜30kg
    rng = random.Random(2)
    ds = Dataset("large", "大きい工場(30人前後): 3か月、受注300行", date(2027, 1, 4), date(2027, 3, 31))
    parts = make_parts(rng, "L", 500, 200, 30000)
    ds.orders, ds.parts = make_orders(rng, "LO", parts, 300, ds.available_days(), len(ds.available_days()) * 112000)
    out.append(ds)

    # 3. v1.0 の上限: 3か月、受注 500 行(性能テスト用。60 秒以内)
    rng = random.Random(3)
    ds = Dataset("limit", "v1.0 の上限: 3か月、受注500行、部品2,000件から選ぶ", date(2027, 1, 4), date(2027, 3, 31))
    parts = make_parts(rng, "X", 2000, 100, 30000)
    ds.orders, ds.parts = make_orders(rng, "XO", parts, 500, ds.available_days(), len(ds.available_days()) * 118000)
    out.append(ds)

    # 4. 小さい部品ばかり: 0.1〜1.5kg、1ロットの部品個数が多い
    rng = random.Random(4)
    ds = Dataset("small_parts_only", "小さい部品ばかり(0.15〜1.5kg)。1ロットに数百個入る(上限 1,000 個以内)", date(2027, 2, 1), date(2027, 2, 12))
    parts = make_parts(rng, "P", 40, 150, 1500)
    ds.orders, ds.parts = make_orders(rng, "PO", parts, 40, ds.available_days(), len(ds.available_days()) * 115000)
    out.append(ds)

    # 5. 大きい部品が混じる: 40〜119kg の部品が入り、組み合わせが難しい
    rng = random.Random(5)
    ds = Dataset("heavy_mixed", "大きい部品(40〜119kg)が混じる", date(2027, 2, 1), date(2027, 2, 26))
    parts = make_parts(rng, "H", 30, 500, 15000) + [
        {"part_id": "H9001", "name": "大物A", "weight_g": 40000},
        {"part_id": "H9002", "name": "大物B", "weight_g": 58500},
        {"part_id": "H9003", "name": "大物C", "weight_g": 77700},
        {"part_id": "H9004", "name": "大物D(単体で範囲内)", "weight_g": 118000},
        {"part_id": "H9005", "name": "大物E(単体で上限近く)", "weight_g": 119900},
    ]
    days = ds.available_days()
    orders, used = make_orders(rng, "HO", parts[:30], 25, days, len(days) * 80000)
    for i, (pid, qty) in enumerate([("H9001", 3), ("H9002", 2), ("H9003", 2), ("H9004", 1), ("H9005", 1)], start=1):
        orders.append({"order_id": f"HO9{i:03d}", "part_id": pid, "quantity": qty,
                       "due_date": days[min(len(days) - 1, 3 + i * 2)].isoformat()})
    ds.orders = orders
    ds.parts = used + parts[30:]
    out.append(ds)

    # 6. 116.4kg に届かない: 受注の合計が足りない/組み合わせが作れない
    ds = Dataset("cannot_fill", "116.4kg に届かない(未充足が出る)", date(2027, 2, 1), date(2027, 2, 5))
    ds.parts = [
        {"part_id": "C0001", "name": "部品C1", "weight_g": 50000},
        {"part_id": "C0002", "name": "部品C2", "weight_g": 7300},
    ]
    ds.orders = [
        {"order_id": "CO0001", "part_id": "C0001", "quantity": 1, "due_date": "2027-02-03"},
        {"order_id": "CO0002", "part_id": "C0002", "quantity": 5, "due_date": "2027-02-04"},
    ]
    out.append(ds)

    # 7. 繁忙期: 土曜のブロックを外す・平日をブロックする(造型の予定)・祝日をまたぐ
    rng = random.Random(7)
    ds = Dataset("calendar_busy", "繁忙期: 土曜2日を解除、平日2日をブロック、祝日(2/11, 2/23)をまたぐ",
                 date(2027, 2, 8), date(2027, 2, 26))
    ds.unblocked_saturdays = [date(2027, 2, 13), date(2027, 2, 20)]
    ds.blocked_days = [date(2027, 2, 16), date(2027, 2, 17)]
    parts = make_parts(rng, "B", 60, 300, 20000)
    # 稼働日より多めの受注 → 納期遅れが出る
    ds.orders, ds.parts = make_orders(rng, "BO", parts, 60, ds.available_days(), len(ds.available_days()) * 130000)
    ds.pricing = {"unit_price_yen_per_kg": 420.5, "remelt_loss_rate": 0.04}
    out.append(ds)

    # 8. 単価・損失率が未設定(金額は null になる)
    rng = random.Random(8)
    ds = Dataset("pricing_unset", "購入単価と損失率が未設定(金額は null)", date(2027, 1, 18), date(2027, 1, 22))
    parts = make_parts(rng, "U", 20, 500, 10000)
    ds.orders, ds.parts = make_orders(rng, "UO", parts, 12, ds.available_days(), len(ds.available_days()) * 110000)
    ds.pricing = {"unit_price_yen_per_kg": None, "remelt_loss_rate": None}
    out.append(ds)

    # 9. 30人規模で湯入れが大きく、1日複数回: 1回 250kg・余り許容 3%・1日2回
    rng = random.Random(9)
    ds = Dataset("multi_pour", "30人規模の想定: 1回250kg、余り許容3%、1日2回、1か月", date(2027, 3, 1), date(2027, 3, 31))
    ds.capacity_g, ds.pours_per_day = 250000, 2
    parts = make_parts(rng, "M", 300, 300, 60000)
    days = ds.available_days()
    ds.orders, ds.parts = make_orders(rng, "MO", parts, 250, days, len(days) * 2 * 235000)
    out.append(ds)

    return out


def sql_str(s: str | None) -> str:
    return "NULL" if s is None else "'" + s.replace("'", "''") + "'"


def render_seed(datasets: list[Dataset]) -> str:
    """開発用 DB の seed。'large' を部品マスタ・受注として入れ、'calendar_busy' のカレンダー設定を入れる。"""
    large = next(d for d in datasets if d.name == "large")
    busy = next(d for d in datasets if d.name == "calendar_busy")
    lines = [
        "-- 開発用ダミーデータ(tools/gen_dummy.py が生成。手で編集しない)",
        "-- 配布物には入れない。適用: psql -v ON_ERROR_STOP=1 -f db/seed/dev_seed.sql",
        "BEGIN;",
        "",
        "INSERT INTO parts (code, name, weight_kg) VALUES",
    ]
    lines.append(",\n".join(
        f"  ({sql_str(p['part_id'])}, {sql_str(p['name'])}, {p['weight_g'] / 1000:.3f})" for p in large.parts) + ";")
    lines += ["", "INSERT INTO orders (code, part_id, quantity, due_date) VALUES"]
    lines.append(",\n".join(
        f"  ({sql_str(o['order_id'])}, (SELECT id FROM parts WHERE code = {sql_str(o['part_id'])}), "
        f"{o['quantity']}, DATE {sql_str(o['due_date'])})" for o in large.orders) + ";")
    lines += ["", "INSERT INTO calendar_overrides (day, is_working, reason) VALUES"]
    rows = [f"  (DATE '{d.isoformat()}', TRUE, '繁忙期のため土曜稼働')" for d in busy.unblocked_saturdays]
    rows += [f"  (DATE '{d.isoformat()}', FALSE, '造型')" for d in busy.blocked_days]
    lines.append(",\n".join(rows) + ";")
    lines += [
        "",
        "INSERT INTO pricing_settings (unit_price_yen_per_kg, remelt_loss_rate, note) VALUES",
        "  (400.00, 0.0500, 'ダミー: 仮の単価、損失率は既定の 5%');",
        "",
        "COMMIT;",
        "",
    ]
    return "\n".join(lines)


def outputs() -> dict[Path, str]:
    datasets = build()
    files: dict[Path, str] = {}
    index = []
    for ds in datasets:
        req = ds.to_request()
        path = ROOT / "testdata" / "engine" / f"{ds.name}.plan_request.json"
        files[path] = json.dumps(req, ensure_ascii=False, indent=1) + "\n"
        total_g = sum(o["quantity"] * next(p["weight_g"] for p in ds.parts if p["part_id"] == o["part_id"])
                      for o in ds.orders)
        index.append({"name": ds.name, "description": ds.description, "orders": len(ds.orders),
                      "parts": len(ds.parts), "available_days": len(req["available_days"]),
                      "total_weight_g": total_g})
    files[ROOT / "testdata" / "engine" / "index.json"] = json.dumps(index, ensure_ascii=False, indent=1) + "\n"
    files[ROOT / "db" / "seed" / "dev_seed.sql"] = render_seed(datasets)
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="生成物がコミット済みの内容と一致するか確かめる")
    args = ap.parse_args()
    bad = 0
    for path, content in outputs().items():
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                print(f"out of date: {path.relative_to(ROOT)}", file=sys.stderr)
                bad += 1
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
    if bad:
        print("run: python3 tools/gen_dummy.py", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
