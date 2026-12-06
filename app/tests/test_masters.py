"""F1 部品・受注、F8 カレンダー・祝日、設定の API。"""
from __future__ import annotations


def make_part(client, code="P1", weight=10.5, **kw):
    status, body = client.post("/parts", {"code": code, "name": f"部品{code}", "weight_kg": weight, **kw})
    assert status == 201, body
    return body


def test_parts_crud_and_validation(client):
    p = make_part(client, "P1", 0.31)
    assert p["weight_kg"] == 0.31 and p["is_active"] is True
    assert client.post("/parts", {"code": "P1", "name": "x", "weight_kg": 1})[0] == 409
    s, e = client.post("/parts", {"code": "P2", "name": "x", "weight_kg": 120.001})
    assert s == 422 and e["error"]["fields"][0]["field"] == "weight_kg"
    s, e = client.post("/parts", {"code": "P2", "name": "x", "weight_kg": 0})
    assert s == 422
    s, e = client.post("/parts", {"code": "P 2", "name": "", "weight_kg": 1.0001, "extra": 1})
    assert s == 422
    assert {f["field"] for f in e["error"]["fields"]} == {"code", "name", "weight_kg", "extra"}
    assert make_part(client, "P2", 120)["weight_kg"] == 120

    s, page = client.get("/parts", q="p2")
    assert s == 200 and page["total"] == 1 and page["items"][0]["code"] == "P2"
    s, b = client.patch(f"/parts/{p['id']}", {"weight_kg": 2.5, "note": None})
    assert s == 200 and b["weight_kg"] == 2.5
    assert client.patch(f"/parts/{p['id']}", {})[0] == 422
    assert client.patch(f"/parts/{p['id']}", {"code": "P2"})[0] == 409
    assert client.get("/parts/99999")[0] == 404


def test_part_delete_deactivates_when_referenced(client):
    a = make_part(client, "A")
    b = make_part(client, "B")
    assert client.post("/orders", {"code": "O1", "part_id": a["id"], "quantity": 3, "due_date": "2027-01-08"})[0] == 201
    assert client.delete(f"/parts/{a['id']}")[0] == 204
    assert client.get(f"/parts/{a['id']}")[1]["is_active"] is False
    assert client.get("/parts")[1]["total"] == 1
    assert client.get("/parts", include_inactive=True)[1]["total"] == 2
    assert client.delete(f"/parts/{b['id']}")[0] == 204
    assert client.get(f"/parts/{b['id']}")[0] == 404
    # 無効な部品では受注を作れない
    s, e = client.post("/orders", {"code": "O2", "part_id": a["id"], "quantity": 1, "due_date": "2027-01-08"})
    assert s == 422 and e["error"]["fields"][0]["field"] == "part_id"


def test_orders(client):
    a = make_part(client, "A")
    for code, due in [("O2", "2027-01-09"), ("O1", "2027-01-09"), ("O3", "2027-01-05")]:
        s, o = client.post("/orders", {"code": code, "part_id": a["id"], "quantity": 2, "due_date": due})
        assert s == 201 and o["part_code"] == "A" and o["status"] == "open"
    assert client.post("/orders", {"code": "O1", "part_id": a["id"], "quantity": 2, "due_date": "2027-01-09"})[0] == 409
    assert client.post("/orders", {"code": "O9", "part_id": a["id"], "quantity": 0, "due_date": "2027-13-01"})[0] == 422
    s, page = client.get("/orders")
    assert [o["code"] for o in page["items"]] == ["O3", "O1", "O2"]
    o1 = page["items"][1]
    s, o = client.patch(f"/orders/{o1['id']}", {"status": "closed", "quantity": 5})
    assert s == 200 and o["status"] == "closed" and o["quantity"] == 5
    assert client.get("/orders", status="open")[1]["total"] == 2
    assert client.get("/orders", due_from="2027-01-06", due_to="2027-01-31")[1]["total"] == 2
    assert client.get("/orders", limit=1, offset=1)[1]["items"][0]["code"] == "O1"
    assert client.get("/orders", limit=501)[0] == 422
    assert client.delete(f"/orders/{o1['id']}")[0] == 204
    assert client.get(f"/orders/{o1['id']}")[0] == 404


