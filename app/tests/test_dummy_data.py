"""ダミーデータ9種(testdata/engine/)を DB に入れると、アプリ層がエンジンへ渡す PlanRequest が元のファイルと一致する。

部品マスタ・受注・湯入れ条件・単価・カレンダー(祝日、ブロック、土曜の解除、日ごとの湯入れ回数)から
available_days と working_days を作る処理が、契約どおりであることを確かめる。
"""
from __future__ import annotations

import pytest

from ppos_app import dummy, plans
from ppos_app.config import Config

from contract import engine_validator

PLAN_REQUEST = engine_validator("plan_request")


@pytest.mark.parametrize("name", dummy.NAMES)
def test_dummy_roundtrip(conn, db_url, name):
    original = dummy.load_request(name)
    with conn.transaction():
        p = dummy.load_into(conn, original)
    cfg = Config(database_url=db_url, random_seed=original["settings"]["random_seed"],
                 max_iterations=original["settings"]["max_iterations"])
    inp = {"start": __import__("datetime").date.fromisoformat(p["period_from"]),
           "end": __import__("datetime").date.fromisoformat(p["period_to"]), "order_ids": None, "note": None}
    with conn.transaction():
        req, snapshot, _, _ = plans.build_request(conn, inp, cfg, original["request_id"])
    PLAN_REQUEST.validate(req)
    for key in original:
        assert req[key] == original[key], key
    assert len(snapshot["masters"]["orders"]) == len(original["orders"])


def test_all_nine_listed():
    import json
    from pathlib import Path
    index = json.loads((Path(dummy.testdata_dir()) / "index.json").read_text(encoding="utf-8"))
    assert [d["name"] for d in index] == dummy.NAMES


@pytest.mark.parametrize("name", dummy.NAMES)
def test_plan_api_with_each_dummy(client, conn, name):
    with conn.transaction():
        p = dummy.load_into(conn, dummy.load_request(name))
    s, plan = client.post("/plans", {"period_from": p["period_from"], "period_to": p["period_to"]})
    assert s == 201, plan
    for o in plan["orders"]:
        assert o["quantity"] == o["scheduled_quantity"] + o["unassigned_quantity"]
    if name == "pricing_unset":
        assert plan["evaluation"]["remelt_amount_yen"] is None and plan["evaluation"]["loss_amount_yen"] is None
    if name == "cannot_fill":
        assert plan["pours"] == [] and plan["unassigned"]
