"""使い方:
  python -m ppos_app [serve] [--port 8765]     ローカルサーバーを起動する
  python -m ppos_app migrate                    未適用のマイグレーションを当てる(DDL 権限のあるユーザーで)
  python -m ppos_app load-dummy <名前>          開発用 DB にダミーデータを入れる(部品・受注・カレンダーの上書きを置き換える)
  python -m ppos_app docs [--check]             app/docs/records-csv.md を作る / 一致を確かめる
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv.pop(0) if argv and not argv[0].startswith("-") else "serve"
    from .config import Config
    if cmd == "serve":
        from .server import main as serve
        serve(argv)
        return 0
    if cmd == "migrate":
        from .db import migrate_up
        print("schema version:", migrate_up(Config.from_env()))
        return 0
    if cmd == "load-dummy":
        from . import dummy
        from .db import Database
        ap = argparse.ArgumentParser(prog="ppos_app load-dummy")
        ap.add_argument("name", choices=dummy.NAMES)
        args = ap.parse_args(argv)
        with Database(Config.from_env()).tx() as conn:
            p = dummy.load_into(conn, dummy.load_request(args.name))
        print(f"loaded {args.name}. 計画の期間: {p['period_from']} 〜 {p['period_to']}")
        return 0
    if cmd == "docs":
        from .exports import render_markdown
        path = Path(__file__).resolve().parents[2] / "docs" / "records-csv.md"
        text = render_markdown()
        if "--check" in argv:
            ok = path.exists() and path.read_text(encoding="utf-8") == text
            print("ok" if ok else f"out of date: {path}")
            return 0 if ok else 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path}")
        return 0
    print(__doc__)
    return 2


sys.exit(main())