def test_calendar_defaults_and_overrides(client):
    s, cal = client.get("/calendar", **{"from": "2027-02-08", "to": "2027-02-14"})
    days = {d["date"]: d for d in cal["days"]}
    assert len(days) == 7
    assert days["2027-02-08"]["is_available"] and days["2027-02-08"]["pour_count"] == 1
    assert days["2027-02-11"]["holiday_name"] == "建国記念の日" and not days["2027-02-11"]["is_available"]
    assert days["2027-02-13"]["weekday"] == 6 and days["2027-02-13"]["pour_count"] == 0

    s, d = client.put("/calendar/2027-02-13", {"is_working": True, "pour_count": 2, "reason": "繁忙期のため土曜稼働"})
    assert s == 200 and d["is_available"] and d["pour_count"] == 2 and d["override"]["reason"] == "繁忙期のため土曜稼働"
    s, d = client.put("/calendar/2027-02-09", {"is_working": False, "reason": "造型"})
    assert s == 200 and not d["is_available"] and d["pour_count"] == 0 and d["default_working"]
    s, d = client.put("/calendar/2027-02-10", {"is_working": True, "pour_count": 3})
    assert d["pour_count"] == 3
    assert client.put("/calendar/2027-02-10", {"is_working": False, "pour_count": 2})[0] == 422
    assert client.put("/calendar/2027-02-30", {"is_working": True})[0] == 422
    s, d = client.delete("/calendar/2027-02-09")
    assert s == 200 and d["override"] is None and d["is_available"]
    assert client.get("/calendar", **{"from": "2027-01-01", "to": "2028-02-05"})[0] == 422
    assert client.get("/calendar", **{"from": "2027-02-02", "to": "2027-02-01"})[0] == 422


def test_pours_per_day_follows_plant_settings(client):
    s, _ = client.put("/settings/plant", {"pour_capacity_kg": 120, "remainder_tolerance_rate": 0.03,
                                         "default_pours_per_day": 2})
    assert s == 200
    s, cal = client.get("/calendar", **{"from": "2027-02-08", "to": "2027-02-08"})
    assert cal["days"][0]["pour_count"] == 2


def test_holidays(client):
    s, h = client.get("/holidays", year=2027)
    assert s == 200 and len(h["items"]) == 17 and all(x["is_builtin"] for x in h["items"])
    s, x = client.put("/holidays/2027-08-13", {"name": "お盆休み"})
    assert s == 200 and x == {"date": "2027-08-13", "name": "お盆休み", "is_builtin": False}
    s, cal = client.get("/calendar", **{"from": "2027-08-13", "to": "2027-08-13"})
    assert not cal["days"][0]["is_available"]
    assert client.delete("/holidays/2027-08-13")[0] == 204
    assert client.delete("/holidays/2027-08-13")[0] == 404
    assert client.get("/holidays", year=2025)[0] == 422


def test_plant_settings(client):
    s, p = client.get("/settings/plant")
    assert s == 200 and p["pour_capacity_kg"] == 120 and p["min_fill_kg"] == 116.4
    assert p["remainder_tolerance_rate"] == 0.03 and p["default_pours_per_day"] == 1
    s, p = client.put("/settings/plant", {"pour_capacity_kg": 250, "remainder_tolerance_rate": 0.03,
                                         "default_pours_per_day": 2, "note": "炉を替えた"})
    assert s == 200 and p["min_fill_kg"] == 242.5
    s, p = client.put("/settings/plant", {"pour_capacity_kg": 99.999, "remainder_tolerance_rate": 0.025,
                                         "default_pours_per_day": 1})
    assert p["min_fill_kg"] == 97.5  # ceil(99999 × 0.975) = 97499.025 → 97500 g
    make_part(client, "BIG", 90)
    s, e = client.put("/settings/plant", {"pour_capacity_kg": 80, "remainder_tolerance_rate": 0.03,
                                         "default_pours_per_day": 1})
    assert s == 422 and "BIG" in e["error"]["fields"][0]["message"]
    assert client.put("/settings/plant", {"pour_capacity_kg": 120, "remainder_tolerance_rate": 0.6,
                                         "default_pours_per_day": 11})[0] == 422


def test_pricing_history(client):
    s, p = client.get("/settings/pricing")
    assert s == 200 and p["current"]["unit_price_yen_per_kg"] is None and p["current"]["remelt_loss_rate"] == 0.05
    s, x = client.put("/settings/pricing", {"unit_price_yen_per_kg": 420.5, "remelt_loss_rate": 0.04})
    assert s == 200 and x["unit_price_yen_per_kg"] == 420.5
    s, p = client.get("/settings/pricing")
    assert p["current"]["unit_price_yen_per_kg"] == 420.5 and len(p["history"]) == 2
    assert client.put("/settings/pricing", {"unit_price_yen_per_kg": -1, "remelt_loss_rate": 2})[0] == 422
    assert client.put("/settings/pricing", {"unit_price_yen_per_kg": None})[0] == 422
