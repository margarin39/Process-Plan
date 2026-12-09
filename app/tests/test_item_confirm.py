"""受注・部品ごとの確定(アプリ API 0.4.0、オーナー要望 2026-12-08)。
確定した部品は手直しで動かせず、再計算では日・回・個数を変えずに残り、その湯入れの残りを他の受注で埋め直す。
計画の中身を前提にするので、代わりのエンジン(tests/fake_engine.py)用。"""
from __future__ import annotations

from contract import engine_validator

PLAN_REQUEST = engine_validator("plan_request")
PLAN_RESULT = engine_validator("plan_result")


def setup_abc(client):
    """1/4 に A・B・C(各 40kg)が1回の湯入れ、1/5 に D(40kg × 3)が1回の湯入れになる計画(2027-01-04〜08)。"""
    ids, parts = {}, {}
    for code in "ABCD":
        parts[code] = client.post("/parts", {"code": code, "name": f"部品{code}", "weight_kg": 40})[1]["id"]
    for code, qty, due in [("OA", 1, "2027-01-04"), ("OB", 1, "2027-01-04"), ("OC", 1, "2027-01-04"),
                           ("OD", 3, "2027-01-05")]:
        ids[code] = client.post("/orders", {"code": code, "part_id": parts[code[1]], "quantity": qty,
                                            "due_date": due})[1]["id"]
    s, plan = client.post("/plans", {"period_from": "2027-01-04", "period_to": "2027-01-08"})
    assert s == 201, plan
    d = {p["date"]: p for p in plan["pours"]}
    assert [i["order_code"] for i in d["2027-01-04"]["items"]] == ["OA", "OB", "OC"]
    assert [i["order_code"] for i in d["2027-01-05"]["items"]] == ["OD"]
    return parts, ids, plan


def adjust(client, pid, kind, **detail):
    return client.post(f"/plans/{pid}/adjustments", {"kind": kind, "reason": None, kind: detail})


def by_date(plan):
    return {p["date"]: p for p in plan["pours"]}


def confirmed_codes(plan):
    return sorted((p["lot_no"], i["order_code"]) for p in plan["pours"] for i in p["items"] if i["confirmed"])


