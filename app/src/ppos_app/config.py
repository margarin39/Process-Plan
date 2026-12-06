"""設定。環境変数から読む(パスワードはリポジトリに置かない: _common.md 13)。

| 環境変数 | 既定 | 内容 |
|---|---|---|
| PPOS_DATABASE_URL | (なし。libpq の PGHOST などを使う) | PostgreSQL の接続文字列 |
| PPOS_ENGINE | ppos-engine | エンジンの実行ファイル |
| PPOS_ENGINE_TIMEOUT_S | 120 | エンジン1回の待ち時間の上限(秒) |
| PPOS_MAX_ITERATIONS | 10000000 | エンジンの改善の反復回数(E2 の推奨値。上限の規模で約 2 秒) |
| PPOS_RANDOM_SEED | 12345 | エンジンの乱数の種(固定) |
| PPOS_TIMEZONE | Asia/Tokyo | 記録の日付(出力の期間)を決めるタイムゾーン |
"""
from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

# 目的関数の重み(オーナー確定 2026-12-05: 未充足 ≫ 遅れ ≫ 余り)
DEFAULT_WEIGHTS = {"unfilled": 1000000, "lateness": 1000, "remainder": 1}


@dataclass
class Config:
    database_url: str = ""
    engine_cmd: list[str] = field(default_factory=lambda: ["ppos-engine"])
    engine_timeout_s: float = 120.0
    max_iterations: int = 10000000
    random_seed: int = 12345
    timezone: str = "Asia/Tokyo"
    weights: dict = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    ui_dir: Path | None = None

    @classmethod
    def from_env(cls) -> "Config":
        env = os.environ
        cfg = cls()
        cfg.database_url = env.get("PPOS_DATABASE_URL", "")
        if env.get("PPOS_ENGINE"):
            cfg.engine_cmd = shlex.split(env["PPOS_ENGINE"], posix=(os.name != "nt"))
        cfg.engine_timeout_s = float(env.get("PPOS_ENGINE_TIMEOUT_S", cfg.engine_timeout_s))
        cfg.max_iterations = int(env.get("PPOS_MAX_ITERATIONS", cfg.max_iterations))
        cfg.random_seed = int(env.get("PPOS_RANDOM_SEED", cfg.random_seed))
        cfg.timezone = env.get("PPOS_TIMEZONE", cfg.timezone)
        if env.get("PPOS_UI_DIR"):
            cfg.ui_dir = Path(env["PPOS_UI_DIR"])
        return cfg
