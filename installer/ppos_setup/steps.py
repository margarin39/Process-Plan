"""インストールとアンインストールの手順。何度流しても同じ結果になる(再インストール・途中で止まった後の再実行)。

Windows では PostgreSQL を Windows サービス(ppos-postgresql、自動起動、NetworkService)として登録する。
Windows 以外(開発・テスト)では pg_ctl で直接起動・停止する。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from .layout import (DB_NAME, IS_WINDOWS, SERVICE_NAME, AdminConfig, AppConfig, Layout, make_conninfo,
                     new_password)

Log = Callable[[str], None]

# 言語に依存しない SID(日本語版 Windows でもアカウント名の表記に左右されない)
SID_ADMINS = "*S-1-5-32-544"
SID_SYSTEM = "*S-1-5-18"
SID_USERS = "*S-1-5-32-545"
SID_NETWORK_SERVICE = "*S-1-5-20"
SERVICE_ACCOUNT = r"NT AUTHORITY\NetworkService"

CONF_MARK = "# --- ProcessPlanningOS ---"


class SetupError(RuntimeError):
    pass


def run(cmd: list[str], log: Log, *, env: dict | None = None, check: bool = True,
        input: str | None = None, quiet: bool = False) -> subprocess.CompletedProcess:
    if not quiet:
        log("$ " + " ".join(cmd))
    flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
    p = subprocess.run(cmd, env=env, input=input, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=flags)
    out = (p.stdout + p.stderr).strip()
    if out and not quiet:
        log(out)
    if check and p.returncode != 0:
        raise SetupError(f"コマンドが失敗しました(終了コード {p.returncode}): {' '.join(cmd)}\n{out}")
    return p


# ---------------------------------------------------------------- 設定とパスワード

def load_or_create_configs(lay: Layout, log: Log, *, app_port: int | None, db_port: int | None
                           ) -> tuple[AppConfig, AdminConfig]:
    admin = AdminConfig.load(lay.admin_ini)
    app = AppConfig.load(lay.app_ini)
    if admin is None:
        if (lay.pgdata / "PG_VERSION").exists():
            raise SetupError(f"データ({lay.pgdata})はありますが、{lay.admin_ini} がありません。"
                             "管理ユーザーのパスワードが分からないため続けられません。")
        admin = AdminConfig(postgres_password=new_password(), migrator_password=new_password())
        log("管理ユーザーのパスワードを作りました")
    if app is None:
        app = AppConfig(app_password=new_password())
    if not app.app_password:
        app.app_password = new_password()
    if app_port:
        app.app_port = app_port
    if db_port:
        app.db_port = db_port
    lay.config_dir.mkdir(parents=True, exist_ok=True)
    admin.save(lay.admin_ini)
    app.save(lay.app_ini)
    return app, admin


def secure_files(lay: Layout, log: Log) -> None:
    """Windows のアクセス権。admin.ini と pgdata は管理者(と PostgreSQL のサービス)だけ、logs は利用者も書ける。"""
    if not IS_WINDOWS:
        os.chmod(lay.admin_ini, 0o600)
        return
    run(["icacls", str(lay.admin_ini), "/inheritance:r", "/grant:r", f"{SID_ADMINS}:F", f"{SID_SYSTEM}:F"], log)
    # PostgreSQL のサービス(NetworkService)が {data} を通れるように
    run(["icacls", str(lay.data_dir), "/grant", f"{SID_NETWORK_SERVICE}:(RX)", "/Q"], log)
    # pgdata は継承を切って管理者・SYSTEM・NetworkService だけにし、中のファイルはそれを継承させる
    # (initdb が付けた個別の権限を消す。ファイルに (OI)(CI) を直接付けると NetworkService が読めないことがある)
    run(["icacls", str(lay.pgdata), "/inheritance:r", "/grant:r",
         f"{SID_ADMINS}:(OI)(CI)F", f"{SID_SYSTEM}:(OI)(CI)F", f"{SID_NETWORK_SERVICE}:(OI)(CI)M", "/Q"], log)
    run(["icacls", str(lay.pgdata / "*"), "/reset", "/T", "/Q"], log)
    run(["icacls", str(lay.logs_dir), "/grant", f"{SID_USERS}:(OI)(CI)M", "/Q"], log)


# ---------------------------------------------------------------- PostgreSQL

def init_cluster(lay: Layout, admin: AdminConfig, app: AppConfig, log: Log) -> bool:
    """pgdata がなければ作る。作ったら True。"""
    if (lay.pgdata / "PG_VERSION").exists():
        log(f"データはそのまま使います: {lay.pgdata}")
        configure_cluster(lay, app, log)
        return False
    if lay.pgdata.exists() and any(lay.pgdata.iterdir()):
        raise SetupError(f"{lay.pgdata} が空ではありませんが、PostgreSQL のデータではありません。中身を確かめてください。")
    lay.pgdata.mkdir(parents=True, exist_ok=True)
    fd, pwfile = tempfile.mkstemp(prefix="ppos-", suffix=".pw")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(admin.postgres_password + "\n")
        # 文字コードは UTF-8、照合順序は OS の言語設定に左右されない C
        run([lay.pg_tool("initdb"), "-D", str(lay.pgdata), "-U", "postgres", "-E", "UTF8", "--locale=C",
             "-A", "scram-sha-256", f"--pwfile={pwfile}"], log)
    finally:
        os.unlink(pwfile)
    configure_cluster(lay, app, log)
    return True


def configure_cluster(lay: Layout, app: AppConfig, log: Log) -> None:
    """postgresql.conf の末尾に、127.0.0.1 だけで待ち受ける設定を書く(前に書いた分は置き換える)。"""
    conf = lay.pgdata / "postgresql.conf"
    text = conf.read_text(encoding="utf-8")
    if CONF_MARK in text:
        text = text[: text.index(CONF_MARK)]
    block = "\n".join([
        CONF_MARK,
        "# インストーラーが書いた設定(再インストールで書き直す)。_common.md 14: 127.0.0.1 だけで待ち受ける",
        "listen_addresses = '127.0.0.1'",
        f"port = {app.db_port}",
        "unix_socket_directories = ''  # TCP(127.0.0.1)だけを使う",
        "max_connections = 50",
        "logging_collector = on",
        "log_directory = 'log'",
        "log_filename = 'postgresql-%a.log'",
        "log_truncate_on_rotation = on",
        "log_rotation_age = 1d",
        "timezone = 'Asia/Tokyo'",
        "log_timezone = 'Asia/Tokyo'",
        "",
    ])
    conf.write_text(text.rstrip("\n") + "\n\n" + block, encoding="utf-8")
    log(f"postgresql.conf: 127.0.0.1:{app.db_port}")


def pg_ready(lay: Layout, port: int) -> bool:
    p = subprocess.run([lay.pg_tool("pg_isready"), "-h", "127.0.0.1", "-p", str(port), "-q"],
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0)
    return p.returncode == 0


def wait_ready(lay: Layout, port: int, log: Log, timeout_s: float = 90) -> None:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if pg_ready(lay, port):
            log("PostgreSQL が応答しました")
            return
        time.sleep(1)
    detail = pg_log_tail(lay)
    if IS_WINDOWS:
        detail = f"サービスの状態: {service_state()}\n" + detail
    raise SetupError(f"PostgreSQL が {timeout_s:.0f} 秒たっても応答しません。{lay.pgdata / 'log'} を見てください。\n{detail}")


def pg_log_tail(lay: Layout, lines: int = 40) -> str:
    """PostgreSQL のログの最後(インストールの失敗を install.log だけで追えるように)。"""
    files = sorted((lay.pgdata / "log").glob("*"), key=lambda p: p.stat().st_mtime) if (lay.pgdata / "log").exists() else []
    if not files:
        return "(PostgreSQL のログはまだありません)"
    text = files[-1].read_text(encoding="utf-8", errors="replace").splitlines()
    return f"--- {files[-1]}\n" + "\n".join(text[-lines:])


def service_exists() -> bool:
    p = subprocess.run(["sc", "query", SERVICE_NAME], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return p.returncode == 0


def service_state() -> str:
    p = subprocess.run(["sc", "query", SERVICE_NAME], capture_output=True, text=True, errors="replace",
                       creationflags=subprocess.CREATE_NO_WINDOW)
    for line in p.stdout.splitlines():
        if "STATE" in line:
            return line.split()[-1]  # RUNNING / STOPPED / START_PENDING ...
    return "MISSING"


def start_postgres(lay: Layout, app: AppConfig, log: Log) -> None:
    if IS_WINDOWS:
        if service_exists():
            # 再インストール: データの場所やプログラムの場所が変わっていてもよいよう、登録し直す
            stop_postgres(lay, app, log)
            run([lay.pg_tool("pg_ctl"), "unregister", "-N", SERVICE_NAME], log)
        run([lay.pg_tool("pg_ctl"), "register", "-N", SERVICE_NAME, "-U", SERVICE_ACCOUNT,
             "-D", str(lay.pgdata), "-S", "auto", "-w"], log)
        run(["sc", "description", SERVICE_NAME, "ProcessPlanningOS のデータベース(PostgreSQL)"], log, check=False)
        # 失敗したら 10 秒後に再起動する
        run(["sc", "failure", SERVICE_NAME, "reset=", "86400", "actions=", "restart/10000/restart/10000/restart/60000"],
            log, check=False)
        run(["sc", "start", SERVICE_NAME], log, check=False)
    else:
        if pg_ready(lay, app.db_port):
            log("PostgreSQL は動いています")
            return
        lay.logs_dir.mkdir(parents=True, exist_ok=True)
        run([lay.pg_tool("pg_ctl"), "start", "-D", str(lay.pgdata), "-l", str(lay.logs_dir / "postgres.log"),
             "-w", "-t", "60"], log)
    wait_ready(lay, app.db_port, log)


def stop_postgres(lay: Layout, app: AppConfig | None, log: Log) -> None:
    if IS_WINDOWS:
        if not service_exists():
            return
        if service_state() != "STOPPED":
            run(["sc", "stop", SERVICE_NAME], log, check=False)
            end = time.monotonic() + 60
            while time.monotonic() < end and service_state() not in ("STOPPED", "MISSING"):
                time.sleep(1)
            log(f"サービスの状態: {service_state()}")
    else:
        if (lay.pgdata / "postmaster.pid").exists():
            run([lay.pg_tool("pg_ctl"), "stop", "-D", str(lay.pgdata), "-m", "fast", "-w"], log, check=False)


# ---------------------------------------------------------------- DB ユーザーとマイグレーション

def _connect(port: int, user: str, password: str, dbname: str):
    import psycopg
    return psycopg.connect(make_conninfo(port, user, password, dbname), autocommit=True)


def ensure_roles(lay: Layout, app: AppConfig, admin: AdminConfig, log: Log) -> None:
    """db/roles.sql(DB管理担当)で DB と2つのユーザーを作り、パスワードを admin.ini / ppos.ini に合わせる。"""
    from psycopg import sql
    with _connect(app.db_port, "postgres", admin.postgres_password, "postgres") as conn:
        roles = {r[0] for r in conn.execute(
            "SELECT rolname FROM pg_roles WHERE rolname IN ('ppos_migrator', 'ppos_app')").fetchall()}
        has_db = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,)).fetchone() is not None
        if roles and not has_db:
            # 前回の roles.sql が途中で止まった(ユーザーだけある)。作り直す
            log("前回の途中までのユーザーを消して作り直します")
            for r in sorted(roles):
                conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(r)))
            roles = set()
    if not roles:
        env = dict(os.environ, PGHOST="127.0.0.1", PGPORT=str(app.db_port), PGUSER="postgres",
                   PGPASSWORD=admin.postgres_password, PGDATABASE="postgres", PGCLIENTENCODING="UTF8")
        run([lay.pg_tool("psql"), "-X", "-q", "-v", "ON_ERROR_STOP=1", "-v", f"dbname={DB_NAME}",
             "-f", str(lay.roles_sql)], log, env=env)
        log("DB とユーザー(ppos_migrator, ppos_app)を作りました")
    elif roles != {"ppos_migrator", "ppos_app"}:
        raise SetupError(f"ユーザーの一部しかありません: {sorted(roles)}")
    with _connect(app.db_port, "postgres", admin.postgres_password, "postgres") as conn:
        for role, pw in (("ppos_migrator", admin.migrator_password), ("ppos_app", app.app_password)):
            conn.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw)))
    log("ユーザーのパスワードを設定しました")


def migrate(lay: Layout, app: AppConfig, admin: AdminConfig, log: Log) -> str:
    from ppos_app.config import Config
    from ppos_app.db import migrate_up
    cfg = Config()
    cfg.database_url = make_conninfo(app.db_port, "ppos_migrator", admin.migrator_password, DB_NAME)
    version = migrate_up(cfg, lay.migrations_dir, log=log)
    log(f"スキーマの版: {version}")
    return version


def check_app_login(app: AppConfig, log: Log) -> None:
    with _connect(app.db_port, "ppos_app", app.app_password, DB_NAME) as conn:
        n = conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0]
    log(f"アプリ用ユーザーで接続できました(schema_migrations {n} 行)")


def check_engine(lay: Layout, log: Log) -> None:
    run([str(lay.engine), "version"], log)


# ---------------------------------------------------------------- まとめ

def install(lay: Layout, log: Log, *, app_port: int | None = None, db_port: int | None = None) -> None:
    for p in (lay.data_dir, lay.config_dir, lay.logs_dir):
        p.mkdir(parents=True, exist_ok=True)
    log(f"プログラム: {lay.app_dir}")
    log(f"データ: {lay.data_dir}")
    check_engine(lay, log)
    app, admin = load_or_create_configs(lay, log, app_port=app_port, db_port=db_port)
    stop_postgres(lay, app, log)  # 再インストール: 設定を書き直す前に止める
    init_cluster(lay, admin, app, log)
    secure_files(lay, log)
    start_postgres(lay, app, log)
    ensure_roles(lay, app, admin, log)
    migrate(lay, app, admin, log)
    check_app_login(app, log)
    log("インストールの準備が終わりました")


def stop_app_servers(lay: Layout, log: Log) -> None:
    """{app}\\python から動いているローカルサーバー(pythonw)を止める(ファイルを消せるように)。"""
    if not IS_WINDOWS:
        return
    me = os.getpid()
    py = str(lay.app_dir / "python").replace("'", "''")
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and "
          f"$_.ExecutablePath.StartsWith('{py}', [StringComparison]::OrdinalIgnoreCase) -and $_.ProcessId -ne {me} }} | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }")
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], log, check=False)


def uninstall(lay: Layout, log: Log) -> None:
    log(f"アンインストール。データは残します: {lay.data_dir}")
    stop_app_servers(lay, log)
    app = AppConfig.load(lay.app_ini)
    stop_postgres(lay, app, log)
    if IS_WINDOWS and service_exists():
        run([lay.pg_tool("pg_ctl"), "unregister", "-N", SERVICE_NAME], log, check=False)
    log("サービスの登録を消しました")
