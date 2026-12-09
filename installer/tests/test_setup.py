"""ppos_setup の通しのテスト(Windows 以外: PostgreSQL は pg_ctl で起動する。Windows のサービス登録は CI の
installer (Windows) ジョブで本物のインストーラーを使って確かめる)。

PostgreSQL のバイナリ(initdb など)が要る: PPOS_TEST_PG_BIN、なければ pg_config --bindir、/usr/lib/postgresql/*/bin。
initdb は root で動かないので、root のときは飛ばす。
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
INSTALLER = REPO / "installer"


def _pg_bin() -> Path | None:
    if os.environ.get("PPOS_TEST_PG_BIN"):
        return Path(os.environ["PPOS_TEST_PG_BIN"])
    cands = sorted(glob.glob("/usr/lib/postgresql/*/bin"), key=lambda p: int(p.split("/")[-2]), reverse=True)
    for c in cands:
        if Path(c, "initdb").exists():
            return Path(c)
    return None


PG_BIN = _pg_bin()
if PG_BIN is None and os.environ.get("PPOS_REQUIRE_PG") == "1":
    raise RuntimeError("PPOS_REQUIRE_PG=1 なのに PostgreSQL のバイナリが見つかりません")
pytestmark = [
    pytest.mark.skipif(PG_BIN is None, reason="PostgreSQL のバイナリがない"),
    pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="initdb は root で動かない"),
    pytest.mark.skipif(os.name == "nt", reason="Windows は CI の installer ジョブで確かめる"),
]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def env(tmp_path):
    """配布物と同じ並びの {app} と、空の {data}。"""
    app = tmp_path / "app"
    (app / "engine").mkdir(parents=True)
    engine = app / "engine" / "ppos-engine"
    engine.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{REPO / 'app/tests/fake_engine.py'}' \"$@\"\n")
    engine.chmod(engine.stat().st_mode | stat.S_IXUSR)
    (app / "ui").mkdir()
    (app / "ui" / "index.html").write_text("<!doctype html><title>ppos</title>", encoding="utf-8")
    (app / "db").mkdir()
    shutil.copytree(REPO / "db" / "migrations", app / "db" / "migrations")
    shutil.copy(REPO / "db" / "roles.sql", app / "db" / "roles.sql")
    data = tmp_path / "data"
    ports = {"app": free_port(), "db": free_port()}
    procs: list[subprocess.Popen] = []
    yield {"app": app, "data": data, "ports": ports, "procs": procs}
    for p in procs:
        p.terminate()
        p.wait(10)
    if (data / "pgdata" / "postmaster.pid").exists():
        subprocess.run([str(PG_BIN / "pg_ctl"), "stop", "-D", str(data / "pgdata"), "-m", "immediate"],
                       capture_output=True)


def setup_cmd(env, *args: str) -> list[str]:
    return [sys.executable, "-m", "ppos_setup", "--app-dir", str(env["app"]), "--data-dir", str(env["data"]),
            "--pg-bin", str(PG_BIN), *args]


def run_setup(env, *args: str) -> subprocess.CompletedProcess:
    pp = os.pathsep.join([str(INSTALLER), str(REPO / "app" / "src"), os.environ.get("PYTHONPATH", "")])
    return subprocess.run(setup_cmd(env, *args), capture_output=True, text=True,
                          env=dict(os.environ, PYTHONPATH=pp), timeout=300)


def start_server(env) -> None:
    pp = os.pathsep.join([str(INSTALLER), str(REPO / "app" / "src"), os.environ.get("PYTHONPATH", "")])
    env["procs"].append(subprocess.Popen(setup_cmd(env, "serve"), env=dict(os.environ, PYTHONPATH=pp)))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            http(env, "GET", "/api/v1/health")
            return
        except OSError:
            time.sleep(0.3)
    raise AssertionError("server did not start: " + (env["data"] / "logs" / "server.log").read_text())


def http(env, method: str, path: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{env['ports']['app']}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read()
        return json.loads(raw) if r.headers.get_content_type() == "application/json" else raw.decode()


def install(env) -> None:
    p = run_setup(env, "install", "--app-port", str(env["ports"]["app"]), "--db-port", str(env["ports"]["db"]))
    assert p.returncode == 0, p.stdout + p.stderr


def stop_server(env) -> None:
    for p in env["procs"]:
        p.terminate()
        p.wait(10)
    env["procs"].clear()


def test_install_serve_reinstall_uninstall_keeps_records(env):
    install(env)
    data = env["data"]
    assert (data / "pgdata" / "PG_VERSION").exists()
    assert oct((data / "config" / "admin.ini").stat().st_mode & 0o777) == "0o600"
    conf = (data / "pgdata" / "postgresql.conf").read_text()
    assert "listen_addresses = '127.0.0.1'" in conf and f"port = {env['ports']['db']}" in conf
    ini = (data / "config" / "ppos.ini").read_text()
    assert "user = ppos_app" in ini

    start_server(env)
    h = http(env, "GET", "/api/v1/health")
    assert h["status"] == "ok" and h["schema_version"] == "0005" and h["engine_version"]
    assert "<title>ppos</title>" in http(env, "GET", "/")
    # 記録の代わりに、利用者が足した祝日を1件残す
    http(env, "PUT", "/api/v1/holidays/2027-06-15", {"name": "創立記念日"})
    status = run_setup(env, "status")
    assert status.returncode == 0, status.stdout + status.stderr
    assert json.loads(status.stdout)["db_ready"] is True
    stop_server(env)

    # 再インストール(上書き): パスワードとデータはそのまま
    before = (data / "config" / "admin.ini").read_text(), ini
    install(env)
    assert ((data / "config" / "admin.ini").read_text(), (data / "config" / "ppos.ini").read_text()) == before
    assert (data / "pgdata" / "postgresql.conf").read_text().count("--- ProcessPlanningOS ---") == 1

    # アンインストール: DB は止まり、データと設定は残る
    p = run_setup(env, "uninstall")
    assert p.returncode == 0, p.stdout + p.stderr
    assert not (data / "pgdata" / "postmaster.pid").exists()
    assert (data / "pgdata" / "PG_VERSION").exists() and (data / "config" / "admin.ini").exists()

    # 入れ直すと、前の記録が見える
    install(env)
    start_server(env)
    days = {h["date"]: h["name"] for h in http(env, "GET", "/api/v1/holidays?year=2027")["items"]}
    assert days.get("2027-06-15") == "創立記念日"


def test_server_does_not_start_twice(env):
    install(env)
    start_server(env)
    p = run_setup(env, "serve")  # 2つ目は「動いています」で終わる
    assert p.returncode == 0


def test_missing_admin_ini_with_existing_data_is_refused(env):
    install(env)
    run_setup(env, "uninstall")
    (env["data"] / "config" / "admin.ini").unlink()
    p = run_setup(env, "install", "--app-port", str(env["ports"]["app"]), "--db-port", str(env["ports"]["db"]))
    assert p.returncode == 1
    assert "admin.ini" in (env["data"] / "logs" / "install.log").read_text(encoding="utf-8")


def test_resumes_after_roles_half_created(env):
    """roles.sql が途中で止まった(ユーザーだけある)状態から、入れ直せる。"""
    install(env)
    import configparser
    cp = configparser.ConfigParser()
    cp.read(env["data"] / "config" / "admin.ini")
    pg_env = dict(os.environ, PGHOST="127.0.0.1", PGPORT=str(env["ports"]["db"]), PGUSER="postgres",
                  PGPASSWORD=cp["postgres"]["password"], PGDATABASE="postgres")
    subprocess.run([str(PG_BIN / "psql"), "-X", "-v", "ON_ERROR_STOP=1", "-c", "DROP DATABASE ppos"],
                   env=pg_env, check=True, capture_output=True)
    install(env)
    start_server(env)
    assert http(env, "GET", "/api/v1/health")["schema_version"] == "0005"
