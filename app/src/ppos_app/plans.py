"""F2〜F5 計画の作成・確認・手直し・確定と、F7 の記録(plan_* テーブルは追記のみ)。

- エンジンの ID: 受注は受注コード、部品は部品コード(その時点の値)を order_id / part_id に使う。
  DB の ID と表示用の名前は plan_runs.calendar_snapshot の "masters" に写しを残す(受注や部品を後で消しても表示できる)。
- 版: 0 = エンジンの出力(plan_runs.engine_response)。手直しごとに plan_adjustments に 1, 2, … と足す。
- 記録に失敗したら操作を失敗にする(500 RECORDING_FAILED)。黙って捨てない。
"""
from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from . import ENGINE_CONTRACT_VERSION, __version__, adjust
from .calendar import CalendarData, days_between
from .engine import Engine
from .errors import ApiError, conflict, invalid, not_found
from .masters import plant_settings_row, pricing_row
from .units import g_to_kg, json_number, kg_to_g, min_fill_g
from .validation import Validator

MAX_ORDERS = 500          # エンジン契約の上限(受注 500 行)
MAX_PERIOD_DAYS = 93      # 計画期間の上限(「最長 3 か月を目安」)


# ===== 記録の読み出し =====
class PlanState:
    """1つの計画作成(plan_run)の現在の状態。"""

    def __init__(self, run: dict, adjustments: list[dict], confirmation: dict | None):
        self.run = run
        self.adjustments = adjustments
        self.confirmation = confirmation

    @property
    def version(self) -> int:
        return self.adjustments[-1]["version"] if self.adjustments else 0

    def result(self, version: int | None = None) -> dict:
        v = self.version if version is None else version
        if v == 0:
            return self.run["engine_response"]
        return next(a["result"] for a in self.adjustments if a["version"] == v)

    @property
    def state(self) -> str:
        return "confirmed" if self.confirmation else "draft"

    def locked(self, version: int | None = None) -> set[str]:
        """その版で鍵の付いた湯入れ(lot_no)。版 0 の鍵(再計算で引き継いだもの)から、手直しの履歴をたどって決める。
        湯入れが move_item で空になって消えれば、鍵も消える。"""
        v = self.version if version is None else version
        locks = set(self.run.get("locked_lot_nos") or [])
        for a in self.adjustments:
            if a["version"] > v:
                break
            if a["kind"] == "lock_pour":
                locks.add(a["detail"]["lot_no"])
            elif a["kind"] == "unlock_pour":
                locks.discard(a["detail"]["lot_no"])
            elif a["kind"] == "revert":
                locks = self.locked(a["detail"]["to_version"])
        return locks & {s["lot"]["lot_id"] for s in self.result(v)["schedule"]}

    def confirmed(self, version: int | None = None) -> set[tuple[str, str]]:
        """その版で確定した部品 {(lot_no, エンジンの order_id)}(受注・部品ごとの確定、0005)。版 0 の確定(再計算で引き継いだもの)から、
        手直しの履歴(confirm_items / unconfirm_items / revert)をたどって決める。計画全体の確定(plan_confirmations)とは別。"""
        v = self.version if version is None else version
        items = {(c["lot_no"], c["order_id"]) for c in (self.run.get("confirmed_items") or [])}
        for a in self.adjustments:
            if a["version"] > v:
                break
            if a["kind"] == "confirm_items":
                items |= {(x["lot_no"], x["order_id"]) for x in a["detail"]["items"]}
            elif a["kind"] == "unconfirm_items":
                items -= {(x["lot_no"], x["order_id"]) for x in a["detail"]["items"]}
            elif a["kind"] == "revert":
                items = self.confirmed(a["detail"]["to_version"])
        return items & present_items(self.result(v))


def present_items(result: dict) -> set[tuple[str, str]]:
    return {(s["lot"]["lot_id"], it["order_id"]) for s in result["schedule"] for it in s["lot"]["items"]}


def load_state(conn, plan_id: int, *, lock: bool = False) -> PlanState:
    run = conn.execute("SELECT * FROM plan_runs WHERE id = %s" + (" FOR UPDATE" if lock else ""), (plan_id,)).fetchone()
    if run is None or run["status"] != "succeeded":
        raise not_found("計画")
    adjs = conn.execute("SELECT * FROM plan_adjustments WHERE plan_run_id = %s ORDER BY version", (plan_id,)).fetchall()
    conf = conn.execute("SELECT * FROM plan_confirmations WHERE plan_run_id = %s", (plan_id,)).fetchone()
    return PlanState(run, adjs, conf)


