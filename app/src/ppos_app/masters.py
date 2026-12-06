"""F1 部品マスタ・受注、F8 カレンダー・祝日、湯入れ条件・F9 単価の読み書き(ユースケースと入力検証)。"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import psycopg

from .calendar import CalendarData, days_between
from .errors import conflict, invalid, not_found
from .units import dec_to_kg, json_number, min_fill_g
from .validation import CODE_RE, Validator

MAX_CALENDAR_DAYS = 400


# ===== 設定 =====
def plant_settings_row(conn) -> dict:
    return conn.execute("SELECT * FROM plant_settings ORDER BY id DESC LIMIT 1").fetchone()


def pricing_row(conn) -> dict:
    return conn.execute("SELECT * FROM pricing_settings ORDER BY id DESC LIMIT 1").fetchone()


def plant_settings_view(r: dict) -> dict:
    return {
        "pour_capacity_kg": dec_to_kg(r["pour_capacity_kg"]),
        "remainder_tolerance_rate": float(r["remainder_tolerance_rate"]),
        "min_fill_kg": min_fill_g(r["pour_capacity_kg"], r["remainder_tolerance_rate"]) / 1000,
        "default_pours_per_day": r["default_pours_per_day"],
        "fixed_working_days": r["fixed_working_days"],
        "updated_at": r["created_at"],
    }


def pricing_view(r: dict) -> dict:
    return {
        "unit_price_yen_per_kg": json_number(r["unit_price_yen_per_kg"]),
        "remelt_loss_rate": json_number(r["remelt_loss_rate"]),
        "note": r["note"],
        "created_at": r["created_at"],
    }


def get_plant_settings(conn) -> dict:
    return plant_settings_view(plant_settings_row(conn))


def update_plant_settings(conn, body) -> dict:
    v = Validator(body, required=["pour_capacity_kg", "remainder_tolerance_rate", "default_pours_per_day"],
                  allowed=["pour_capacity_kg", "remainder_tolerance_rate", "default_pours_per_day",
                           "fixed_working_days", "note"])
    cap = v.kg("pour_capacity_kg", minimum=Decimal(1), maximum=Decimal(10000))
    rate = v.number("remainder_tolerance_rate", minimum=Decimal(0), maximum=Decimal("0.5"), places=4)
    ppd = v.integer("default_pours_per_day", minimum=1, maximum=10)
    fixed_days = v.integer("fixed_working_days", minimum=0, maximum=10)  # 省略したら今の値のまま
    note = v.string("note", min_len=0, max_len=2000, nullable=True)
    if cap is not None and cap <= 0:
        v.add("pour_capacity_kg", "0 より大きい値を入力してください")
    v.done()
    heavy = conn.execute("SELECT code, weight_kg FROM parts WHERE is_active AND weight_kg > %s ORDER BY code LIMIT 5",
                         (cap,)).fetchall()
    if heavy:
        codes = "、".join(r["code"] for r in heavy)
        raise invalid("pour_capacity_kg", f"湯入れ1回の量より重い部品があります({codes})。先に部品を直してください")
    if fixed_days is None:
        fixed_days = plant_settings_row(conn)["fixed_working_days"]
    r = conn.execute(
        "INSERT INTO plant_settings (pour_capacity_kg, remainder_tolerance_rate, default_pours_per_day, "
        "fixed_working_days, note) VALUES (%s, %s, %s, %s, %s) RETURNING *",
        (cap, rate, ppd, fixed_days, note)).fetchone()
    return plant_settings_view(r)


def get_pricing(conn) -> dict:
    rows = conn.execute("SELECT * FROM pricing_settings ORDER BY id DESC LIMIT 50").fetchall()
    return {"current": pricing_view(rows[0]), "history": [pricing_view(r) for r in rows]}


def update_pricing(conn, body) -> dict:
    v = Validator(body, required=["unit_price_yen_per_kg", "remelt_loss_rate"],
                  allowed=["unit_price_yen_per_kg", "remelt_loss_rate", "note"])
    price = v.number("unit_price_yen_per_kg", minimum=Decimal(0), maximum=Decimal("9999999999"), places=2, nullable=True)
    rate = v.number("remelt_loss_rate", minimum=Decimal(0), maximum=Decimal(1), places=4, nullable=True)
    note = v.string("note", min_len=0, max_len=2000, nullable=True)
    v.done()
    r = conn.execute("INSERT INTO pricing_settings (unit_price_yen_per_kg, remelt_loss_rate, note) "
                     "VALUES (%s, %s, %s) RETURNING *", (price, rate, note)).fetchone()
    return pricing_view(r)


# ===== 部品 =====
def part_view(r: dict) -> dict:
    return {"id": r["id"], "code": r["code"], "name": r["name"], "weight_kg": dec_to_kg(r["weight_kg"]),
            "is_active": r["is_active"], "note": r["note"], "created_at": r["created_at"], "updated_at": r["updated_at"]}


def list_parts(conn, *, limit: int, offset: int, q: str | None, include_inactive: bool) -> dict:
    where, args = [], []
    if not include_inactive:
        where.append("is_active")
    if q:
        where.append("(code ILIKE %s OR name ILIKE %s)")
        pat = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args += [pat, pat]
    w = ("WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT count(*) AS n FROM parts {w}", args).fetchone()["n"]
    rows = conn.execute(f"SELECT * FROM parts {w} ORDER BY code LIMIT %s OFFSET %s", [*args, limit, offset]).fetchall()
    return {"items": [part_view(r) for r in rows], "total": total, "limit": limit, "offset": offset}


def get_part(conn, part_id: int) -> dict:
    r = conn.execute("SELECT * FROM parts WHERE id = %s", (part_id,)).fetchone()
    if r is None:
        raise not_found("部品")
    return part_view(r)


def _check_weight(conn, v: Validator, weight):
    if weight is None:
        return
    cap = plant_settings_row(conn)["pour_capacity_kg"]
    if weight > cap:
        v.add("weight_kg", f"湯入れ1回の量({dec_to_kg(cap):g}kg)以下で入力してください")


def create_part(conn, body) -> dict:
    v = Validator(body, required=["code", "name", "weight_kg"], allowed=["code", "name", "weight_kg", "note"])
    code = v.string("code", max_len=64, pattern=CODE_RE)
    name = v.string("name", max_len=200)
    weight = v.kg("weight_kg", exclusive_min=Decimal(0))
    note = v.string("note", min_len=0, max_len=2000, nullable=True)
    _check_weight(conn, v, weight)
    v.done()
    try:
        with conn.transaction():
            r = conn.execute("INSERT INTO parts (code, name, weight_kg, note) VALUES (%s, %s, %s, %s) RETURNING *",
                             (code, name, weight, note)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise conflict(f"部品コード {code} はすでにあります") from None
    return part_view(r)


def update_part(conn, part_id: int, body) -> dict:
    get_part(conn, part_id)
    v = Validator(body, allowed=["code", "name", "weight_kg", "is_active", "note"], min_props=1)
    sets: dict = {}
    if v.has("code"):
        sets["code"] = v.string("code", max_len=64, pattern=CODE_RE)
    if v.has("name"):
        sets["name"] = v.string("name", max_len=200)
    if v.has("weight_kg"):
        sets["weight_kg"] = v.kg("weight_kg", exclusive_min=Decimal(0))
        _check_weight(conn, v, sets["weight_kg"])
    if v.has("is_active"):
        sets["is_active"] = v.boolean("is_active")
    if v.has("note"):
        sets["note"] = v.string("note", min_len=0, max_len=2000, nullable=True)
    v.done()
    cols = ", ".join(f"{k} = %s" for k in sets)
    try:
        with conn.transaction():
            r = conn.execute(f"UPDATE parts SET {cols} WHERE id = %s RETURNING *", [*sets.values(), part_id]).fetchone()
    except psycopg.errors.UniqueViolation:
        raise conflict(f"部品コード {sets.get('code')} はすでにあります") from None
    return part_view(r)


def delete_part(conn, part_id: int) -> None:
    get_part(conn, part_id)
    used = conn.execute("SELECT 1 FROM orders WHERE part_id = %s LIMIT 1", (part_id,)).fetchone()
    if used:
        conn.execute("UPDATE parts SET is_active = false WHERE id = %s", (part_id,))
    else:
        conn.execute("DELETE FROM parts WHERE id = %s", (part_id,))


# ===== 受注 =====
ORDER_SELECT = ("SELECT o.*, p.code AS part_code, p.name AS part_name FROM orders o JOIN parts p ON p.id = o.part_id")


def order_view(r: dict) -> dict:
    return {"id": r["id"], "code": r["code"], "part_id": r["part_id"], "part_code": r["part_code"],
            "part_name": r["part_name"], "quantity": r["quantity"], "due_date": r["due_date"], "status": r["status"],
            "note": r["note"], "created_at": r["created_at"], "updated_at": r["updated_at"]}


def list_orders(conn, *, limit: int, offset: int, status: str | None, due_from: date | None, due_to: date | None) -> dict:
    where, args = [], []
    if status is not None:
        if status not in ("open", "closed"):
            raise invalid("status", "open か closed で指定してください")
        where.append("o.status = %s")
        args.append(status)
    if due_from:
        where.append("o.due_date >= %s")
        args.append(due_from)
    if due_to:
        where.append("o.due_date <= %s")
        args.append(due_to)
    w = ("WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT count(*) AS n FROM orders o {w}", args).fetchone()["n"]
    rows = conn.execute(f"{ORDER_SELECT} {w} ORDER BY o.due_date, o.code LIMIT %s OFFSET %s",
                        [*args, limit, offset]).fetchall()
    return {"items": [order_view(r) for r in rows], "total": total, "limit": limit, "offset": offset}


def get_order(conn, order_id: int) -> dict:
    r = conn.execute(f"{ORDER_SELECT} WHERE o.id = %s", (order_id,)).fetchone()
    if r is None:
        raise not_found("受注")
    return order_view(r)


def _check_part_ref(conn, v: Validator, part_id):
    if part_id is None:
        return
    r = conn.execute("SELECT is_active FROM parts WHERE id = %s", (part_id,)).fetchone()
    if r is None:
        v.add("part_id", "その部品はありません")
    elif not r["is_active"]:
        v.add("part_id", "その部品は無効になっています")


def create_order(conn, body) -> dict:
    v = Validator(body, required=["code", "part_id", "quantity", "due_date"],
                  allowed=["code", "part_id", "quantity", "due_date", "note"])
    code = v.string("code", max_len=64, pattern=CODE_RE)
    part_id = v.integer("part_id")
    qty = v.integer("quantity", minimum=1, maximum=2147483647)
    due = v.date_("due_date")
    note = v.string("note", min_len=0, max_len=2000, nullable=True)
    _check_part_ref(conn, v, part_id)
    v.done()
    try:
        with conn.transaction():
            r = conn.execute("INSERT INTO orders (code, part_id, quantity, due_date, note) VALUES (%s, %s, %s, %s, %s) "
                             "RETURNING id", (code, part_id, qty, due, note)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise conflict(f"受注コード {code} はすでにあります") from None
    return get_order(conn, r["id"])


def update_order(conn, order_id: int, body) -> dict:
    get_order(conn, order_id)
    v = Validator(body, allowed=["part_id", "quantity", "due_date", "status", "note"], min_props=1)
    sets: dict = {}
    if v.has("part_id"):
        sets["part_id"] = v.integer("part_id")
        _check_part_ref(conn, v, sets["part_id"])
    if v.has("quantity"):
        sets["quantity"] = v.integer("quantity", minimum=1, maximum=2147483647)
    if v.has("due_date"):
        sets["due_date"] = v.date_("due_date")
    if v.has("status"):
        s = v.string("status")
        if s not in (None, "open", "closed"):
            v.add("status", "open か closed で指定してください")
        sets["status"] = s
    if v.has("note"):
        sets["note"] = v.string("note", min_len=0, max_len=2000, nullable=True)
    v.done()
    cols = ", ".join(f"{k} = %s" for k in sets)
    conn.execute(f"UPDATE orders SET {cols} WHERE id = %s", [*sets.values(), order_id])
    return get_order(conn, order_id)


def delete_order(conn, order_id: int) -> None:
    get_order(conn, order_id)
    conn.execute("DELETE FROM orders WHERE id = %s", (order_id,))


# ===== カレンダーと祝日 =====
def check_range(start: date, end: date, max_days: int = MAX_CALENDAR_DAYS) -> None:
    if end < start:
        raise invalid("to", "from 以降の日付を指定してください")
    if (end - start).days + 1 > max_days:
        raise invalid("to", f"期間は {max_days} 日以内で指定してください")


def calendar_day_view(s, pours: list[dict]) -> dict:
    return {
        "date": s.day,
        "weekday": s.day.isoweekday(),
        "holiday_name": s.holiday_name,
        "default_working": s.default_working,
        "override": None if s.override is None else {
            "is_working": s.override["is_working"], "pour_count": s.override["pour_count"],
            "reason": s.override["reason"]},
        "is_available": s.is_available,
        "pour_count": s.pour_count,
        "pours": pours,
    }


def get_calendar_days(conn, start: date, end: date, pours_by_day: dict[date, list[dict]]) -> list[dict]:
    cal = CalendarData.load(conn, start, end, plant_settings_row(conn)["default_pours_per_day"])
    return [calendar_day_view(cal.status(d), pours_by_day.get(d, [])) for d in days_between(start, end)]


def set_calendar_override(conn, day: date, body) -> None:
    v = Validator(body, required=["is_working"], allowed=["is_working", "pour_count", "reason"])
    working = v.boolean("is_working")
    count = v.integer("pour_count", minimum=1, maximum=10, nullable=True)
    reason = v.string("reason", min_len=0, max_len=200, nullable=True)
    if working is False and count is not None:
        v.add("pour_count", "使わない日(is_working=false)には湯入れ回数を指定できません")
    v.done()
    conn.execute(
        "INSERT INTO calendar_overrides (day, is_working, pour_count, reason) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (day) DO UPDATE SET is_working = EXCLUDED.is_working, pour_count = EXCLUDED.pour_count, "
        "reason = EXCLUDED.reason", (day, working, count, reason))


def clear_calendar_override(conn, day: date) -> None:
    conn.execute("DELETE FROM calendar_overrides WHERE day = %s", (day,))


def holiday_view(r: dict) -> dict:
    return {"date": r["day"], "name": r["name"], "is_builtin": r["is_builtin"]}


def list_holidays(conn, year: int) -> dict:
    rows = conn.execute("SELECT * FROM holidays WHERE day BETWEEN %s AND %s ORDER BY day",
                        (date(year, 1, 1), date(year, 12, 31))).fetchall()
    return {"items": [holiday_view(r) for r in rows]}


def upsert_holiday(conn, day: date, body) -> dict:
    v = Validator(body, required=["name"], allowed=["name"])
    name = v.string("name", max_len=100)
    v.done()
    r = conn.execute("INSERT INTO holidays (day, name, is_builtin) VALUES (%s, %s, false) "
                     "ON CONFLICT (day) DO UPDATE SET name = EXCLUDED.name RETURNING *", (day, name)).fetchone()
    return holiday_view(r)


def delete_holiday(conn, day: date) -> None:
    r = conn.execute("DELETE FROM holidays WHERE day = %s RETURNING day", (day,)).fetchone()
    if r is None:
        raise not_found("祝日")


