"""配布物とデータの置き場所、設定ファイル。

プログラム(上書き・削除してよい)    {app}\\  = C:\\Program Files\\ProcessPlanningOS
  python\\          埋め込み版 Python(site-packages に ppos_app, psycopg, ppos_setup)
  pgsql\\bin ...    PostgreSQL のバイナリ
  engine\\ppos-engine.exe
  ui\\              index.html, styles.css, dist\\
  db\\migrations\\  *.up.sql、db\\roles.sql

データ(アンインストールしても残す)  {data} = C:\\ProgramData\\ProcessPlanningOS
  pgdata\\          PostgreSQL のデータ(記録はすべてここ)
  config\\ppos.ini  ポートとアプリ用 DB ユーザー(ppos_app)の接続情報。利用者が読める
  config\\admin.ini 管理ユーザー(postgres, ppos_migrator)のパスワード。管理者だけが読める
  logs\\            install.log, server.log
"""
from __future__ import annotations

import configparser
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = os.name == "nt"
PRODUCT = "ProcessPlanningOS"
SERVICE_NAME = "ppos-postgresql"
DEFAULT_APP_PORT = 8765
# PC に別の PostgreSQL(既定 5432)が入っていてもぶつからない番号
DEFAULT_DB_PORT = 55432
DB_NAME = "ppos"


def default_app_dir() -> Path:
    # {app}\python\python.exe から見た {app}
    return Path(sys.executable).resolve().parent.parent


def default_data_dir() -> Path:
    if os.environ.get("PPOS_DATA_DIR"):
        return Path(os.environ["PPOS_DATA_DIR"])
    base = os.environ.get("ProgramData", r"C:\ProgramData") if IS_WINDOWS else "/var/lib"
    return Path(base) / PRODUCT


def exe(name: str) -> str:
    return name + ".exe" if IS_WINDOWS else name


@dataclass
class Layout:
    app_dir: Path
    data_dir: Path
    pg_bin_override: Path | None = None

    @property
    def pg_bin(self) -> Path:
        return self.pg_bin_override or self.app_dir / "pgsql" / "bin"

    def pg_tool(self, name: str) -> str:
        return str(self.pg_bin / exe(name))

    @property
    def engine(self) -> Path:
        return self.app_dir / "engine" / exe("ppos-engine")

    @property
    def ui_dir(self) -> Path:
        return self.app_dir / "ui"

    @property
    def migrations_dir(self) -> Path:
        return self.app_dir / "db" / "migrations"

    @property
    def roles_sql(self) -> Path:
        return self.app_dir / "db" / "roles.sql"

    @property
    def pgdata(self) -> Path:
        return self.data_dir / "pgdata"

    @property
    def config_dir(self) -> Path:
        return self.data_dir / "config"

    @property
    def app_ini(self) -> Path:
        return self.config_dir / "ppos.ini"

    @property
    def admin_ini(self) -> Path:
        return self.config_dir / "admin.ini"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"


def new_password() -> str:
    return secrets.token_urlsafe(24)


@dataclass
class AppConfig:
    """config\\ppos.ini。ランチャー(利用者の権限)が読む。"""
    app_port: int = DEFAULT_APP_PORT
    db_port: int = DEFAULT_DB_PORT
    app_password: str = ""

    @classmethod
    def load(cls, path: Path) -> "AppConfig | None":
        if not path.exists():
            return None
        cp = configparser.ConfigParser()
        cp.read(path, encoding="utf-8")
        return cls(app_port=cp.getint("server", "port", fallback=DEFAULT_APP_PORT),
                   db_port=cp.getint("database", "port", fallback=DEFAULT_DB_PORT),
                   app_password=cp.get("database", "password", fallback=""))

    def save(self, path: Path) -> None:
        cp = configparser.ConfigParser()
        cp["server"] = {"port": str(self.app_port)}
        cp["database"] = {"host": "127.0.0.1", "port": str(self.db_port), "dbname": DB_NAME,
                          "user": "ppos_app", "password": self.app_password}
        _write_ini(path, cp, "ProcessPlanningOS の設定(インストーラーが作成)。ポートを変えたら再起動する。")

    def conninfo(self) -> str:
        return make_conninfo(self.db_port, "ppos_app", self.app_password, DB_NAME)


@dataclass
class AdminConfig:
    """config\\admin.ini。管理者だけが読める(インストールとアンインストールで使う)。"""
    postgres_password: str
    migrator_password: str

    @classmethod
    def load(cls, path: Path) -> "AdminConfig | None":
        if not path.exists():
            return None
        cp = configparser.ConfigParser()
        cp.read(path, encoding="utf-8")
        return cls(postgres_password=cp.get("postgres", "password"),
                   migrator_password=cp.get("ppos_migrator", "password"))

    def save(self, path: Path) -> None:
        cp = configparser.ConfigParser()
        cp["postgres"] = {"password": self.postgres_password}
        cp["ppos_migrator"] = {"password": self.migrator_password}
        _write_ini(path, cp, "PostgreSQL の管理ユーザーのパスワード(インストーラーが作成)。消さないこと。")


def _write_ini(path: Path, cp: configparser.ConfigParser, comment: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(f"; {comment}\n")
        cp.write(f)
    os.replace(tmp, path)


def make_conninfo(port: int, user: str, password: str, dbname: str) -> str:
    def q(v: str) -> str:
        return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"
    return f"host=127.0.0.1 port={port} dbname={q(dbname)} user={q(user)} password={q(password)} connect_timeout=10"