# ===== 表示の形(アプリ API の Plan)へ =====
class Masters:
    """記録の写しから、エンジンの ID → DB の ID と表示名を引く。"""

    def __init__(self, run: dict):
        req = run["engine_request"]
        snap = run["calendar_snapshot"].get("masters", {})
        self.orders = {o["code"]: o for o in snap.get("orders", [])}
        self.req_orders = {o["order_id"]: o for o in req["orders"]}
        self.parts = {p["part_id"]: p for p in req["parts"]}

    def order(self, eid: str) -> dict:
        m = self.orders.get(eid) or {"id": 0, "code": eid, "part_code": "", "part_name": ""}
        ro = self.req_orders.get(eid, {})
        return {"order_id": m["id"], "order_code": m["code"], "part_code": m["part_code"] or ro.get("part_id", ""),
                "part_name": m["part_name"], "due_date": ro.get("due_date")}

    def db_order_id(self, eid: str | None) -> int | None:
        if eid is None:
            return None
        m = self.orders.get(eid)
        return m["id"] if m else None

    def engine_ids(self) -> dict[int, str]:
        return {o["id"]: code for code, o in self.orders.items()}


def evaluation_view(e: dict) -> dict:
    return {
        "pour_count": e["pour_count"],
        "total_metal_kg": g_to_kg(e["total_metal_g"]),
        "total_remainder_kg": g_to_kg(e["total_remainder_g"]),
        "remainder_rate": e["remainder_rate"],
        "unassigned_kg": g_to_kg(e["unassigned_g"]),
        "late_order_count": e["late_order_count"],
        "total_late_days": e["total_late_days"],
        "max_late_days": e["max_late_days"],
        "objective": dict(e["objective"]),
        "remelt_amount_yen": e["money"]["remelt_amount_yen"],
        "loss_amount_yen": e["money"]["loss_amount_yen"],
    }


def violation_view(v: dict, m: Masters) -> dict:
    return {
        "code": v["code"],
        "message": violation_message(v),
        "date": v.get("date"),
        "pour_index": v.get("pour_index"),
        "lot_no": v.get("lot_id"),
        "order_id": m.db_order_id(v.get("order_id")),
        "total_kg": g_to_kg(v.get("total_g")),
    }


VIOLATION_MESSAGES = {
    "LOT_OUT_OF_RANGE": "湯入れ {lot}({date})の合計が {kg}kg で、下限〜上限の範囲を外れています",
    "DAY_NOT_AVAILABLE": "{date} は湯入れに使えない日です(湯入れ {lot})",
    "POUR_SLOT_FULL": "{date} の {idx} 回目は、その日の湯入れ回数を超えています(湯入れ {lot})",
    "DUPLICATE_SLOT": "{date} の {idx} 回目に湯入れが重なっています",
    "QUANTITY_MISMATCH": "受注 {order} の個数が受注数量と合いません",
    "UNKNOWN_ORDER": "受注 {order} は計画の受注にありません",
    "FIXED_POUR_CHANGED": "固定した湯入れ {lot}({date} の {idx} 回目)が動いたか、中身が変わっています",
    "FIXED_ITEM_CHANGED": "確定した部品(受注 {order})が、湯入れ {lot}({date} の {idx} 回目)から動いたか、個数が変わっています",
}


def violation_message(v: dict) -> str:
    """画面にそのまま出せる日本語(エンジンの message は開発者向けのため、code から作る)。"""
    tmpl = VIOLATION_MESSAGES.get(v["code"])
    if tmpl is None:
        return v.get("message", "")
    kg = g_to_kg(v.get("total_g"))
    return tmpl.format(lot=v.get("lot_id") or "-", date=v.get("date") or "-", idx=v.get("pour_index") or "-",
                       kg=f"{kg:g}" if kg is not None else "-", order=v.get("order_id") or "-")


