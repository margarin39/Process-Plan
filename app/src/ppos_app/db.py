"""PostgreSQL への接続とマイグレーションの適用。

マイグレーションは db/migrations/NNNN_<名前>.up.sql(DB管理担当の持ち場)を番号順に当てる。
適用済みの版は golang-migrate と同じ形の表 `schema_migrations(version, dirty)` に1行で持つ
(後でツールを golang-migrate に替えても、そのまま引き継げる)。
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from .config import Config

MIGRATION_RE = re.compile(r"^(\d{4})_[A-Za-z0-9_]+\.up\.sql$")


def default_migrations_dir() -> Path:
    """リポジトリでは <root>/db/migrations。配布物では PPOS_MIGRATIONS_DIR で渡す。"""
    import os
    if os.environ.get("PPOS_MIGRATIONS_DIR"):
        return Path(os.environ["PPOS_MIGRATIONS_DIR"])
    return Path(__file__).resolve().parents[3] / "db" / "migrations"


class Database:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def connect(self, *, autocommit: bool = False) -> psycopg.Connection:
        conn = psycopg.connect(self.cfg.database_url, autocommit=autocommit, row_factory=dict_row,
                               options=f"-c TimeZone={self.cfg.timezone}")
        return conn

    @contextmanager
    def tx(self, *, isolation: str | None = None) -> Iterator[psycopg.Connection]:
        """1つのトランザクション。例外が出たら取り消す。"""
        conn = self.connect()
        try:
            if isolation:
                conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def schema_version(self) -> str:
        try:
            with self.connect(autocommit=True) as conn:
                return current_schema_version(conn)
        except psycopg.Error:
            return "unknown"


def list_migrations(directory: Path) -> list[tuple[int, Path]]:
    out = []
    for p in sorted(directory.iterdir()):
        m = MIGRATION_RE.match(p.name)
        if m:
            out.append((int(m.group(1)), p))
    return out


def current_schema_version(conn: psycopg.Connection) -> str:
    row = conn.execute("SELECT to_regclass('public.schema_migrations') AS t").fetchone()
    if row["t"] is None:
        return "none"
    row = conn.execute("SELECT version, dirty FROM schema_migrations LIMIT 1").fetchone()
    if row is None:
        return "none"
    v = f"{row['version']:04d}"
    return f"{v} (dirty)" if row["dirty"] else v


def migrate_up(cfg: Config, directory: Path | None = None, *, log=print) -> str:
    """未適用のマイグレーションを順に当てる。DDL 権限のあるユーザー(ppos_migrator)で実行する。"""
    directory = directory or default_migrations_dir()
    migrations = list_migrations(directory)
    with psycopg.connect(cfg.database_url, autocommit=True, row_factory=dict_row) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version bigint NOT NULL PRIMARY KEY, dirty boolean NOT NULL)")
        row = conn.execute("SELECT version, dirty FROM schema_migrations LIMIT 1").fetchone()
        if row and row["dirty"]:
            raise RuntimeError(f"マイグレーション {row['version']:04d} が途中で止まっています。DB管理担当の手順で直してください")
        current = row["version"] if row else 0
        for number, path in migrations:
            if number <= current:
                continue
            log(f"up {path.name}")
            conn.execute("DELETE FROM schema_migrations")
            conn.execute("INSERT INTO schema_migrations (version, dirty) VALUES (%s, true)", (number,))
            conn.execute(path.read_text(encoding="utf-8"))  # ファイル側が BEGIN/COMMIT を持つ
            conn.execute("UPDATE schema_migrations SET dirty = false")
            current = number
        return f"{current:04d}"
