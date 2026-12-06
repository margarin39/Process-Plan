"""HTTP を通した動作、マイグレーション、記録の CSV の定義書。"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import psycopg
import pytest

from ppos_app import SCHEMA_VERSION
from ppos_app.config import Config
from ppos_app.db import current_schema_version, default_migrations_dir, list_migrations, migrate_up
from ppos_app.server import LOOPBACK, make_server


@pytest.fixture
def http(app):
    srv = make_server(port=0, app=app)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://{LOOPBACK}:{srv.server_address[1]}/api/v1"

    def call(method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()
    yield call
    srv.shutdown()
    srv.server_close()


def test_http_roundtrip(http):
    s, h, raw = http("GET", "/health")
    body = json.loads(raw)
    assert s == 200 and body["schema_version"] == SCHEMA_VERSION and body["engine_version"] == "0.0.0-fake"
    s, h, raw = http("POST", "/parts", {"code": "A", "name": "部品A", "weight_kg": 1.25})
    assert s == 201 and h["Content-Type"].startswith("application/json") and json.loads(raw)["name"] == "部品A"
    pid = json.loads(raw)["id"]
    s, h, raw = http("DELETE", f"/parts/{pid}")
    assert s == 204 and raw == b""
    s, h, raw = http("GET", "/nothing")
    assert s == 404 and json.loads(raw)["error"]["code"] == "NOT_FOUND"
    s, h, raw = http("POST", "/parts", None)
    assert s == 422
    s, h, raw = http("GET", "/exports/records.zip?from=2027-01-01&to=2027-01-31")
    assert s == 200 and h["Content-Type"] == "application/zip" and raw[:2] == b"PK"


def test_wrong_types_are_422(http):
    s, h, raw = http("PUT", "/settings/pricing", {"unit_price_yen_per_kg": "abc", "remelt_loss_rate": 0.05})
    assert s == 422 and json.loads(raw)["error"]["fields"][0]["field"] == "unit_price_yen_per_kg"


def test_migrations_are_applied_in_order(db_url):
    with psycopg.connect(db_url, row_factory=psycopg.rows.dict_row) as conn:
        assert current_schema_version(conn) == SCHEMA_VERSION
    # もう一度当てても変わらない
    assert migrate_up(Config(database_url=db_url), log=lambda *_: None) == SCHEMA_VERSION
    numbers = [n for n, _ in list_migrations(default_migrations_dir())]
    assert numbers == sorted(numbers) and f"{numbers[-1]:04d}" == SCHEMA_VERSION


def test_append_only_tables_reject_update(conn):
    with pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute("UPDATE plant_settings SET note = 'x'")


def test_records_csv_doc_is_up_to_date():
    app_dir = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "ppos_app", "docs", "--check"], cwd=app_dir,
                       env={**__import__("os").environ, "PYTHONPATH": str(app_dir / "src")}, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