def plan_view(ps: PlanState, result: dict | None = None, version: int | None = None, *,
              locked: set[str] | None = None, confirmed: set[tuple[str, str]] | None = None,
              horizon_until: date | None = None) -> dict:
    """horizon_until: 今日を基準に再計算したら直近として固定する最後の日(replan_horizon_until の元)。"""
    run = ps.run
    result = result if result is not None else ps.result()
    locked = ps.locked() if locked is None else locked
    confirmed = ps.confirmed() if confirmed is None else confirmed
    confirmed_qty: dict[str, int] = {}
    initial_locks = set(run.get("locked_lot_nos") or [])
    req = run["engine_request"]
    m = Masters(run)
    pours = []
    for s in result["schedule"]:
        late = {li["order_id"]: li["late_days"] for li in s["late_items"]}
        items = []
        lot_no = s["lot"]["lot_id"]
        for it in s["lot"]["items"]:
            o = m.order(it["order_id"])
            is_confirmed = (lot_no, it["order_id"]) in confirmed
            if is_confirmed:
                confirmed_qty[it["order_id"]] = confirmed_qty.get(it["order_id"], 0) + it["quantity"]
            items.append({**{k: o[k] for k in ("order_id", "order_code", "part_code", "part_name")},
                          "quantity": it["quantity"], "weight_kg": g_to_kg(it["weight_g"]),
                          "due_date": o["due_date"], "late_days": late.get(it["order_id"], 0),
                          "confirmed": is_confirmed})
        fixed = bool(s.get("fixed", False))
        pours.append({"date": s["date"], "pour_index": s["pour_index"], "lot_no": lot_no,
                      "total_kg": g_to_kg(s["lot"]["total_g"]), "remainder_kg": g_to_kg(s["lot"]["remainder_g"]),
                      "remainder_rate": s["remainder_rate"], "items": items, "money": dict(s["money"]),
                      "locked": lot_no in locked, "fixed": fixed,
                      "fixed_reason": ("LOCKED" if lot_no in initial_locks else "HORIZON") if fixed else None})
    pours.sort(key=lambda p: (p["date"], p["pour_index"], p["lot_no"]))
    unassigned = []
    for u in result["unassigned"]:
        o = m.order(u["order_id"])
        unassigned.append({**{k: o[k] for k in ("order_id", "order_code", "part_code", "part_name")},
                           "quantity": u["quantity"], "weight_kg": g_to_kg(u["weight_g"]), "reason": u["reason"]})
    orders = []
    for o in result["orders"]:
        info = m.order(o["order_id"])
        orders.append({"order_id": info["order_id"], "order_code": info["order_code"], "due_date": o["due_date"],
                       "quantity": o["quantity"], "scheduled_quantity": o["scheduled_quantity"],
                       "unassigned_quantity": o["unassigned_quantity"], "completion_date": o["completion_date"],
                       "late_days": o["late_days"], "confirmed_quantity": confirmed_qty.get(o["order_id"], 0)})
    d = result["difference"]
    cons = req["constraints"]
    if horizon_until is not None and not (run["period_from"] <= horizon_until):
        horizon_until = None
    return {
        "id": run["id"],
        "created_at": run["created_at"],
        "period_from": run["period_from"],
        "period_to": run["period_to"],
        "state": ps.state,
        "version": ps.version if version is None else version,
        "engine_version": result["engine"]["version"],
        "settings": {"pour_capacity_kg": g_to_kg(cons["pour_capacity_g"]), "min_fill_kg": g_to_kg(cons["min_fill_g"]),
                     "unit_price_yen_per_kg": req["pricing"]["unit_price_yen_per_kg"],
                     "remelt_loss_rate": req["pricing"]["remelt_loss_rate"]},
        "pours": pours,
        "unassigned": unassigned,
        "orders": orders,
        "evaluation": evaluation_view(result["evaluation"]),
        "baseline_evaluation": evaluation_view(result["baseline"]["evaluation"]),
        "difference": {"objective_total": d["objective_total"], "remainder_kg": g_to_kg(d["total_remainder_g"]),
                       "remelt_amount_yen": d["remelt_amount_yen"], "loss_amount_yen": d["loss_amount_yen"]},
        "violations": [violation_view(v, m) for v in result.get("violations", [])],
        "confirmed_at": ps.confirmation["confirmed_at"] if ps.confirmation else None,
        "confirmed_item_count": len(confirmed),
        "base_plan_id": run.get("base_plan_run_id"),
        "fixed_until": run.get("fixed_until"),
        "replan_horizon_until": horizon_until,
    }


def summary_view(ps: PlanState) -> dict:
    e = ps.result()["evaluation"]
    return {"id": ps.run["id"], "created_at": ps.run["created_at"], "period_from": ps.run["period_from"],
            "period_to": ps.run["period_to"], "state": ps.state, "pour_count": e["pour_count"],
            "unassigned_kg": g_to_kg(e["unassigned_g"]), "late_order_count": e["late_order_count"],
            "remainder_rate": e["remainder_rate"], "adjustment_count": len(ps.adjustments),
            "confirmed_item_count": len(ps.confirmed())}


# ===== 計画の作成 =====
def parse_create(body) -> dict:
    v = Validator(body, required=["period_from", "period_to"], allowed=["period_from", "period_to", "order_ids", "note"])
    start = v.date_("period_from")
    end = v.date_("period_to")
    ids = v.int_list("order_ids", nullable=True)
    note = v.string("note", min_len=0, max_len=2000, nullable=True)
    if start and end:
        if end < start:
            v.add("period_to", "period_from 以降の日付を指定してください")
        elif (end - start).days + 1 > MAX_PERIOD_DAYS:
            v.add("period_to", f"計画の期間は {MAX_PERIOD_DAYS} 日以内で指定してください")
    if ids is not None and len(ids) == 0:
        v.add("order_ids", "受注を1つ以上指定してください")
    v.done()
    return {"start": start, "end": end, "order_ids": ids, "note": note}


