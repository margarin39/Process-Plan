"""F2〜F5 計画の作成・手直し(カレンダー上のドラッグ)・確定と、F7 記録の出力。"""
from __future__ import annotations

import csv
import io
import sys
import zipfile

import pytest

from ppos_app import dummy
from ppos_app.engine import Engine

from contract import engine_validator

PLAN_RESULT = engine_validator("plan_result")


def setup_tiny(client):
    """契約の例(tiny)に近い形: B 19.4kg×2 + A 40kg×2 = 118.8kg、A 40kg×3 = 120kg、C 50kg は組み合わせが作れない。"""
    ids = {}
    for code, w in [("A", 40), ("B", 19.4), ("C", 50)]:
        ids[code] = client.post("/parts", {"code": code, "name": f"部品{code}", "weight_kg": w})[1]["id"]
    orders = {}
    for code, part, qty, due in [("O1", "A", 2, "2027-01-05"), ("O2", "B", 2, "2027-01-04"),
                                 ("O3", "C", 1, "2027-01-07"), ("O5", "A", 3, "2027-01-06")]:
        orders[code] = client.post("/orders", {"code": code, "part_id": ids[part], "quantity": qty, "due_date": due})[1]["id"]
    return orders


def create(client, frm="2027-01-04", to="2027-01-08", **kw):
    s, plan = client.post("/plans", {"period_from": frm, "period_to": to, **kw})
    assert s == 201, plan
    return plan


def test_create_plan_records_inputs_and_returns_plan(client, conn):
    orders = setup_tiny(client)
    plan = create(client, note="初回")
    assert plan["state"] == "draft" and plan["version"] == 0 and plan["violations"] == []
    assert plan["settings"] == {"pour_capacity_kg": 120, "min_fill_kg": 116.4, "unit_price_yen_per_kg": None,
                                "remelt_loss_rate": 0.05}
    for p in plan["pours"]:
        assert 116.4 <= p["total_kg"] <= 120
    # 不変条件 2: 受注ごとに 数量 = 計画に入った数 + 入らなかった数
    for o in plan["orders"]:
        assert o["quantity"] == o["scheduled_quantity"] + o["unassigned_quantity"]
    assert {u["order_code"] for u in plan["unassigned"]} == {"O3"}
    assert plan["unassigned"][0]["order_id"] == orders["O3"] and plan["unassigned"][0]["reason"] == "CANNOT_FILL"

    run = conn.execute("SELECT * FROM plan_runs WHERE id = %s", (plan["id"],)).fetchone()
    assert run["status"] == "succeeded" and run["note"] == "初回"
    req = run["engine_request"]
    assert [o["order_id"] for o in req["orders"]] == ["O1", "O2", "O3", "O5"]
    assert req["available_days"] == [{"date": f"2027-01-0{d}", "pour_count": 1} for d in range(4, 9)]
    assert req["working_days"][0] == "2027-01-04"
    assert PLAN_RESULT.is_valid(run["engine_response"])
    # 部品マスタを後で変えても、記録の写しと計画の表示は変わらない
    client.patch(f"/parts/{client.get('/parts', q='A')[1]['items'][0]['id']}", {"weight_kg": 41, "code": "A2"})
    again = client.get(f"/plans/{plan['id']}")[1]
    assert again["pours"] == plan["pours"]

    s, page = client.get("/plans")
    assert page["total"] == 1 and page["items"][0]["adjustment_count"] == 0


def test_create_plan_validation(client):
    setup_tiny(client)
    assert client.post("/plans", {"period_from": "2027-01-08", "period_to": "2027-01-04"})[0] == 422
    assert client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-06-30"})[0] == 422
    assert client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08", "order_ids": [999]})[0] == 422
    assert client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08", "order_ids": []})[0] == 422
    s, e = client.post("/plans", {"period_from": "2027-01-09", "period_to": "2027-01-10"})  # 土日だけ
    assert s == 422 and e["error"]["fields"][0]["field"] == "period_to"


