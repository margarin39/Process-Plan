#!/usr/bin/env python3
"""契約(contracts/)とダミーデータ(testdata/)の整合を確かめる。CI の contracts ジョブで動く。

1. エンジン契約の JSON Schema が正しいこと
2. contracts/engine/examples/ と testdata/engine/ が Schema に合うこと
3. Schema だけでは書けない約束(ID の一意、参照先、重量の範囲、数量の保存など)を満たすこと
4. アプリ API 契約(OpenAPI)が正しいこと

依存: jsonschema, referencing, pyyaml, openapi-spec-validator (tools/requirements.txt)
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "contracts" / "engine" / "schemas"
SUFFIX_TO_SCHEMA = {
    ".plan_request.json": "plan_request.schema.json",
    ".lots.json": "lots.schema.json",
    ".schedule_request.json": "schedule_request.schema.json",
    ".evaluate_request.json": "evaluate_request.schema.json",
    ".plan_result.json": "plan_result.schema.json",
    ".error.json": "error.schema.json",
}
errors: list[str] = []


def fail(where: Path | str, msg: str) -> None:
    errors.append(f"{where}: {msg}")


def load_schemas() -> tuple[dict[str, dict], Registry]:
    schemas = {}
    registry = Registry()
    for p in sorted(SCHEMA_DIR.glob("*.schema.json")):
        s = json.loads(p.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(s)
        schemas[p.name] = s
        res = Resource.from_contents(s)
        registry = registry.with_resource(s["$id"], res)
    return schemas, registry


def check_request(path: Path, req: dict) -> None:
    c = req["constraints"]
    if c["min_fill_g"] > c["pour_capacity_g"]:
        fail(path, "min_fill_g > pour_capacity_g")
    part_ids = [p["part_id"] for p in req["parts"]]
    for pid, n in Counter(part_ids).items():
        if n > 1:
            fail(path, f"duplicate part_id {pid}")
    weights = {p["part_id"]: p["weight_g"] for p in req["parts"]}
    for pid, w in weights.items():
        if w > c["pour_capacity_g"]:
            fail(path, f"part {pid} weight {w} > pour_capacity_g")
    order_ids = [o["order_id"] for o in req["orders"]]
    for oid, n in Counter(order_ids).items():
        if n > 1:
            fail(path, f"duplicate order_id {oid}")
    for o in req["orders"]:
        if o["part_id"] not in weights:
            fail(path, f"order {o['order_id']} refers to unknown part {o['part_id']}")
    days = [d["date"] for d in req["available_days"]]
    if days != sorted(set(days)):
        fail(path, "available_days must be strictly ascending")
    working = req["working_days"]
    if working != sorted(set(working)):
        fail(path, "working_days must be strictly ascending")
    if not set(days) <= set(working):
        fail(path, "every available day must be a working day")


def check_lot(path: Path, lot: dict, c: dict) -> None:
    total = sum(i["weight_g"] for i in lot["items"])
    if total != lot["total_g"]:
        fail(path, f"lot {lot['lot_id']}: total_g {lot['total_g']} != sum of items {total}")
    if not (c["min_fill_g"] <= lot["total_g"] <= c["pour_capacity_g"]):
        fail(path, f"lot {lot['lot_id']}: total_g outside [{c['min_fill_g']}, {c['pour_capacity_g']}] (invariant 1)")
    if lot["remainder_g"] != c["pour_capacity_g"] - lot["total_g"]:
        fail(path, f"lot {lot['lot_id']}: remainder_g mismatch")


def check_conservation(path: Path, req: dict, lots: list[dict], unassigned: list[dict]) -> None:
    """不変条件 2: 受注数量 = ロットに入った数 + 未割り当ての数"""
    placed = Counter()
    for lot in lots:
        for i in lot["items"]:
            placed[i["order_id"]] += i["quantity"]
    for u in unassigned:
        placed[u["order_id"]] += u["quantity"]
    for o in req["orders"]:
        if placed[o["order_id"]] != o["quantity"]:
            fail(path, f"order {o['order_id']}: quantity {o['quantity']} != placed {placed[o['order_id']]} (invariant 2)")


def main() -> int:
    schemas, registry = load_schemas()
    validators = {
        name: Draft202012Validator(s, registry=registry, format_checker=FormatChecker())
        for name, s in schemas.items()
    }

    files = sorted((ROOT / "contracts" / "engine" / "examples").glob("*.json"))
    files += sorted((ROOT / "testdata" / "engine").glob("*.plan_request.json"))
    docs: dict[Path, dict] = {}
    for f in files:
        schema = next((s for suf, s in SUFFIX_TO_SCHEMA.items() if f.name.endswith(suf)), None)
        if schema is None:
            fail(f, "unknown file kind (name must end with one of " + ", ".join(SUFFIX_TO_SCHEMA) + ")")
            continue
        doc = json.loads(f.read_text(encoding="utf-8"))
        docs[f] = doc
        for e in validators[schema].iter_errors(doc):
            fail(f, f"{'/'.join(map(str, e.absolute_path))}: {e.message}")

    # 意味の検査
    for f, doc in docs.items():
        if f.name.endswith(".plan_request.json"):
            check_request(f, doc)
    ex = ROOT / "contracts" / "engine" / "examples"
    req = docs.get(ex / "tiny.plan_request.json")
    lots = docs.get(ex / "tiny.lots.json")
    res = docs.get(ex / "tiny.plan_result.json")
    if req and lots and res:
        c = req["constraints"]
        for lot in lots["lots"] + lots["baseline"]["lots"]:
            check_lot(ex / "tiny.lots.json", lot, c)
        check_conservation(ex / "tiny.lots.json", req, lots["lots"], lots["unassigned"])
        sched_lots = [s["lot"] for s in res["schedule"]]
        for lot in sched_lots:
            check_lot(ex / "tiny.plan_result.json", lot, c)
        check_conservation(ex / "tiny.plan_result.json", req, sched_lots, res["unassigned"])
        slots = {d["date"]: d["pour_count"] for d in req["available_days"]}
        for s in res["schedule"]:
            if s["date"] not in slots or s["pour_index"] > slots[s["date"]]:
                fail(ex / "tiny.plan_result.json", f"pour slot {s['date']}#{s['pour_index']} not available")
        if res["violations"]:
            fail(ex / "tiny.plan_result.json", "plan output must not have violations")
        o = res["evaluation"]["objective"]
        if o["total"] != o["unfilled"] + o["lateness"] + o["remainder"]:
            fail(ex / "tiny.plan_result.json", "objective.total != sum of parts")

    # アプリ API
    api = ROOT / "contracts" / "app-api" / "openapi.yaml"
    try:
        from openapi_spec_validator import validate as validate_openapi
        validate_openapi(yaml.safe_load(api.read_text(encoding="utf-8")))
    except Exception as e:  # noqa: BLE001
        fail(api, f"OpenAPI invalid: {e}")

    for e in errors:
        print(e, file=sys.stderr)
    print(f"checked {len(schemas)} schemas, {len(docs)} documents, 1 OpenAPI file: "
          f"{'OK' if not errors else f'{len(errors)} error(s)'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
