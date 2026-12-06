"""ダミーデータ9種(testdata/engine/<name>.plan_request.json、tools/gen_dummy.py が生成)を開発用 DB に入れる。

エンジン向けの PlanRequest から、部品マスタ・受注・湯入れ条件・単価・カレンダーの上書きを作る。
入れた DB でその期間の計画を作ると、アプリ層がエンジンへ渡す PlanRequest は元のファイルと
request_id を除いて同じになる(tests/test_dummy_data.py が9種すべてで確かめる)。

開発用。配布物では使わない。既存の部品・受注・カレンダーの上書きを消してから入れる(記録のテーブルは消さない)。
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from .calendar import CalendarData, days_between
from .units import min_fill_g as mf

NAMES = ["small", "large", "limit", "small_parts_only", "heavy_mixed", "cannot_fill", "calendar_busy",
         "pricing_unset", "multi_pour"]


def testdata_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "testdata" / "engine"


def load_request(name: str, directory: Path | None = None) -> dict:
    if name not in NAMES:
        raise ValueError(f"unknown dummy data: {name} (choose from {', '.join(NAMES)})")
    return json.loads(((directory or testdata_dir()) / f"{name}.plan_request.json").read_text(encoding="utf-8"))


def tolerance_rate(capacity_g: int, min_fill_g: int) -> Decimal:
    """下限から余り許容率(小数 4 桁)を戻す。ceil(上限 × (1 − 率)) が下限に一致するものを選ぶ。"""
    for places in range(0, 5):
        q = Decimal(1).scaleb(-places)
        rate = (Decimal(capacity_g - min_fill_g) / capacity_g).quantize(q)
        if mf(Decimal(capacity_g) / 1000, rate) == min_fill_g:
            return rate
    raise ValueError("min_fill_g cannot be expressed with a 4-digit tolerance rate")


def period(req: dict) -> tuple[date, date]:
    days = [date.fromisoformat(d["date"]) for d in req["available_days"]]
    return min(days), max(days)


def load_into(conn, req: dict) -> dict:
    """1つのトランザクションの中で呼ぶ。戻り値は計画を作るときの {period_from, period_to}。"""
    cons = req["constraints"]
    cap_kg = Decimal(cons["pour_capacity_g"]) / 1000
    conn.execute("DELETE FROM orders")
    conn.execute("DELETE FROM parts")
    conn.execute("DELETE FROM calendar_overrides")
    conn.execute("INSERT INTO plant_settings (pour_capacity_kg, remainder_tolerance_rate, default_pours_per_day, note) "
                 "VALUES (%s, %s, %s, %s)",
                 (cap_kg, tolerance_rate(cons["pour_capacity_g"], cons["min_fill_g"]), cons["default_pours_per_day"],
                  f"ダミー: {req['request_id']}"))
    pr = req["pricing"]
    conn.execute("INSERT INTO pricing_settings (unit_price_yen_per_kg, remelt_loss_rate, note) VALUES (%s, %s, %s)",
                 (None if pr["unit_price_yen_per_kg"] is None else Decimal(str(pr["unit_price_yen_per_kg"])),
                  None if pr["remelt_loss_rate"] is None else Decimal(str(pr["remelt_loss_rate"])),
                  f"ダミー: {req['request_id']}"))
    part_ids = {}
    for p in req["parts"]:
        r = conn.execute("INSERT INTO parts (code, name, weight_kg) VALUES (%s, %s, %s) RETURNING id",
                         (p["part_id"], p.get("name") or p["part_id"], Decimal(p["weight_g"]) / 1000)).fetchone()
        part_ids[p["part_id"]] = r["id"]
    for o in req["orders"]:
        conn.execute("INSERT INTO orders (code, part_id, quantity, due_date) VALUES (%s, %s, %s, %s)",
                     (o["order_id"], part_ids[o["part_id"]], o["quantity"], o["due_date"]))

    # カレンダー: 既定(平日・祝日なし)との差を calendar_overrides に入れる
    start, end = period(req)
    first = min([start] + [date.fromisoformat(d) for d in req["working_days"]])
    ppd = cons["default_pours_per_day"]
    cal = CalendarData.load(conn, first, end, ppd)
    want = {date.fromisoformat(d["date"]): d["pour_count"] for d in req["available_days"]}
    working = {date.fromisoformat(d) for d in req["working_days"]}
    for d in days_between(first, end):
        default = d.isoweekday() <= 5 and d not in cal.holidays
        should_work = d in want if start <= d else d in working
        count = want.get(d, ppd)
        if should_work and (not default or count != ppd):
            conn.execute("INSERT INTO calendar_overrides (day, is_working, pour_count, reason) VALUES (%s, true, %s, %s)",
                         (d, None if count == ppd else count, "ダミー: 稼働"))
        elif not should_work and default:
            conn.execute("INSERT INTO calendar_overrides (day, is_working, reason) VALUES (%s, false, %s)",
                         (d, "ダミー: ブロック"))
    return {"period_from": start.isoformat(), "period_to": end.isoformat()}