def build_request(conn, inp: dict, cfg, request_id: str, *, extra_codes: set[str] | None = None,
                  poured: dict[str, int] | None = None,
                  fixed_pours: list[dict] | None = None) -> tuple[dict, dict, dict, dict]:
    """DB から読み、エンジンの PlanRequest と記録用の写しを作る。戻り値: (request, snapshot, plant, pricing)。

    再計算のとき: extra_codes = 固定の湯入れに入っている受注(closed でも入れる)、poured = 受注コード → 湯入れ済みの個数
    (受注数量から引いて渡す。0 になった受注は入れない)、fixed_pours = エンジンの fixed_pours。"""
    plant = plant_settings_row(conn)
    pricing = pricing_row(conn)
    sql = ("SELECT o.id, o.code, o.quantity, o.due_date, o.status, p.id AS part_db_id, p.code AS part_code, "
           "p.name AS part_name, p.weight_kg FROM orders o JOIN parts p ON p.id = o.part_id ")
    if extra_codes is not None:
        rows = conn.execute(sql + "WHERE o.status = 'open' OR o.code = ANY(%s) ORDER BY o.code",
                            (sorted(extra_codes),)).fetchall()
        missing = extra_codes - {r["code"] for r in rows}
        if missing:
            raise invalid("base_plan", f"固定する湯入れの受注が見つかりません({'、'.join(sorted(missing))})")
        poured = poured or {}
        rows = [{**r, "quantity": r["quantity"] - poured.get(r["code"], 0)} for r in rows]
        rows = [r for r in rows if r["quantity"] > 0]
    elif inp["order_ids"] is None:
        rows = conn.execute(sql + "WHERE o.status = 'open' ORDER BY o.code").fetchall()
    else:
        rows = conn.execute(sql + "WHERE o.id = ANY(%s) ORDER BY o.code", (inp["order_ids"],)).fetchall()
        missing = set(inp["order_ids"]) - {r["id"] for r in rows}
        if missing:
            raise invalid("order_ids", f"見つからない受注があります(ID: {', '.join(map(str, sorted(missing)))})")
    if not rows:
        raise invalid("order_ids", "計画に入れる受注がありません")
    if len(rows) > MAX_ORDERS:
        raise invalid("order_ids", f"一度に計画できる受注は {MAX_ORDERS} 行までです(今は {len(rows)} 行)")
    cap_g = kg_to_g(plant["pour_capacity_kg"])
    heavy = sorted({r["part_code"] for r in rows if kg_to_g(r["weight_kg"]) > cap_g})
    if heavy:
        raise invalid("order_ids", f"湯入れ1回の量より重い部品があります({'、'.join(heavy)})")

    start, end = inp["start"], inp["end"]
    earliest = min([start] + [r["due_date"] for r in rows])
    cal = CalendarData.load(conn, earliest, end, plant["default_pours_per_day"])
    parts: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["part_code"]):
        parts.setdefault(r["part_code"], {"part_id": r["part_code"], "name": r["part_name"],
                                          "weight_g": kg_to_g(r["weight_kg"])})
    request = {
        "contract_version": ENGINE_CONTRACT_VERSION,
        "request_id": request_id,
        "constraints": {"pour_capacity_g": cap_g,
                        "min_fill_g": min_fill_g(plant["pour_capacity_kg"], plant["remainder_tolerance_rate"]),
                        "default_pours_per_day": plant["default_pours_per_day"]},
        "parts": list(parts.values()),
        "orders": [{"order_id": r["code"], "part_id": r["part_code"], "quantity": r["quantity"],
                    "due_date": r["due_date"].isoformat()} for r in rows],
        "available_days": cal.available_days(start, end),
        "working_days": cal.working_days(earliest, end),
        "pricing": {"unit_price_yen_per_kg": json_number(pricing["unit_price_yen_per_kg"]),
                    "remelt_loss_rate": json_number(pricing["remelt_loss_rate"])},
        "settings": {"weights": dict(cfg.weights), "random_seed": cfg.random_seed,
                     "max_iterations": cfg.max_iterations},
    }
    if fixed_pours is not None:
        request["fixed_pours"] = fixed_pours
    snapshot = {**cal.snapshot(),
                "masters": {"orders": [{"id": r["id"], "code": r["code"], "part_id": r["part_db_id"],
                                        "part_code": r["part_code"], "part_name": r["part_name"]} for r in rows]}}
    return request, snapshot, plant, pricing


def new_request_id() -> str:
    return f"plan-{datetime.now():%Y%m%d%H%M%S}-{secrets.token_hex(3)}"


def create_plan(db, engine: Engine, cfg, body) -> dict:
    inp = parse_create(body)
    request_id = new_request_id()
    with db.tx(isolation="REPEATABLE READ") as conn:
        request, snapshot, plant, pricing = build_request(conn, inp, cfg, request_id)
    return _run_and_record(db, engine, request, snapshot, plant, pricing, inp)