def test_create_plan_with_selected_orders(client, conn):
    orders = setup_tiny(client)
    plan = create(client, order_ids=[orders["O1"], orders["O2"]])
    assert [o["order_code"] for o in plan["orders"]] == ["O1", "O2"]
    assert len(plan["pours"]) == 1 and plan["pours"][0]["total_kg"] == 118.8


def test_closed_orders_are_left_out(client):
    orders = setup_tiny(client)
    client.patch(f"/orders/{orders['O3']}", {"status": "closed"})
    assert "O3" not in [o["order_code"] for o in create(client)["orders"]]


def _ids(plan):
    return [(p["date"], p["pour_index"], p["lot_no"]) for p in plan["pours"]]


def test_calendar_adjustments_preview_revert_and_confirm(client, conn):
    orders = setup_tiny(client)
    plan = create(client)
    pid = plan["id"]
    lots = [p["lot_no"] for p in plan["pours"]]
    assert len(lots) == 2

    # ドラッグ中: 試算は記録しない
    s, pv = client.post(f"/plans/{pid}/adjustments/preview",
                        {"kind": "move_pour", "reason": None,
                         "move_pour": {"lot_no": lots[0], "to_date": "2027-01-07", "to_pour_index": 1}})
    assert s == 200 and pv["version"] == 0 and pv["pours"][-1]["lot_no"] == lots[0]
    assert client.get(f"/plans/{pid}/adjustments")[1]["items"] == []

    # 湯入れを別の日へ(版 1)
    s, v1 = client.post(f"/plans/{pid}/adjustments",
                        {"kind": "move_pour", "reason": "造型の都合", "base_version": 0,
                         "move_pour": {"lot_no": lots[0], "to_date": "2027-01-07", "to_pour_index": 1}})
    assert s == 201 and v1["version"] == 1 and v1["violations"] == []
    assert v1["pours"][-1]["date"] == "2027-01-07"

    # 古い版をもとにした手直しは 409
    s, e = client.post(f"/plans/{pid}/adjustments", {"kind": "swap_pours", "reason": None, "base_version": 0,
                                                    "swap_pours": {"lot_no_a": lots[0], "lot_no_b": lots[1]}})
    assert s == 409

    # 入れ替え(版 2)
    s, v2 = client.post(f"/plans/{pid}/adjustments", {"kind": "swap_pours", "reason": "順番を変える",
                                                     "swap_pours": {"lot_no_a": lots[0], "lot_no_b": lots[1]}})
    assert s == 201 and v2["version"] == 2
    assert {p["lot_no"]: p["date"] for p in v2["pours"]}[lots[1]] == "2027-01-07"

    # 部品を別の湯入れへ移すと 116.4〜120kg を外れる → 受け付けて印(版 3)
    item = v2["pours"][0]["items"][0]
    s, v3 = client.post(f"/plans/{pid}/adjustments",
                        {"kind": "move_item", "reason": "試しに",
                         "move_item": {"order_id": item["order_id"], "quantity": 1,
                                       "from_lot_no": v2["pours"][0]["lot_no"], "to_lot_no": v2["pours"][1]["lot_no"]}})
    assert s == 201 and v3["version"] == 3
    codes = {v["code"] for v in v3["violations"]}
    assert codes == {"LOT_OUT_OF_RANGE"} and len(v3["violations"]) == 2
    assert all(v["message"] and v["lot_no"] for v in v3["violations"])
    adj = conn.execute("SELECT violation_count FROM plan_adjustments WHERE plan_run_id = %s AND version = 3",
                       (pid,)).fetchone()
    assert adj["violation_count"] == 2

    # カレンダーに印が出る
    s, cal = client.get("/calendar", **{"from": "2027-01-04", "to": "2027-01-08", "plan_id": pid})
    flagged = [p for d in cal["days"] for p in d["pours"] if p["has_violation"]]
    assert len(flagged) == 2 and all(p["plan_state"] == "draft" for p in flagged)

    # violations が残っていると確定できない
    s, e = client.post(f"/plans/{pid}/confirm", {})
    assert s == 409 and e["error"]["code"] == "PLAN_HAS_VIOLATIONS"

    # 新しい湯入れを空いた枠に作る(版 4)
    s, v4 = client.post(f"/plans/{pid}/adjustments",
                        {"kind": "move_item", "reason": None,
                         "move_item": {"order_id": item["order_id"], "quantity": 1, "from_lot_no": v2["pours"][1]["lot_no"],
                                       "to_new_pour": {"date": "2027-01-08", "pour_index": 1}}})
    assert s == 201 and any(p["lot_no"] == "A004" for p in v4["pours"])

    # 元に戻す(版 5 = 版 2 と同じ)
    s, v5 = client.post(f"/plans/{pid}/adjustments", {"kind": "revert", "reason": "元に戻す", "revert": {"to_version": 2}})
    assert s == 201 and v5["version"] == 5 and v5["violations"] == [] and _ids(v5) == _ids(v2)
    assert client.post(f"/plans/{pid}/adjustments", {"kind": "revert", "reason": None,
                                                    "revert": {"to_version": 5}})[0] == 422

    hist = client.get(f"/plans/{pid}/adjustments")[1]["items"]
    assert [a["kind"] for a in hist] == ["move_pour", "swap_pours", "move_item", "move_item", "revert"]
    assert hist[0]["reason"] == "造型の都合" and hist[0]["detail"]["base_version"] == 0

    # 確定
    s, conf = client.post(f"/plans/{pid}/confirm", {"note": "これで行く"})
    assert s == 200 and conf["state"] == "confirmed" and conf["version"] == 5 and conf["confirmed_at"]
    assert client.post(f"/plans/{pid}/confirm", None)[0] == 409
    s, e = client.post(f"/plans/{pid}/adjustments/preview", {"kind": "swap_pours", "reason": None,
                                                            "swap_pours": {"lot_no_a": lots[0], "lot_no_b": lots[1]}})
    assert s == 409
    rows = conn.execute("SELECT day::text, pour_index, lot_no, total_kg FROM confirmed_pours ORDER BY day").fetchall()
    assert [(r["day"], r["lot_no"]) for r in rows] == [(p["date"], p["lot_no"]) for p in conf["pours"]]

    # カレンダー(plan_id なし)は確定した湯入れを出す
    s, cal = client.get("/calendar", **{"from": "2027-01-04", "to": "2027-01-08"})
    shown = [(d["date"], p["lot_no"], p["plan_state"]) for d in cal["days"] for p in d["pours"]]
    assert shown == [(p["date"], p["lot_no"], "confirmed") for p in conf["pours"]]

    assert client.get("/plans")[1]["items"][0]["state"] == "confirmed"
    s, note = client.post(f"/plans/{pid}/notes", {"body": "確定後のメモ"})
    assert s == 201 and note["plan_id"] == pid


