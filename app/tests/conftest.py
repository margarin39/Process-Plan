"""テストの準備。

- PostgreSQL: PPOS_TEST_DATABASE_URL(なければ libpq の PGHOST などの環境変数)で接続する。
  マイグレーションを当てたひな形 DB を1つ作り、テストごとにそこから DB を複製する(テストどうしが干渉しない)。
  つながらないときは DB を使うテストを飛ばす。PPOS_REQUIRE_DB=1(CI)なら失敗にする。
- エンジン: tests/fake_engine.py(契約どおりの入出力をする代わりのエンジン)を使う。
- 応答は contracts/app-api/openapi.yaml の Schema で毎回検査する(contract.py)。
"""
from __future__ import annotations

import itertools
import os
import sys
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from ppos_app.config import Config
from ppos_app.db import Database, migrate_up
from ppos_app.engine import Engine
from ppos_app.server import App

from contract import ContractClient

HERE = Path(__file__).resolve().parent
FAKE_ENGINE = [sys.executable, str(HERE / "fake_engine.py")]
# 本物のエンジンで回すとき: PPOS_TEST_ENGINE=engine/build/ppos-engine(計画の中身を前提にするテストは、代わりのエンジン用)
TEST_ENGINE = os.environ["PPOS_TEST_ENGINE"].split() if os.environ.get("PPOS_TEST_ENGINE") else FAKE_ENGINE
_counter = itertools.count()


def _admin_url() -> str:
    return os.environ.get("PPOS_TEST_DATABASE_URL", "")


def _url_for(dbname: str) -> str:
    base = _admin_url()
    return psycopg.conninfo.make_conninfo(base, dbname=dbname)


@pytest.fixture(scope="session")
def pg_template():
    name = f"ppos_tpl_{os.getpid()}"
    try:
        admin = psycopg.connect(_admin_url() or "", dbname=os.environ.get("PGDATABASE", "postgres"), autocommit=True,
                                connect_timeout=3)
    except psycopg.OperationalError as e:
        if os.environ.get("PPOS_REQUIRE_DB") == "1":
            pytest.fail(f"PostgreSQL に接続できない: {e}")
        pytest.skip(f"PostgreSQL に接続できないため DB のテストを飛ばす: {e}")
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    migrate_up(Config(database_url=_url_for(name)), log=lambda *_: None)
    yield admin, name
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
    admin.close()


@pytest.fixture
def db_url(pg_template):
    admin, tpl = pg_template
    name = f"ppos_t_{os.getpid()}_{next(_counter)}"
    admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(tpl)))
    yield _url_for(name)
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def cfg(db_url) -> Config:
    return Config(database_url=db_url, engine_cmd=list(TEST_ENGINE), engine_timeout_s=60)


@pytest.fixture
def app(cfg) -> App:
    return App(cfg, Database(cfg), Engine(cfg.engine_cmd, cfg.engine_timeout_s))


@pytest.fixture
def client(app) -> ContractClient:
    return ContractClient(app)


@pytest.fixture
def conn(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=psycopg.rows.dict_row) as c:
        yield c