def _run_and_record(db, engine: Engine, request: dict, snapshot: dict, plant: dict, pricing: dict, inp: dict,
                    replan: dict | None = None) -> dict:
    """エンジンで計画を作り、結果(失敗も)を plan_runs に記録してから返す。"""
    request_id = request["request_id"]
    if not request["available_days"]:
        raise invalid("period_to", "期間内に湯入れできる日がありません。カレンダーを確かめてください")
    run = engine.run("plan", request)
    ok = run.ok and run.output.get("request_id") == request_id
    replan = replan or {}
    try:
        with db.tx() as conn:
            row = conn.execute(
                "INSERT INTO plan_runs (request_id, period_from, period_to, status, app_version, engine_version, "
                "contract_version, plant_settings_id, pricing_settings_id, engine_request, calendar_snapshot, "
                "engine_response, elapsed_ms, note, base_plan_run_id, as_of, fixed_until, locked_lot_nos, confirmed_items) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (request_id, inp["start"], inp["end"], "succeeded" if ok else "failed", __version__,
                 (run.output or {}).get("engine", {}).get("version") if ok else engine.version(),
                 ENGINE_CONTRACT_VERSION, plant["id"], pricing["id"], Jsonb(request), Jsonb(snapshot),
                 Jsonb(run.output if ok else run.failure_response()), run.elapsed_ms, inp["note"],
                 replan.get("base_plan_id"), replan.get("as_of"), replan.get("fixed_until"),
                 sorted(replan.get("locked", [])), Jsonb(replan.get("confirmed", [])))).fetchone()
    except psycopg.Error:
        raise ApiError(500, "RECORDING_FAILED", "計画の記録に失敗したため、計画を出せませんでした。もう一度試してください") from None
    if not ok:
        if run.exit_code == 0:      # 成功の終了コードなのに形が合わない
            raise ApiError(500, "ENGINE_FAILED", "計算エンジンの出力を読めませんでした",
                           engine_error=None)
        raise run.to_api_error()
    with db.tx() as conn:
        return plan_view(load_state(conn, row["id"]), horizon_until=horizon_until(conn))


def list_plans(conn, *, limit: int, offset: int) -> dict:
    total = conn.execute("SELECT count(*) AS n FROM plan_runs WHERE status = 'succeeded'").fetchone()["n"]
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM plan_runs WHERE status = 'succeeded' ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset))]
    return {"items": [summary_view(load_state(conn, i)) for i in ids], "total": total, "limit": limit, "offset": offset}


def get_plan(conn, plan_id: int) -> dict:
    return plan_view(load_state(conn, plan_id), horizon_until=horizon_until(conn))


# ===== 急な注文の再計算(オーナー決定 2026-12-06) =====
def today(conn) -> date:
    """今日(DB の接続のタイムゾーン = PPOS_TIMEZONE の暦日)。"""
    return conn.execute("SELECT current_date AS d").fetchone()["d"]


def horizon_end(conn, as_of: date, n: int, default_ppd: int) -> date | None:
    """as_of から数えて n 番目の稼働日(湯入れできる日)。n = 0 なら None(直近の固定なし)。"""
    if n <= 0:
        return None
    cal = CalendarData.load(conn, as_of, as_of + timedelta(days=366), default_ppd)
    count = 0
    for d in days_between(as_of, as_of + timedelta(days=366)):
        if cal.status(d).is_available:
            count += 1
            if count == n:
                return d
    return None


def horizon_until(conn) -> date | None:
    """今日を基準に、既定の固定稼働日数で再計算したら直近として固定する最後の日(画面の目安)。"""
    plant = plant_settings_row(conn)
    return horizon_end(conn, today(conn), plant["fixed_working_days"], plant["default_pours_per_day"])


def parse_replan(body) -> dict:
    body = {} if body is None else body
    v = Validator(body, allowed=["horizon_working_days", "as_of", "period_to", "note"])
    n = v.integer("horizon_working_days", minimum=0, maximum=10)
    as_of = v.date_("as_of")
    end = v.date_("period_to")
    note = v.string("note", min_len=0, max_len=2000, nullable=True)
    v.done()
    return {"horizon": n, "as_of": as_of, "end": end, "note": note}


