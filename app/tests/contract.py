"""アプリ API の応答を契約(contracts/app-api/openapi.yaml)の Schema で検査するテスト用クライアント。"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import ValidationError

ROOT = Path(__file__).resolve().parents[2]
OPENAPI = ROOT / "contracts" / "app-api" / "openapi.yaml"
ENGINE_SCHEMAS = ROOT / "contracts" / "engine" / "schemas"


def _multiple_of(validator, dB, instance, schema):
    """浮動小数点の誤差で 0.31 が 0.001 の倍数でないと判定されないよう、10 進で確かめる。"""
    if not validator.is_type(instance, "number"):
        return
    if (Decimal(str(instance)) % Decimal(str(dB))) != 0:
        yield ValidationError(f"{instance!r} is not a multiple of {dB}")


DecimalValidator = validators.extend(Draft202012Validator, {"multipleOf": _multiple_of})


@lru_cache
def spec() -> dict:
    return yaml.safe_load(OPENAPI.read_text(encoding="utf-8"))


def _resolve_response(resp: dict) -> dict:
    if "$ref" in resp:
        name = resp["$ref"].rsplit("/", 1)[-1]
        return spec()["components"]["responses"][name]
    return resp


def _template_for(path: str) -> str:
    for tpl in spec()["paths"]:
        rx = "^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(tpl)) + "$"
        if re.match(rx, path):
            return tpl
    raise AssertionError(f"契約にない path: {path}")


def check(method: str, path: str, status: int, body) -> None:
    tpl = _template_for(path)
    op = spec()["paths"][tpl][method.lower()]
    responses = dict(op["responses"])
    # 契約に書いていないが、どの操作でも起こりうるもの(PR で契約への追記を提案している):
    # 入力(クエリや path の日付)の誤り 422、内部エラー 500、/calendar の plan_id が見つからない 404
    for code, ref in (("422", "ValidationError"), ("500", "InternalError"), ("404", "NotFound")):
        responses.setdefault(code, {"$ref": f"#/components/responses/{ref}"})
    assert str(status) in responses, f"{method} {tpl}: 契約にない status {status}: {body}"
    resp = _resolve_response(responses[str(status)])
    content = resp.get("content")
    if content is None:
        assert body in (None, b""), f"{method} {tpl} {status}: 本文がないはず"
        return
    if "application/json" not in content:
        return
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "components": spec()["components"],
              **content["application/json"]["schema"]}
    DecimalValidator(schema).validate(body)


class ContractClient:
    """App.handle を直接呼ぶ(HTTP を通さない)。応答はいったん JSON にしてから契約で検査する。"""

    def __init__(self, app):
        self.app = app

    def call(self, method: str, path: str, body=None, **query):
        q = {k: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in query.items() if v is not None}
        status, out, kind = self.app.handle(method, path, q, body)
        if kind == "json" and out is not None:
            from ppos_app.server import dumps
            out = json.loads(dumps(out))
        check(method, path, status, out)
        return status, out

    def get(self, path, **q):
        return self.call("GET", path, **q)

    def post(self, path, body=None, **q):
        return self.call("POST", path, body, **q)

    def put(self, path, body=None):
        return self.call("PUT", path, body)

    def patch(self, path, body=None):
        return self.call("PATCH", path, body)

    def delete(self, path):
        return self.call("DELETE", path)


def engine_validator(name: str):
    """エンジン契約の Schema(plan_result など)の検査器。"""
    from referencing import Registry, Resource
    resources = []
    for p in ENGINE_SCHEMAS.glob("*.schema.json"):
        s = json.loads(p.read_text(encoding="utf-8"))
        resources.append((s["$id"], Resource.from_contents(s)))
    reg = Registry().with_resources(resources)
    schema = json.loads((ENGINE_SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, registry=reg)