def test_confirm_item_and_order(client):
    _, ids, plan = setup_abc(client)
    pid = plan["id"]
    d = by_date(plan)
    l1, l2 = d["2027-01-04"]["lot_no"], d["2027-01-05"]["lot_no"]
    assert plan["confirmed_item_count"] == 0 and confirmed_codes(plan) == []
    assert all(o["confirmed_quantity"] == 0 for o in plan["orders"])

    # 部品ごと: 1/4 の湯入れの B だけ
    s, v1 = adjust(client, pid, "confirm_items", order_id=ids["OB"], lot_no=l1)
    assert s == 201 and v1["version"] == 1 and v1["state"] == "draft"
    assert confirmed_codes(v1) == [(l1, "OB")] and v1["confirmed_item_count"] == 1
    assert {o["order_code"]: o["confirmed_quantity"] for o in v1["orders"]} == {"OA": 0, "OB": 1, "OC": 0, "OD": 0}
    assert [p | {"items": [i | {"confirmed": False} for i in p["items"]]} for p in v1["pours"]] == plan["pours"]
    assert adjust(client, pid, "confirm_items", order_id=ids["OB"], lot_no=l1)[0] == 422      # もう確定している
    assert adjust(client, pid, "unconfirm_items", order_id=ids["OA"])[0] == 422                # 確定していない
    assert adjust(client, pid, "confirm_items", order_id=ids["OD"], lot_no=l1)[0] == 422       # その湯入れにない
    assert adjust(client, pid, "confirm_items", order_id=ids["OB"], lot_no="NOPE")[0] == 422

    # 確定した部品は動かせない。同じ湯入れのほかの部品は動かせる(範囲外は violations)
    s, err = adjust(client, pid, "move_item", order_id=ids["OB"], quantity=1, from_lot_no=l1, to_lot_no=l2)
    assert s == 422 and "確定" in err["error"]["message"]
    assert adjust(client, pid, "move_pour", lot_no=l1, to_date="2027-01-06", to_pour_index=1)[0] == 422
    assert adjust(client, pid, "swap_pours", lot_no_a=l2, lot_no_b=l1)[0] == 422
    s, v2 = adjust(client, pid, "move_item", order_id=ids["OA"], quantity=1, from_lot_no=l1,
                   to_new_pour={"date": "2027-01-06", "pour_index": 1})
    assert s == 201 and confirmed_codes(v2) == [(l1, "OB")]
    assert {v["code"] for v in v2["violations"]} == {"LOT_OUT_OF_RANGE"}
    s, v3 = client.post(f"/plans/{pid}/adjustments", {"kind": "revert", "reason": None, "revert": {"to_version": 1}})
    assert s == 201 and confirmed_codes(v3) == [(l1, "OB")] and not v3["violations"]

    # 受注ごと: D の部品すべて
    s, v4 = adjust(client, pid, "confirm_items", order_id=ids["OD"])
    assert s == 201 and confirmed_codes(v4) == sorted([(l1, "OB"), (l2, "OD")])
    s, v5 = adjust(client, pid, "unconfirm_items", order_id=ids["OB"])
    assert s == 201 and confirmed_codes(v5) == [(l2, "OD")]
    # 試すだけ(記録しない)
    s, pv = client.post(f"/plans/{pid}/adjustments/preview",
                        {"kind": "confirm_items", "reason": None, "confirm_items": {"order_id": ids["OA"]}})
    assert s == 200 and pv["version"] == 5 and confirmed_codes(pv) == sorted([(l1, "OA"), (l2, "OD")])

    hist = client.get(f"/plans/{pid}/adjustments")[1]["items"]
    assert [a["kind"] for a in hist] == ["confirm_items", "move_item", "revert", "confirm_items", "unconfirm_items"]
    assert hist[0]["detail"]["items"] == [{"lot_no": l1, "order_id": "OB"}]
    assert hist[3]["detail"] == {"order_id": ids["OD"], "lot_no": None, "items": [{"lot_no": l2, "order_id": "OD"}]}
    summary = client.get("/plans")[1]["items"][0]
    assert summary["confirmed_item_count"] == 1

    # 計画全体の確定も今までどおりできる。確定後は部品ごとの確定も変えられない
    s, conf = client.post(f"/plans/{pid}/confirm", {})
    assert s == 200 and conf["state"] == "confirmed" and confirmed_codes(conf) == [(l2, "OD")]
    assert adjust(client, pid, "confirm_items", order_id=ids["OA"])[0] == 409