def replan(db, engine: Engine, cfg, plan_id: int, body) -> dict:
    """急な注文が入ったときの再計算。元の計画(下書き・確定済みのどちらでも)の湯入れのうち、
    as_of から直近 N 稼働日にあるものと鍵の付いたものを固定し、残りを今の受注(status=open)で組み直す。
    受注・部品ごとに確定した部品(0005)は、まるごと固定しない湯入れでも日・回・個数を変えずに残し、
    その湯入れの残りの重さをエンジンが他の受注で埋め直す(エンジン契約 0.4.0 の refill)。
    as_of より前の元の湯入れは、元の計画が確定済みなら「済み」として受注数量から引く(下書きなら、確定した部品だけ引く)。
    新しい計画(下書き、版 0)を記録して返す。元の計画は変えない。"""
    p = parse_replan(body)
    request_id = new_request_id()
    with db.tx(isolation="REPEATABLE READ") as conn:
        base = load_state(conn, plan_id)
        plant = plant_settings_row(conn)
        as_of = p["as_of"] or today(conn)
        n = plant["fixed_working_days"] if p["horizon"] is None else p["horizon"]
        end = p["end"] or base.run["period_to"]
        if end < as_of:
            raise invalid("period_to", f"{as_of.isoformat()} 以降の日付を指定してください")
        if (end - as_of).days + 1 > MAX_PERIOD_DAYS:
            raise invalid("period_to", f"計画の期間は {MAX_PERIOD_DAYS} 日以内で指定してください")
        result = base.result()
        locks = base.locked()
        confirmed = base.confirmed()
        base_replan = base.run["calendar_snapshot"].get("replan") or {}
        poured: dict[str, int] = dict(base_replan.get("poured") or {})
        for s in result["schedule"]:
            if s["date"] < as_of.isoformat():
                for it in s["lot"]["items"]:
                    if base.confirmation or (s["lot"]["lot_id"], it["order_id"]) in confirmed:
                        poured[it["order_id"]] = poured.get(it["order_id"], 0) + it["quantity"]
        until = horizon_end(conn, as_of, n, plant["default_pours_per_day"])
        fixed = [s for s in result["schedule"] if s["date"] >= as_of.isoformat() and (
            (until is not None and s["date"] <= until.isoformat()) or s["lot"]["lot_id"] in locks)]
        late = [s["lot"]["lot_id"] for s in fixed if s["date"] > end.isoformat()]
        if late:
            raise invalid("period_to", f"鍵の付いた湯入れ({'、'.join(late)})が期間の外にあります。期間を延ばすか鍵を外してください")
        fixed_lots = {s["lot"]["lot_id"] for s in fixed}
        # 確定した部品がある、まるごと固定しない湯入れ: 確定した部品だけを渡し、残りはエンジンが埋め直す(refill)
        refill = [s for s in result["schedule"] if s["date"] >= as_of.isoformat() and s["lot"]["lot_id"] not in fixed_lots
                  and any((s["lot"]["lot_id"], it["order_id"]) in confirmed for it in s["lot"]["items"])]
        late = [s["lot"]["lot_id"] for s in refill if s["date"] > end.isoformat()]
        if late:
            raise invalid("period_to", f"確定した部品のある湯入れ({'、'.join(late)})が期間の外にあります。"
                                       "期間を延ばすか確定を外してください")
        fixed_pours = []
        for s in result["schedule"]:
            lot = s["lot"]["lot_id"]
            if lot in fixed_lots:
                items = s["lot"]["items"]
            elif s in refill:
                items = [it for it in s["lot"]["items"] if (lot, it["order_id"]) in confirmed]
            else:
                continue
            fp = {"date": s["date"], "pour_index": s["pour_index"], "lot_id": lot,
                  "items": [{"order_id": it["order_id"], "quantity": it["quantity"]} for it in items]}
            if lot not in fixed_lots:
                fp["refill"] = True
            fixed_pours.append(fp)
        carried = sorted((fp["lot_id"], it["order_id"]) for fp in fixed_pours for it in fp["items"]
                         if (fp["lot_id"], it["order_id"]) in confirmed)
        need: dict[str, int] = {}
        for fp in fixed_pours:
            for it in fp["items"]:
                need[it["order_id"]] = need.get(it["order_id"], 0) + it["quantity"]
        inp = {"start": as_of, "end": end, "order_ids": None, "note": p["note"]}
        request, snapshot, plant, pricing = build_request(conn, inp, cfg, request_id, extra_codes=set(need),
                                                          poured=poured, fixed_pours=fixed_pours)
        have = {o["order_id"]: o["quantity"] for o in request["orders"]}
        short = sorted(code for code, q in need.items() if have.get(code, 0) < q)
        if short:
            raise invalid("base_plan", f"受注の数量が、固定する湯入れに入っている個数より少なくなっています({'、'.join(short)})")
        snapshot["replan"] = {"base_plan_id": plan_id, "as_of": as_of.isoformat(), "horizon_working_days": n,
                              "poured": {k: v for k, v in sorted(poured.items()) if v}}
    replan_info = {"base_plan_id": plan_id, "as_of": as_of, "fixed_until": until,
                   "locked": [fp["lot_id"] for fp in fixed_pours if fp["lot_id"] in locks],
                   "confirmed": [{"lot_no": lot, "order_id": oid} for lot, oid in carried]}
    return _run_and_record(db, engine, request, snapshot, plant, pricing, inp, replan_info)


# ===== 手直し =====
def adjustment_view(a: dict) -> dict:
    return {"id": a["id"], "plan_id": a["plan_run_id"], "version": a["version"], "kind": a["kind"],
            "detail": a["detail"], "reason": a["reason"], "created_at": a["created_at"]}


def list_adjustments(conn, plan_id: int) -> dict:
    ps = load_state(conn, plan_id)
    return {"items": [adjustment_view(a) for a in ps.adjustments]}


class Adjusted:
    """手直しを当てた結果: PlanResult、手直し後の鍵と確定した部品、記録の detail に足すもの。"""

    def __init__(self, result: dict, locks: set[str], confirmed: set[tuple[str, str]], extra: dict | None = None):
        self.result, self.locks, self.confirmed, self.extra = result, locks, confirmed, extra or {}


