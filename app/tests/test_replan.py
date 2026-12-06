"""急な注文の再計算(アプリ API 0.3.0、オーナー決定 2026-12-06): 直近の固定稼働日と鍵付きの湯入れだけ固定して組み直す。"""
from __future__ import annotations

from contract import engine_validator

PLAN_REQUEST = engine_validator("plan_request")
PLAN_RESULT = engine_validator("plan_result")


def setup_week(client):
    """月〜金(2027-01-04〜08)に 120kg ちょうどの湯入れが4回できる受注(X1〜X4、A 40kg × 3)。"""
    a = client.post("/parts", {"code": "A", "name": "部品A", "weight_kg": 40})[1]["id"]
    ids = {}
    for i, due in enumerate(["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07"], start=1):
        ids[f"X{i}"] = client.post("/orders", {"code": f"X{i}", "part_id": a, "quantity": 3, "due_date": due})[1]["id"]
    s, plan = client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08"})
    assert s == 201
    return a, ids, plan


def lots_by_date(plan):
    return {p["date"]: p for p in plan["pours"]}


def adjust(client, pid, kind, **detail):
    return client.post(f"/plans/{pid}/adjustments", {"kind": kind, "reason": None, kind: detail})


def test_lock_and_unlock_are_versioned(client):
    _, _, plan = setup_week(client)
    pid = plan["id"]
    d = lots_by_date(plan)
    assert [p["locked"] for p in plan["pours"]] == [False] * 4
    assert all(p["fixed"] is False and p["fixed_reason"] is None for p in plan["pours"])
    assert plan["base_plan_id"] is None and plan["fixed_until"] is None and plan["replan_horizon_until"] is None
    lot = d["2027-01-07"]["lot_no"]
    s, v1 = adjust(client, pid, "lock_pour", lot_no=lot)
    assert s == 201 and v1["version"] == 1 and lots_by_date(v1)["2027-01-07"]["locked"]
    assert v1["pours"] == [p | {"locked": p["lot_no"] == lot} for p in plan["pours"]]
    assert adjust(client, pid, "lock_pour", lot_no=lot)[0] == 422
    assert adjust(client, pid, "unlock_pour", lot_no=d["2027-01-04"]["lot_no"])[0] == 422
    assert adjust(client, pid, "lock_pour", lot_no="NOPE")[0] == 422
    # 動かしても鍵はついていく
    s, v2 = adjust(client, pid, "move_pour", lot_no=lot, to_date="2027-01-08", to_pour_index=1)
    assert s == 201 and lots_by_date(v2)["2027-01-08"]["locked"]
    s, v3 = adjust(client, pid, "unlock_pour", lot_no=lot)
    assert s == 201 and not any(p["locked"] for p in v3["pours"])
    s, v4 = client.post(f"/plans/{pid}/adjustments", {"kind": "revert", "reason": None, "revert": {"to_version": 2}})
    assert s == 201 and lots_by_date(v4)["2027-01-08"]["locked"]
    s, cal = client.get("/calendar", **{"from": "2027-01-04", "to": "2027-01-08", "plan_id": pid})
    assert [p["locked"] for d in cal["days"] for p in d["pours"]] == [False, False, False, True]
    kinds = [a["kind"] for a in client.get(f"/plans/{pid}/adjustments")[1]["items"]]
    assert kinds == ["lock_pour", "move_pour", "unlock_pour", "revert"]
    client.post(f"/plans/{pid}/confirm", {})
    assert adjust(client, pid, "unlock_pour", lot_no=lot)[0] == 409