def test_replan_refills_pour_with_confirmed_item(client, conn):
    parts, ids, plan = setup_abc(client)
    pid = plan["id"]
    l1 = by_date(plan)["2027-01-04"]["lot_no"]
    adjust(client, pid, "confirm_items", order_id=ids["OB"], lot_no=l1)
    # 急な注文(A 40kg × 2、納期 1/4)。B だけ残し、1/4 の残り 80kg を埋め直す
    client.post("/orders", {"code": "N1", "part_id": parts["A"], "quantity": 2, "due_date": "2027-01-04"})
    s, new = client.post(f"/plans/{pid}/replan", {"as_of": "2027-01-04", "horizon_working_days": 0})
    assert s == 201, new
    assert new["violations"] == [] and new["confirmed_item_count"] == 1
    p = by_date(new)["2027-01-04"]
    assert p["lot_no"] == l1 and p["fixed"] is False and p["fixed_reason"] is None
    assert sorted((i["order_code"], i["quantity"], i["confirmed"]) for i in p["items"]) == [("N1", 2, False), ("OB", 1, True)]
    # 確定していない A・C は組み直しの対象(本物のエンジンでは 80kg しか残らず未充足になる)
    rest = {i["order_code"] for q in new["pours"] if q["lot_no"] != l1 for i in q["items"]}
    assert rest | {u["order_code"] for u in new["unassigned"]} == {"OA", "OC", "OD"}
    run = conn.execute("SELECT * FROM plan_runs WHERE id = %s", (new["id"],)).fetchone()
    PLAN_REQUEST.validate(run["engine_request"])
    PLAN_RESULT.validate(run["engine_response"])
    assert run["engine_request"]["fixed_pours"] == [{"date": "2027-01-04", "pour_index": 1, "lot_id": l1,
                                                     "items": [{"order_id": "OB", "quantity": 1}], "refill": True}]
    assert run["confirmed_items"] == [{"lot_no": l1, "order_id": "OB"}]
    # 引き継いだ確定も動かせない。外せば動かせる
    s, _ = adjust(client, new["id"], "move_item", order_id=ids["OB"], quantity=1, from_lot_no=l1,
                  to_new_pour={"date": "2027-01-08", "pour_index": 1})
    assert s == 422
    s, v1 = adjust(client, new["id"], "unconfirm_items", order_id=ids["OB"])
    assert s == 201 and v1["confirmed_item_count"] == 0
    s, v2 = adjust(client, new["id"], "move_item", order_id=ids["OB"], quantity=1, from_lot_no=l1,
                   to_new_pour={"date": "2027-01-08", "pour_index": 1})
    assert s == 201
    # エンジンの固定(refill)を外れたので FIXED_ITEM_CHANGED
    assert "FIXED_ITEM_CHANGED" in {v["code"] for v in v2["violations"]}
    msg = next(v["message"] for v in v2["violations"] if v["code"] == "FIXED_ITEM_CHANGED")
    assert "OB" in msg and "確定" in msg


def test_replan_cannot_fill_shows_violation(client):
    _, ids, plan = setup_abc(client)
    pid = plan["id"]
    l1 = by_date(plan)["2027-01-04"]["lot_no"]
    adjust(client, pid, "confirm_items", order_id=ids["OB"], lot_no=l1)
    for code in ("OA", "OC", "OD"):
        assert client.patch(f"/orders/{ids[code]}", {"status": "closed"})[0] == 200
    s, new = client.post(f"/plans/{pid}/replan", {"as_of": "2027-01-04", "horizon_working_days": 0})
    assert s == 201, new
    assert [(p["lot_no"], [i["order_code"] for i in p["items"]]) for p in new["pours"]] == [(l1, ["OB"])]
    assert [(v["code"], v["lot_no"]) for v in new["violations"]] == [("LOT_OUT_OF_RANGE", l1)]
    s, err = client.post(f"/plans/{new['id']}/confirm", {})
    assert s == 409 and err["error"]["code"] == "PLAN_HAS_VIOLATIONS"


def test_replan_counts_confirmed_items_before_as_of_as_poured(client, conn):
    _, ids, plan = setup_abc(client)
    pid = plan["id"]
    l1 = by_date(plan)["2027-01-04"]["lot_no"]
    adjust(client, pid, "confirm_items", order_id=ids["OB"], lot_no=l1)
    s, new = client.post(f"/plans/{pid}/replan", {"as_of": "2027-01-05", "horizon_working_days": 0})
    assert s == 201, new
    # 下書きでも、確定した B は済み。確定していない A・C は組み直す
    assert sorted(o["order_code"] for o in new["orders"]) == ["OA", "OC", "OD"]
    run = conn.execute("SELECT * FROM plan_runs WHERE id = %s", (new["id"],)).fetchone()
    assert run["calendar_snapshot"]["replan"]["poured"] == {"OB": 1}
    assert run["confirmed_items"] == [] and "fixed_pours" in run["engine_request"]