def _adjusted_result(ps: PlanState, engine: Engine, inp: dict) -> Adjusted:
    """手直しを当て、エンジンの evaluate で検証・再評価した結果を返す。"""
    if ps.confirmation:
        raise conflict("確定した計画は手直しできません。新しい計画を作ってください")
    if inp["base_version"] is not None and inp["base_version"] != ps.version:
        raise conflict(f"計画が先に変わっています(今は版 {ps.version})。表示を更新してから手直ししてください")
    kind, detail = inp["kind"], inp["detail"]
    if kind == "revert":
        to = detail["to_version"]
        if to >= ps.version:
            raise ApiError(422, "VALIDATION_ERROR", "戻す先には今より前の版を指定してください",
                           fields=[{"field": "revert.to_version", "message": f"0〜{max(ps.version - 1, 0)} で指定してください"}])
        # その版の結果そのもの(同じ入力からは同じ結果: 決定性)
        return Adjusted(ps.result(to), ps.locked(to), ps.confirmed(to))
    current, locks, confirmed = ps.result(), ps.locked(), ps.confirmed()
    if kind in adjust.LOCK_KINDS:
        lot = detail["lot_no"]
        if lot not in {s["lot"]["lot_id"] for s in current["schedule"]}:
            raise ApiError(422, "VALIDATION_ERROR", f"湯入れ {lot} はこの計画にありません",
                           fields=[{"field": f"{kind}.lot_no", "message": f"湯入れ {lot} はこの計画にありません"}])
        if (kind == "lock_pour") == (lot in locks):
            msg = "すでに鍵が付いています" if kind == "lock_pour" else "鍵は付いていません"
            raise ApiError(422, "VALIDATION_ERROR", msg, fields=[{"field": f"{kind}.lot_no", "message": msg}])
        return Adjusted(current, (locks | {lot}) if kind == "lock_pour" else (locks - {lot}), confirmed)  # 湯入れは変えない
    m = Masters(ps.run)
    if kind in adjust.CONFIRM_KINDS:
        targets = adjust.confirm_targets(current, detail, m.engine_ids(), kind)
        if kind == "confirm_items":
            if set(targets) <= confirmed:
                raise adjust.bad(f"{kind}.order_id", "すでに確定しています")
            after = confirmed | set(targets)
        else:
            if not set(targets) & confirmed:
                raise adjust.bad(f"{kind}.order_id", "確定していません")
            after = confirmed - set(targets)
        return Adjusted(current, locks, after, {"items": [{"lot_no": lot, "order_id": oid} for lot, oid in targets]})
    adjust.check_confirmed(current, kind, detail, m.engine_ids(), confirmed)
    schedule = adjust.apply(adjust.schedule_from_result(current), kind, detail,
                            order_ids=m.engine_ids(), new_version=ps.version + 1,
                            unassigned={o["order_id"]: o["unassigned_quantity"] for o in current["orders"]})
    run = engine.run("evaluate", {"contract_version": ENGINE_CONTRACT_VERSION, "request": ps.run["engine_request"],
                                  "schedule": schedule})
    if not run.ok:
        if run.exit_code == 0:
            raise ApiError(500, "ENGINE_FAILED", "計算エンジンの出力を読めませんでした")
        raise run.to_api_error()
    out = run.output
    return Adjusted(out, locks & {s["lot"]["lot_id"] for s in out["schedule"]}, confirmed & present_items(out))


def preview_adjustment(db, engine: Engine, plan_id: int, body) -> dict:
    inp = adjust.parse_input(body)
    with db.tx() as conn:
        ps = load_state(conn, plan_id)
        hz = horizon_until(conn)
    a = _adjusted_result(ps, engine, inp)
    return plan_view(ps, a.result, locked=a.locks, confirmed=a.confirmed, horizon_until=hz)


def create_adjustment(db, engine: Engine, plan_id: int, body) -> dict:
    inp = adjust.parse_input(body)
    try:
        with db.tx() as conn:
            ps = load_state(conn, plan_id, lock=True)
            adj = _adjusted_result(ps, engine, inp)
            result = adj.result
            new_version = ps.version + 1
            detail = {k: v for k, v in inp["detail"].items()}
            detail.update(adj.extra)
            if inp["base_version"] is not None:
                detail["base_version"] = inp["base_version"]
            a = conn.execute(
                "INSERT INTO plan_adjustments (plan_run_id, version, kind, detail, reason, result, violation_count) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (plan_id, new_version, inp["kind"], Jsonb(detail), inp["reason"], Jsonb(result),
                 len(result.get("violations", [])))).fetchone()
            ps.adjustments.append(a)
            return plan_view(ps, horizon_until=horizon_until(conn))
    except psycopg.errors.UniqueViolation:
        raise conflict("計画が先に変わっています。表示を更新してから手直ししてください") from None
    except psycopg.Error:
        raise ApiError(500, "RECORDING_FAILED", "手直しの記録に失敗したため、手直しを取り消しました。もう一度試してください") from None