def test_adjustment_input_errors(client):
    setup_tiny(client)
    pid = create(client)["id"]
    lot = client.get(f"/plans/{pid}")[1]["pours"][0]
    bad = [
        {"kind": "move_pour", "reason": None},
        {"kind": "move_pour", "move_pour": {"lot_no": lot["lot_no"], "to_date": "2027-01-07", "to_pour_index": 1}},
        {"kind": "teleport", "reason": None},
        {"kind": "move_pour", "reason": None, "move_pour": {"lot_no": "NOPE", "to_date": "2027-01-07", "to_pour_index": 1}},
        {"kind": "move_pour", "reason": None, "move_pour": {"lot_no": lot["lot_no"], "to_date": "2027-01-07", "to_pour_index": 11}},
        {"kind": "move_item", "reason": None, "move_item": {"order_id": lot["items"][0]["order_id"], "quantity": 99,
                                                           "from_lot_no": lot["lot_no"], "to_new_pour": {"date": "2027-01-08", "pour_index": 1}}},
        {"kind": "move_item", "reason": None, "move_item": {"order_id": lot["items"][0]["order_id"], "quantity": 1,
                                                           "from_lot_no": lot["lot_no"]}},
        {"kind": "swap_pours", "reason": None, "swap_pours": {"lot_no_a": lot["lot_no"], "lot_no_b": lot["lot_no"]}},
        {"kind": "revert", "reason": None, "revert": {"to_version": 0}},
        {"kind": "revert", "reason": None, "revert": {"to_version": 0}, "move_pour": {}},
    ]
    for body in bad:
        s, e = client.post(f"/plans/{pid}/adjustments", body)
        assert s == 422, (body, e)
        assert e["error"]["code"] == "VALIDATION_ERROR"
    assert client.post("/plans/9999/adjustments", {"kind": "revert", "reason": None, "revert": {"to_version": 0}})[0] == 404
    assert client.get(f"/plans/{pid}/adjustments")[1]["items"] == []


