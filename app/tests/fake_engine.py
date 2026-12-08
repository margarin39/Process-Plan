#!/usr/bin/env python3
"""テスト用の代わりのエンジン(ppos-engine と同じ入出力。contracts/engine/README.md v0.4.0)。

本物のエンジン(engine/、E1・E2 が実装中)ができるまで、アプリ層の統合テストに使う。計画の質は問わない:
納期順に先頭から 上限まで詰め、下限に届けば1回の湯入れにし、空いた枠に先頭から並べるだけ(= 比較基準と同じ)。
evaluate は手直し後の並びを検証し、守っていない箇所を violations に出す。出力は契約の Schema に合わせる。
"""
from __future__ import annotations

import json
import sys
from decimal import ROUND_HALF_UP, Decimal

CONTRACT = "0.4.0"
VERSION = "0.0.0-fake"


def out(obj, code=0):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.exit(code)


def error(code, message, request_id=None, exit_code=2):
    out({"contract_version": CONTRACT, "request_id": request_id, "status": "error",
         "error": {"code": code, "message": message}}, exit_code)


def yen(g: int, price, rate=1):
    if price is None or rate is None:
        return None
    v = Decimal(g) / 1000 * Decimal(str(price)) * Decimal(str(rate))
    return int(v.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def rate6(num, den):
    return None if den == 0 else float((Decimal(num) / Decimal(den)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def check_request(req):
    if req.get("contract_version") != CONTRACT:
        error("CONTRACT_VERSION_MISMATCH", "contract_version", req.get("request_id"))
    parts = {}
    for p in req["parts"]:
        if p["part_id"] in parts:
            error("DUPLICATE_ID", p["part_id"], req["request_id"])
        if p["weight_g"] > req["constraints"]["pour_capacity_g"]:
            error("PART_TOO_HEAVY", p["part_id"], req["request_id"])
        parts[p["part_id"]] = p
    seen = set()
    for o in req["orders"]:
        if o["order_id"] in seen:
            error("DUPLICATE_ID", o["order_id"], req["request_id"])
        seen.add(o["order_id"])
        if o["part_id"] not in parts:
            error("UNKNOWN_PART", o["part_id"], req["request_id"])
    return parts


def late_days(req, due: str, day: str) -> int:
    return sum(1 for w in req["working_days"] if due < w <= day)


def evaluate_schedule(req, parts, slots, weights, fixed_lots=frozenset(), fixed_orders=None):
    """slots: [{date, pour_index, lot_id, items[{order_id, quantity}]}] → (schedule, orders, unassigned, evaluation)"""
    cons, pricing = req["constraints"], req["pricing"]
    cap = cons["pour_capacity_g"]
    orders = {o["order_id"]: o for o in req["orders"]}
    scheduled = {oid: 0 for oid in orders}
    last_day = {}
    schedule = []
    for s in sorted(slots, key=lambda s: (s["date"], s["pour_index"], s["lot_id"])):
        items, total, late = [], 0, []
        for it in s["items"]:
            o = orders.get(it["order_id"])
            if o is None:
                continue
            w = parts[o["part_id"]]["weight_g"] * it["quantity"]
            items.append({"order_id": o["order_id"], "part_id": o["part_id"], "quantity": it["quantity"], "weight_g": w})
            total += w
            scheduled[o["order_id"]] += it["quantity"]
            last_day[o["order_id"]] = max(last_day.get(o["order_id"], ""), s["date"])
            ld = late_days(req, o["due_date"], s["date"])
            if ld > 0 and all(x["order_id"] != o["order_id"] for x in late):
                late.append({"order_id": o["order_id"], "due_date": o["due_date"], "late_days": ld})
        if not items:
            continue
        rem = max(cap - total, 0)
        fo = (fixed_orders or {}).get(s["lot_id"], set())
        if s["lot_id"] in fixed_lots:
            fo = {i["order_id"] for i in items}
        schedule.append({"date": s["date"], "pour_index": s["pour_index"], "fixed": s["lot_id"] in fixed_lots,
                         "fixed_order_ids": [i["order_id"] for i in items if i["order_id"] in fo],
                         "lot": {"lot_id": s["lot_id"], "items": items, "total_g": total, "remainder_g": rem,
                                 "earliest_due_date": min(orders[i["order_id"]]["due_date"] for i in items)},
                         "remainder_rate": rate6(rem, cap), "late_items": late,
                         "money": {"remelt_amount_yen": yen(rem, pricing["unit_price_yen_per_kg"]),
                                   "loss_amount_yen": yen(rem, pricing["unit_price_yen_per_kg"], pricing["remelt_loss_rate"])}})
    order_rows, unassigned = [], []
    late_cnt = late_total = late_max = unassigned_g = lateness = 0
    for o in req["orders"]:
        sq = min(scheduled[o["order_id"]], o["quantity"])
        uq = o["quantity"] - sq
        comp = last_day.get(o["order_id"])
        ld = None if comp is None else late_days(req, o["due_date"], comp)
        order_rows.append({"order_id": o["order_id"], "due_date": o["due_date"], "quantity": o["quantity"],
                           "scheduled_quantity": sq, "unassigned_quantity": uq, "completion_date": comp, "late_days": ld})
        if ld:
            late_cnt += 1
            late_total += ld
            late_max = max(late_max, ld)
        if uq:
            unassigned_g += uq * parts[o["part_id"]]["weight_g"]
    for s in schedule:
        for li in s["late_items"]:
            w = sum(i["weight_g"] for i in s["lot"]["items"] if i["order_id"] == li["order_id"])
            lateness += li["late_days"] * w
    rem_total = sum(s["lot"]["remainder_g"] for s in schedule)
    obj = {"unfilled": weights["unfilled"] * unassigned_g, "lateness": weights["lateness"] * lateness,
           "remainder": weights["remainder"] * rem_total}
    obj["total"] = obj["unfilled"] + obj["lateness"] + obj["remainder"]
    evaluation = {"pour_count": len(schedule), "total_metal_g": sum(s["lot"]["total_g"] for s in schedule),
                  "total_remainder_g": rem_total, "remainder_rate": rate6(rem_total, len(schedule) * cap),
                  "unassigned_g": unassigned_g, "late_order_count": late_cnt, "total_late_days": late_total,
                  "max_late_days": late_max, "objective": obj,
                  "money": {"remelt_amount_yen": yen(rem_total, pricing["unit_price_yen_per_kg"]),
                            "loss_amount_yen": yen(rem_total, pricing["unit_price_yen_per_kg"], pricing["remelt_loss_rate"])}}
    return schedule, order_rows, evaluation


def fixed_slots(req, parts):
    """fixed_pours を検査し、(固定の並び, 使った枠, 受注ごとの固定の個数, lot_id) を返す(エンジン契約 v0.3.0)。
    v0.4.0 の refill は、確定した部品のあとに、納期順に上限まで詰めた他の受注を足す(下限に届かなければ足さない)。"""
    cons = req["constraints"]
    avail = {d["date"]: d["pour_count"] for d in req["available_days"]}
    orders = {o["order_id"]: o for o in req["orders"]}
    placed, used, qty, ids = [], set(), {}, set()
    for n, fp in enumerate(req.get("fixed_pours", []), start=1):
        slot = (fp["date"], fp["pour_index"])
        total = 0
        for it in fp["items"]:
            o = orders.get(it["order_id"])
            if o is None:
                error("INVALID_FIXED_POUR", f"unknown order {it['order_id']}", req["request_id"])
            total += parts[o["part_id"]]["weight_g"] * it["quantity"]
            qty[o["order_id"]] = qty.get(o["order_id"], 0) + it["quantity"]
        lo = 0 if fp.get("refill") else cons["min_fill_g"]
        if slot in used or fp["pour_index"] > avail.get(fp["date"], 0) or not lo <= total <= cons["pour_capacity_g"]:
            error("INVALID_FIXED_POUR", f"bad fixed pour {slot}", req["request_id"])
        used.add(slot)
        lot_id = fp.get("lot_id") or f"F{n:04d}"
        ids.add(lot_id)
        placed.append({"date": fp["date"], "pour_index": fp["pour_index"], "lot_id": lot_id,
                       "items": [dict(it) for it in fp["items"]], "refill": bool(fp.get("refill")),
                       "pinned": {it["order_id"] for it in fp["items"]}, "total": total})
    for oid, q in qty.items():
        if q > orders[oid]["quantity"]:
            error("INVALID_FIXED_POUR", f"fixed quantity over order {oid}", req["request_id"])
    by_due = sorted(req["orders"], key=lambda o: (o["due_date"], o["order_id"]))
    for p in sorted((p for p in placed if p["refill"]), key=lambda p: (p["date"], p["pour_index"])):
        add, total = [], p["total"]
        for o in by_due:
            if o["order_id"] in p["pinned"]:
                continue
            w = parts[o["part_id"]]["weight_g"]
            k = min(o["quantity"] - qty.get(o["order_id"], 0), (cons["pour_capacity_g"] - total) // w)
            if k > 0:
                add.append({"order_id": o["order_id"], "quantity": k})
                total += k * w
        if cons["min_fill_g"] <= total:
            p["items"] += add
            for it in add:
                qty[it["order_id"]] = qty.get(it["order_id"], 0) + it["quantity"]
    return placed, used, qty, ids


def greedy(req, parts):
    cons = req["constraints"]
    cap, lo = cons["pour_capacity_g"], cons["min_fill_g"]
    fixed, used, fixed_qty, fixed_ids = fixed_slots(req, parts)
    remaining = {o["order_id"]: o["quantity"] - fixed_qty.get(o["order_id"], 0) for o in req["orders"]}
    by_due = sorted(req["orders"], key=lambda o: (o["due_date"], o["order_id"]))
    lots, cannot = [], []
    while any(remaining.values()):
        items, total = [], 0
        for o in by_due:
            w = parts[o["part_id"]]["weight_g"]
            k = min(remaining[o["order_id"]], (cap - total) // w)
            if k > 0:
                items.append({"order_id": o["order_id"], "quantity": k})
                total += k * w
                remaining[o["order_id"]] -= k
        if total < lo:
            for it in items:
                remaining[it["order_id"]] += it["quantity"]
            cannot = [o for o in by_due if remaining[o["order_id"]]]
            break
        lots.append(items)
    slots = [(d["date"], i) for d in req["available_days"] for i in range(1, d["pour_count"] + 1)
             if (d["date"], i) not in used]
    placed, no_day = list(fixed), []
    k = 0
    for n, items in enumerate(lots):
        if n < len(slots):
            k += 1
            while f"L{k:04d}" in fixed_ids:
                k += 1
            placed.append({"date": slots[n][0], "pour_index": slots[n][1], "lot_id": f"L{k:04d}", "items": items})
        else:
            no_day += items
    unassigned = []
    for o in cannot:
        unassigned.append((o, remaining[o["order_id"]], "CANNOT_FILL"))
    for it in no_day:
        o = next(x for x in req["orders"] if x["order_id"] == it["order_id"])
        unassigned.append((o, it["quantity"], "NO_AVAILABLE_DAY"))
    return placed, unassigned


def unassigned_rows(parts, rows):
    merged = {}
    for o, q, reason in rows:
        key = (o["order_id"], reason)
        merged[key] = merged.get(key, 0) + q
    out_rows = []
    by_id = {o["order_id"]: o for o, _, _ in rows}
    for (oid, reason), q in sorted(merged.items()):
        o = by_id[oid]
        out_rows.append({"order_id": oid, "part_id": o["part_id"], "quantity": q,
                         "weight_g": q * parts[o["part_id"]]["weight_g"], "reason": reason})
    return out_rows


def result(req, schedule, orders, unassigned, evaluation, baseline, stopped_by, violations):
    diff = {"objective_total": baseline["objective"]["total"] - evaluation["objective"]["total"],
            "total_remainder_g": baseline["total_remainder_g"] - evaluation["total_remainder_g"]}
    for k in ("remelt_amount_yen", "loss_amount_yen"):
        a, b = baseline["money"][k], evaluation["money"][k]
        diff[k] = None if a is None or b is None else a - b
    return {"contract_version": CONTRACT, "request_id": req["request_id"], "status": "ok",
            "engine": {"name": "ppos-engine", "version": VERSION}, "schedule": schedule, "unassigned": unassigned,
            "orders": orders, "evaluation": evaluation, "baseline": {"evaluation": baseline}, "difference": diff,
            "stats": {"elapsed_ms": 0, "iterations": 0, "stopped_by": stopped_by}, "violations": violations}


def cmd_plan(req):
    parts = check_request(req)
    placed, un = greedy(req, parts)
    fixed = fixed_slots(req, parts)[0]
    fixed_ids = {p["lot_id"] for p in fixed if not p["refill"]}
    pinned = {p["lot_id"]: p["pinned"] for p in fixed if p["refill"]}
    schedule, orders, ev = evaluate_schedule(req, parts, placed, req["settings"]["weights"], fixed_ids, pinned)
    cons = req["constraints"]
    violations = [{"code": "LOT_OUT_OF_RANGE", "message": "refill pour could not be filled", "date": s["date"],
                   "pour_index": s["pour_index"], "lot_id": s["lot"]["lot_id"], "total_g": s["lot"]["total_g"]}
                  for s in schedule if not cons["min_fill_g"] <= s["lot"]["total_g"] <= cons["pour_capacity_g"]]
    out(result(req, schedule, orders, unassigned_rows(parts, un), ev, ev, "converged", violations))


def cmd_evaluate(body):
    if body.get("contract_version") != CONTRACT:
        error("CONTRACT_VERSION_MISMATCH", "contract_version")
    req = body["request"]
    parts = check_request(req)
    cons = req["constraints"]
    avail = {d["date"]: d["pour_count"] for d in req["available_days"]}
    orders = {o["order_id"]: o for o in req["orders"]}
    violations, seen_slots, totals = [], {}, {}
    for s in body["schedule"]:
        total = 0
        for it in s["items"]:
            o = orders.get(it["order_id"])
            if o is None:
                violations.append({"code": "UNKNOWN_ORDER", "message": "unknown order", "order_id": it["order_id"],
                                   "lot_id": s["lot_id"]})
                continue
            total += parts[o["part_id"]]["weight_g"] * it["quantity"]
            totals[o["order_id"]] = totals.get(o["order_id"], 0) + it["quantity"]
        slot = (s["date"], s["pour_index"])
        if slot in seen_slots:
            violations.append({"code": "DUPLICATE_SLOT", "message": "two pours in one slot", "date": s["date"],
                               "pour_index": s["pour_index"], "lot_id": s["lot_id"]})
        seen_slots[slot] = s["lot_id"]
        if s["date"] not in avail:
            violations.append({"code": "DAY_NOT_AVAILABLE", "message": "day not available", "date": s["date"],
                               "pour_index": s["pour_index"], "lot_id": s["lot_id"]})
        elif s["pour_index"] > avail[s["date"]]:
            violations.append({"code": "POUR_SLOT_FULL", "message": "pour index over the day's count",
                               "date": s["date"], "pour_index": s["pour_index"], "lot_id": s["lot_id"]})
        if not cons["min_fill_g"] <= total <= cons["pour_capacity_g"]:
            violations.append({"code": "LOT_OUT_OF_RANGE", "message": "lot total out of range", "date": s["date"],
                               "pour_index": s["pour_index"], "lot_id": s["lot_id"], "total_g": total})
    for oid, q in totals.items():
        if q > orders[oid]["quantity"]:
            violations.append({"code": "QUANTITY_MISMATCH", "message": "scheduled more than ordered", "order_id": oid})
    # 固定の湯入れ(v0.3.0): 同じ枠に同じ中身で残っていれば fixed、そうでなければ FIXED_POUR_CHANGED
    by_slot = {(s["date"], s["pour_index"]): s for s in body["schedule"]}
    kept, kept_items = set(), {}
    for fp in req.get("fixed_pours", []):
        s = by_slot.get((fp["date"], fp["pour_index"]))
        if fp.get("refill"):   # v0.4.0: 確定した部品だけが同じ枠に同じ個数で残っていればよい
            have = {i["order_id"]: i["quantity"] for i in (s["items"] if s else [])}
            for it in fp["items"]:
                if have.get(it["order_id"]) == it["quantity"]:
                    kept_items.setdefault(s["lot_id"], set()).add(it["order_id"])
                else:
                    v = {"code": "FIXED_ITEM_CHANGED", "message": "confirmed item changed", "date": fp["date"],
                         "pour_index": fp["pour_index"], "order_id": it["order_id"]}
                    if fp.get("lot_id"):
                        v["lot_id"] = fp["lot_id"]
                    violations.append(v)
            continue
        same = s is not None and sorted((i["order_id"], i["quantity"]) for i in s["items"]) == \
            sorted((i["order_id"], i["quantity"]) for i in fp["items"])
        if same:
            kept.add(s["lot_id"])
        else:
            v = {"code": "FIXED_POUR_CHANGED", "message": "fixed pour changed", "date": fp["date"],
                 "pour_index": fp["pour_index"]}
            if fp.get("lot_id"):
                v["lot_id"] = fp["lot_id"]
            violations.append(v)
    schedule, order_rows, ev = evaluate_schedule(req, parts, body["schedule"], req["settings"]["weights"], kept,
                                                 kept_items)
    un = []
    for o in order_rows:
        if o["unassigned_quantity"]:
            un.append((orders[o["order_id"]], o["unassigned_quantity"], "CANNOT_FILL"))
    placed, _ = greedy(req, parts)
    _, _, base = evaluate_schedule(req, parts, placed, req["settings"]["weights"], frozenset())
    out(result(req, schedule, order_rows, unassigned_rows(parts, un), ev, base, "not_optimized", violations))


def main():
    if len(sys.argv) != 2:
        error("UNKNOWN_COMMAND", "usage")
    cmd = sys.argv[1]
    if cmd == "version":
        out({"name": "ppos-engine", "version": VERSION, "contract_version": CONTRACT})
    try:
        body = json.loads(sys.stdin.read())
    except json.JSONDecodeError:
        error("INVALID_JSON", "invalid json")
    if cmd == "plan":
        cmd_plan(body)
    elif cmd == "evaluate":
        cmd_evaluate(body)
    elif cmd == "boom":
        error("INTERNAL", "boom", exit_code=3)
    else:
        error("UNKNOWN_COMMAND", cmd)


if __name__ == "__main__":
    main()