# ===== 確定 =====
def confirm_plan(db, plan_id: int, body) -> dict:
    body = {} if body is None else body
    v = Validator(body, allowed=["note"])
    note = v.string("note", min_len=0, max_len=2000, nullable=True)
    v.done()
    try:
        with db.tx() as conn:
            ps = load_state(conn, plan_id, lock=True)
            if ps.confirmation:
                raise conflict("この計画はすでに確定しています")
            result = ps.result()
            if result.get("violations"):
                raise conflict(f"直していない箇所が {len(result['violations'])} 件あるため確定できません",
                               code="PLAN_HAS_VIOLATIONS")
            conf = conn.execute(
                "INSERT INTO plan_confirmations (plan_run_id, version, result, note) VALUES (%s, %s, %s, %s) RETURNING *",
                (plan_id, ps.version, Jsonb(result), note)).fetchone()
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO confirmed_pours (plan_confirmation_id, day, pour_index, lot_no, total_kg, remainder_kg, "
                    "has_late) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    [(conf["id"], s["date"], s["pour_index"], s["lot"]["lot_id"],
                      Decimal(s["lot"]["total_g"]) / 1000, Decimal(s["lot"]["remainder_g"]) / 1000,
                      bool(s["late_items"])) for s in result["schedule"]])
            ps.confirmation = conf
            return plan_view(ps, horizon_until=horizon_until(conn))
    except ApiError:
        raise
    except psycopg.Error:
        raise ApiError(500, "RECORDING_FAILED", "確定の記録に失敗したため、確定していません。もう一度試してください") from None


# ===== メモ =====
def add_note(conn, plan_id: int, body) -> dict:
    if conn.execute("SELECT 1 FROM plan_runs WHERE id = %s", (plan_id,)).fetchone() is None:
        raise not_found("計画")
    v = Validator(body, required=["body"], allowed=["body"])
    text = v.string("body", max_len=2000)
    v.done()
    r = conn.execute("INSERT INTO plan_notes (plan_run_id, body) VALUES (%s, %s) RETURNING *", (plan_id, text)).fetchone()
    return {"id": r["id"], "plan_id": r["plan_run_id"], "body": r["body"], "created_at": r["created_at"]}


# ===== カレンダーに出す湯入れ =====
def calendar_pours(conn, start: date, end: date, plan_id: int | None) -> dict[date, list[dict]]:
    """plan_id を指定したらその計画(最新の版)の湯入れ。省略したら確定した湯入れ。
    確定した計画の期間が重なる日は、その日を期間に含む確定計画のうち最後に確定したものだけを出す
    (再計算した計画を確定すると、as_of 以降は新しい計画に置き換わる)。"""
    out: dict[date, list[dict]] = {}
    if plan_id is not None:
        ps = load_state(conn, plan_id)
        _add_plan_pours(out, ps, start, end, lambda d: True)
    else:
        rows = conn.execute(
            "SELECT DISTINCT ON (d.day) d.day::date AS day, c.plan_run_id FROM generate_series(%s::date, %s::date, "
            "interval '1 day') AS d(day) JOIN plan_runs r ON d.day BETWEEN r.period_from AND r.period_to "
            "JOIN plan_confirmations c ON c.plan_run_id = r.id ORDER BY d.day, c.confirmed_at DESC, c.id DESC",
            (start, end)).fetchall()
        winners: dict[int, set[date]] = {}
        for r in rows:
            winners.setdefault(r["plan_run_id"], set()).add(r["day"])
        for pid, days in sorted(winners.items()):
            _add_plan_pours(out, load_state(conn, pid), start, end, days.__contains__)
    for pours in out.values():
        pours.sort(key=lambda p: (p["pour_index"], p["plan_id"], p["lot_no"]))
    return out


def _add_plan_pours(out: dict, ps: PlanState, start: date, end: date, keep) -> None:
    result = ps.confirmation["result"] if ps.confirmation else ps.result()
    locks = ps.locked(ps.confirmation["version"]) if ps.confirmation else ps.locked()
    bad_lots = {v.get("lot_id") for v in result.get("violations", []) if v.get("lot_id")}
    bad_slots = {(v.get("date"), v.get("pour_index")) for v in result.get("violations", []) if v.get("date")}
    for s in result["schedule"]:
        d = date.fromisoformat(s["date"])
        if not start <= d <= end or not keep(d):
            continue
        lot = s["lot"]
        out.setdefault(d, []).append({
            "plan_id": ps.run["id"], "plan_state": ps.state, "pour_index": s["pour_index"], "lot_no": lot["lot_id"],
            "total_kg": g_to_kg(lot["total_g"]), "has_late": bool(s["late_items"]),
            "has_violation": lot["lot_id"] in bad_lots or (s["date"], s["pour_index"]) in bad_slots
            or (s["date"], None) in bad_slots,
            "locked": lot["lot_id"] in locks, "fixed": bool(s.get("fixed", False))})