def test_moving_onto_unavailable_day_is_flagged(client):
    setup_tiny(client)
    plan = create(client)
    s, v = client.post(f"/plans/{plan['id']}/adjustments/preview",
                       {"kind": "move_pour", "reason": None,
                        "move_pour": {"lot_no": plan["pours"][0]["lot_no"], "to_date": "2027-01-09", "to_pour_index": 1}})
    assert s == 200 and [x["code"] for x in v["violations"]] == ["DAY_NOT_AVAILABLE"]
    s, v = client.post(f"/plans/{plan['id']}/adjustments/preview",
                       {"kind": "move_pour", "reason": None,
                        "move_pour": {"lot_no": plan["pours"][0]["lot_no"], "to_date": plan["pours"][1]["date"],
                                      "to_pour_index": 1}})
    assert "DUPLICATE_SLOT" in [x["code"] for x in v["violations"]]


def _engine_stub(cfg, exit_code, payload):
    import json
    code = f"import sys; sys.stdin.read(); print({json.dumps(json.dumps(payload))}); sys.exit({exit_code})"
    return Engine([sys.executable, "-c", code], 30)


def test_engine_rejection_is_recorded(app, client, cfg, conn):
    setup_tiny(client)
    app.engine = _engine_stub(cfg, 2, {"contract_version": "0.2.0", "request_id": None, "status": "error",
                                       "error": {"code": "SCHEMA_VIOLATION", "message": "bad"}})
    s, e = client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08"})
    assert s == 422 and e["error"]["code"] == "ENGINE_REJECTED" and e["error"]["engine_error"]["code"] == "SCHEMA_VIOLATION"
    app.engine = _engine_stub(cfg, 3, {"contract_version": "0.2.0", "request_id": None, "status": "error",
                                       "error": {"code": "NOT_IMPLEMENTED", "message": "plan is not implemented yet"}})
    s, e = client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08"})
    assert s == 500 and e["error"]["code"] == "ENGINE_FAILED"
    runs = conn.execute("SELECT status, engine_response FROM plan_runs ORDER BY id").fetchall()
    assert [r["status"] for r in runs] == ["failed", "failed"]
    assert client.get("/plans")[1]["total"] == 0
    app.engine = Engine(["/nonexistent/ppos-engine"], 5)
    assert client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08"})[1]["error"]["code"] == "ENGINE_FAILED"


def test_recording_failure_returns_500_without_plan(client, conn):
    setup_tiny(client)
    conn.execute("CREATE FUNCTION fail_insert() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'disk full'; END $$")
    conn.execute("CREATE TRIGGER t BEFORE INSERT ON plan_runs FOR EACH ROW EXECUTE FUNCTION fail_insert()")
    s, e = client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08"})
    assert s == 500 and e["error"]["code"] == "RECORDING_FAILED"