def test_replan_keeps_horizon_and_locked_pours(client, conn):
    a, ids, plan = setup_week(client)
    pid = plan["id"]
    d = lots_by_date(plan)
    adjust(client, pid, "lock_pour", lot_no=d["2027-01-07"]["lot_no"])
    s, base = client.post(f"/plans/{pid}/confirm", {})
    assert s == 200
    # 急な注文
    client.post("/orders", {"code": "U1", "part_id": a, "quantity": 3, "due_date": "2027-01-05"})
    s, new = client.post(f"/plans/{pid}/replan", {"as_of": "2027-01-05", "note": "急な注文"})
    assert s == 201, new
    assert new["base_plan_id"] == pid and new["state"] == "draft" and new["version"] == 0
    assert new["period_from"] == "2027-01-05" and new["period_to"] == "2027-01-08"
    assert new["fixed_until"] == "2027-01-06"          # 既定 2 稼働日: 1/5, 1/6
    nd = lots_by_date(new)
    for day, reason in [("2027-01-05", "HORIZON"), ("2027-01-06", "HORIZON"), ("2027-01-07", "LOCKED")]:
        p = nd[day]
        assert p["fixed"] and p["fixed_reason"] == reason and p["lot_no"] == d[day]["lot_no"]
        assert p["items"] == d[day]["items"]
    assert nd["2027-01-07"]["locked"] and not nd["2027-01-05"]["locked"]
    assert [i["order_code"] for i in nd["2027-01-08"]["items"]] == ["U1"] and not nd["2027-01-08"]["fixed"]
    # 1/4 の湯入れ(X1)は済み → 受注から外す
    assert "X1" not in [o["order_code"] for o in new["orders"]]
    run = conn.execute("SELECT * FROM plan_runs WHERE id = %s", (new["id"],)).fetchone()
    PLAN_REQUEST.validate(run["engine_request"])
    PLAN_RESULT.validate(run["engine_response"])
    assert [fp["lot_id"] for fp in run["engine_request"]["fixed_pours"]] == [d[x]["lot_no"] for x in
                                                                           ["2027-01-05", "2027-01-06", "2027-01-07"]]
    assert run["base_plan_run_id"] == pid and str(run["as_of"]) == "2027-01-05"
    assert run["calendar_snapshot"]["replan"]["poured"] == {"X1": 3}
    # 元の計画は変わらない
    assert client.get(f"/plans/{pid}")[1] == base | {"replan_horizon_until": None}

    # 固定の湯入れを動かすと確定できない印
    s, v = client.post(f"/plans/{new['id']}/adjustments/preview",
                       {"kind": "swap_pours", "reason": None,
                        "swap_pours": {"lot_no_a": nd["2027-01-05"]["lot_no"], "lot_no_b": nd["2027-01-08"]["lot_no"]}})
    assert s == 200 and "FIXED_POUR_CHANGED" in [x["code"] for x in v["violations"]]

    # 確定すると、1/5 以降は新しい計画に置き換わる
    s, conf = client.post(f"/plans/{new['id']}/confirm", {})
    assert s == 200
    s, cal = client.get("/calendar", **{"from": "2027-01-04", "to": "2027-01-08"})
    shown = {d["date"]: [(p["plan_id"], p["lot_no"], p["fixed"]) for p in d["pours"]] for d in cal["days"]}
    assert shown["2027-01-04"] == [(pid, d["2027-01-04"]["lot_no"], False)]
    assert shown["2027-01-05"] == [(new["id"], d["2027-01-05"]["lot_no"], True)]
    assert shown["2027-01-08"][0][0] == new["id"]

    # 再計算を重ねる: 1/5 の分(X2)も済みになる
    s, again = client.post(f"/plans/{new['id']}/replan", {"as_of": "2027-01-06", "horizon_working_days": 0})
    assert s == 201
    assert {o["order_code"] for o in again["orders"]} == {"X3", "X4", "U1"}
    assert [p["fixed_reason"] for p in again["pours"] if p["fixed"]] == ["LOCKED"]
    assert again["fixed_until"] is None


def test_replan_from_draft_does_not_count_past_pours(client):
    _, _, plan = setup_week(client)
    s, new = client.post(f"/plans/{plan['id']}/replan", {"as_of": "2027-01-05", "horizon_working_days": 1})
    assert s == 201
    assert {o["order_code"]: o["quantity"] for o in new["orders"]} == {"X1": 3, "X2": 3, "X3": 3, "X4": 3}
    assert [p["date"] for p in new["pours"] if p["fixed"]] == ["2027-01-05"]


def test_replan_errors(client):
    a, ids, plan = setup_week(client)
    pid = plan["id"]
    adjust(client, pid, "lock_pour", lot_no=lots_by_date(plan)["2027-01-07"]["lot_no"])
    s, e = client.post(f"/plans/{pid}/replan", {"as_of": "2027-01-05", "period_to": "2027-01-06"})
    assert s == 422 and "鍵" in e["error"]["fields"][0]["message"]
    assert client.post(f"/plans/{pid}/replan", {"as_of": "2027-01-05", "period_to": "2027-01-04"})[0] == 422
    assert client.post(f"/plans/{pid}/replan", {"horizon_working_days": 11})[0] == 422
    assert client.post(f"/plans/{pid}/replan", {"extra": 1})[0] == 422
    assert client.post("/plans/9999/replan", {})[0] == 404
    # 固定の湯入れより受注の数量を減らした
    client.patch(f"/orders/{ids['X2']}", {"quantity": 2})
    s, e = client.post(f"/plans/{pid}/replan", {"as_of": "2027-01-05"})
    assert s == 422 and "X2" in e["error"]["fields"][0]["message"]


def test_fixed_working_days_setting(client):
    s, p = client.get("/settings/plant")
    assert p["fixed_working_days"] == 2
    s, p = client.put("/settings/plant", {"pour_capacity_kg": 120, "remainder_tolerance_rate": 0.03,
                                         "default_pours_per_day": 1, "fixed_working_days": 3})
    assert s == 200 and p["fixed_working_days"] == 3
    s, p = client.put("/settings/plant", {"pour_capacity_kg": 120, "remainder_tolerance_rate": 0.03,
                                         "default_pours_per_day": 1})
    assert p["fixed_working_days"] == 3   # 省略したら今の値のまま
    _, _, plan = setup_week(client)
    s, new = client.post(f"/plans/{plan['id']}/replan", {"as_of": "2027-01-04"})
    assert new["fixed_until"] == "2027-01-06"
