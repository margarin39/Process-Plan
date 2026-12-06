"""UI 開発用のモックデータ(ui/src/mock/fixture.ts)を作る。

アプリ API がまだ無い間、画面を動かすためだけに使う。配布物の計算には使わない。
元データは共通のダミーデータ testdata/engine/calendar_busy.plan_request.json(繁忙期、遅れが出る)。
ロットは「納期順に 120kg まで詰める」だけの単純な詰め方で作る(エンジンの結果ではない)。

使い方: python3 ui/scripts/gen_mock_fixture.py          # 書き出す
        python3 ui/scripts/gen_mock_fixture.py --check  # 生成物と一致するか確かめる
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from jp_holidays import JP_HOLIDAYS  # noqa: E402

SOURCE = ROOT / "testdata/engine/calendar_busy.plan_request.json"
OUT = ROOT / "ui/src/mock/fixture.ts"

CAL_FROM = date(2027, 1, 1)
CAL_TO = date(2027, 3, 31)
TODAY = date(2027, 2, 10)  # モックの「今日」(再計算の as_of の既定)
OVERRIDES = {
    date(2027, 2, 13): {"is_working": True, "pour_count": None, "reason": "繁忙期のため土曜稼働"},
    date(2027, 2, 20): {"is_working": True, "pour_count": None, "reason": "繁忙期のため土曜稼働"},
    date(2027, 2, 16): {"is_working": False, "pour_count": None, "reason": "造型"},
    date(2027, 2, 17): {"is_working": False, "pour_count": None, "reason": "仕上げ"},
}


def main() -> int:
    req = json.loads(SOURCE.read_text(encoding="utf-8"))
    cap = req["constraints"]["pour_capacity_g"]
    min_fill = req["constraints"]["min_fill_g"]
    parts = {p["part_id"]: p for p in req["parts"]}

    # 部品・受注に整数 ID を振る(アプリ API の形)
    part_ids = {pid: i + 1 for i, pid in enumerate(sorted(parts))}
    orders = []
    for i, o in enumerate(sorted(req["orders"], key=lambda o: (o["due_date"], o["order_id"]))):
        p = parts[o["part_id"]]
        orders.append({
            "id": i + 1, "code": o["order_id"], "part_id": part_ids[o["part_id"]], "part_code": o["part_id"],
            "part_name": p["name"], "weight_g": p["weight_g"], "quantity": o["quantity"], "due_date": o["due_date"],
        })

    # 納期順に詰める
    lots: list[list[list[int]]] = []  # [[order_id, quantity], ...]
    cur: list[list[int]] = []
    cur_g = 0
    for o in orders:
        left = o["quantity"]
        while left > 0:
            fit = min(left, (cap - cur_g) // o["weight_g"])
            if fit > 0:
                cur.append([o["id"], fit])
                cur_g += fit * o["weight_g"]
                left -= fit
            if fit == 0 or cur_g >= min_fill:
                if cur_g >= min_fill or fit == 0:
                    lots.append(cur)
                    cur, cur_g = [], 0
    unassigned: list[dict] = []
    if cur:
        unassigned += [{"order_id": oid, "quantity": q, "reason": "CANNOT_FILL"} for oid, q in cur]

    available = [d["date"] for d in req["available_days"]]
    placed = []
    for i, lot in enumerate(lots):
        if i < len(available):
            placed.append({"lot_no": f"L{i + 1:04d}", "date": available[i], "pour_index": 1, "items": lot})
        else:
            unassigned += [{"order_id": oid, "quantity": q, "reason": "NO_AVAILABLE_DAY"} for oid, q in lot]

    merged: dict[tuple[int, str], int] = {}
    for u in unassigned:
        key = (u["order_id"], u["reason"])
        merged[key] = merged.get(key, 0) + u["quantity"]
    unassigned = [{"order_id": k[0], "quantity": q, "reason": k[1]} for k, q in merged.items()]

    days = []
    d = CAL_FROM
    while d <= CAL_TO:
        ov = OVERRIDES.get(d)
        days.append({"date": d.isoformat(), "holiday_name": JP_HOLIDAYS.get(d), "override": ov})
        d += timedelta(days=1)

    # 計画を作った後に入った急な注文(再計算の確かめ用)。部品は既存のものを使う
    rush_part = sorted(parts.values(), key=lambda p: (-p["weight_g"], p["part_id"]))[0]
    orders.append({
        "id": len(orders) + 1, "code": "RUSH01", "part_id": part_ids[rush_part["part_id"]],
        "part_code": rush_part["part_id"], "part_name": rush_part["name"], "weight_g": rush_part["weight_g"],
        "quantity": 4, "due_date": "2027-02-15", "added_after_plan": True,
    })

    fixture = {
        "source": "testdata/engine/calendar_busy.plan_request.json",
        "today": TODAY.isoformat(),
        "settings": {
            "pour_capacity_kg": cap / 1000, "min_fill_kg": min_fill / 1000,
            "unit_price_yen_per_kg": req["pricing"]["unit_price_yen_per_kg"],
            "remelt_loss_rate": req["pricing"]["remelt_loss_rate"],
            "default_pours_per_day": req["constraints"]["default_pours_per_day"],
        },
        "period_from": "2027-02-08",
        "period_to": "2027-02-26",
        "orders": [{k: v for k, v in o.items()} for o in orders],
        "days": days,
        "lots": placed,
        "unassigned": unassigned,
    }
    body = (
        "// 生成物: python3 ui/scripts/gen_mock_fixture.py(手で編集しない)。\n"
        "// UI 開発用のモックデータ。アプリ API ができるまで ?mock=1 で使う。配布物の計算には使わない。\n"
        "import type { MockFixture } from \"./types.js\";\n\n"
        f"export const FIXTURE: MockFixture = {json.dumps(fixture, ensure_ascii=False, indent=1)};\n"
    )
    if "--check" in sys.argv:
        if OUT.read_text(encoding="utf-8") != body:
            print(f"{OUT} が生成物と一致しません。python3 ui/scripts/gen_mock_fixture.py を実行してください")
            return 1
        print("ok")
        return 0
    OUT.write_text(body, encoding="utf-8")
    print(f"wrote {OUT}: lots={len(placed)} unassigned={len(unassigned)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