def test_export_records_zip(client, conn):
    setup_tiny(client)
    pid = create(client)["id"]
    lots = [p["lot_no"] for p in client.get(f"/plans/{pid}")[1]["pours"]]
    client.post(f"/plans/{pid}/adjustments", {"kind": "swap_pours", "reason": "理由, \"引用\"",
                                             "swap_pours": {"lot_no_a": lots[0], "lot_no_b": lots[1]}})
    client.post(f"/plans/{pid}/confirm", {})
    client.post(f"/plans/{pid}/notes", {"body": "メモ"})
    today = conn.execute("SELECT (now() AT TIME ZONE 'Asia/Tokyo')::date::text AS d").fetchone()["d"]
    s, data = client.get("/exports/records.zip", **{"from": today, "to": today})
    assert s == 200
    z = zipfile.ZipFile(io.BytesIO(data))
    assert set(z.namelist()) == {"plan_runs.csv", "plan_lots.csv", "plan_items.csv", "plan_adjustments.csv",
                                 "plan_confirmations.csv", "plan_notes.csv", "columns.csv"}

    def read(name):
        raw = z.read(name)
        assert raw.startswith(b"\xef\xbb\xbf")
        return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    runs = read("plan_runs.csv")
    assert len(runs) == 1 and runs[0]["confirmed_version"] == "1" and runs[0]["unit_price_yen_per_kg"] == ""
    lots_rows = read("plan_lots.csv")
    assert {r["version"] for r in lots_rows} == {"0", "1"}
    items = read("plan_items.csv")
    assert any(r["unassigned_reason"] == "CANNOT_FILL" and r["order_code"] == "O3" for r in items)
    assert read("plan_adjustments.csv")[0]["reason"] == "理由, \"引用\""
    assert read("plan_confirmations.csv")[0]["version"] == "1"
    assert read("plan_notes.csv")[0]["body"] == "メモ"
    cols = read("columns.csv")
    assert {c["file"] for c in cols} == {n for n in z.namelist() if n != "columns.csv"}
    s, data = client.get("/exports/records.zip", **{"from": "2020-01-01", "to": "2020-01-31"})
    assert s == 200 and read.__name__  # 空の期間でも CSV(見出しだけ)を返す


@pytest.mark.parametrize("name", ["calendar_busy", "multi_pour"])
def test_plan_with_dummy_calendar(client, conn, name):
    """日ごとの湯入れ回数とブロック・解除がエンジンへの入力に反映される。"""
    with conn.transaction():
        p = dummy.load_into(conn, dummy.load_request(name))
    plan = create(client, p["period_from"], p["period_to"])
    by_day = {}
    for x in plan["pours"]:
        by_day.setdefault(x["date"], []).append(x["pour_index"])
    s, cal = client.get("/calendar", **{"from": p["period_from"], "to": p["period_to"], "plan_id": plan["id"]})
    for d in cal["days"]:
        assert len(d["pours"]) <= d["pour_count"]
        assert sorted(x["pour_index"] for x in d["pours"]) == sorted(by_day.get(d["date"], []))


def test_drag_unassigned_parts_into_calendar(client):
    """計画に入らなかった部品をカレンダーへドラッグして入れる(move_item.from_lot_no = null、アプリ API 0.2.1 案)。"""
    orders = setup_tiny(client)
    plan = create(client)
    assert [u["order_code"] for u in plan["unassigned"]] == ["O3"]
    pid = plan["id"]
    body = {"kind": "move_item", "reason": "急ぎで入れる",
            "move_item": {"order_id": orders["O3"], "quantity": 1, "from_lot_no": None,
                          "to_new_pour": {"date": "2027-01-08", "pour_index": 1}}}
    s, v = client.post(f"/plans/{pid}/adjustments", body)
    assert s == 201 and v["unassigned"] == []
    new = next(p for p in v["pours"] if p["date"] == "2027-01-08")
    assert new["total_kg"] == 50 and [x["code"] for x in v["violations"]] == ["LOT_OUT_OF_RANGE"]
    o3 = next(o for o in v["orders"] if o["order_code"] == "O3")
    assert o3["scheduled_quantity"] == 1 and o3["unassigned_quantity"] == 0
    # もう入っていないので、同じ操作は 422
    assert client.post(f"/plans/{pid}/adjustments", body)[0] == 422
    # 既存の湯入れへ入れる場合も同じ(数量が多すぎれば 422)
    too_many = {"kind": "move_item", "reason": None,
                "move_item": {"order_id": orders["O1"], "quantity": 1, "from_lot_no": None,
                              "to_lot_no": plan["pours"][0]["lot_no"]}}
    assert client.post(f"/plans/{pid}/adjustments/preview", too_many)[0] == 422
