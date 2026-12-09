"""python -m ppos_setup <install|uninstall|serve|open|status>(使い方は __init__.py)。"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import VERSION
from .layout import Layout, default_app_dir, default_data_dir


def _file_logger(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = path.open("a", encoding="utf-8")

    def log(msg: str) -> None:
        line = f"{dt.datetime.now().isoformat(timespec='seconds')} {msg}"
        f.write(line + "\n")
        f.flush()
        if sys.stdout:
            try:
                print(line, flush=True)
            except (OSError, UnicodeEncodeError):
                pass
    return log


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ppos_setup", description=f"ProcessPlanningOS setup {VERSION}")
    ap.add_argument("--app-dir", type=Path, default=None)
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--pg-bin", type=Path, default=None, help="開発・テスト用: PostgreSQL の bin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install")
    p.add_argument("--app-port", type=int)
    p.add_argument("--db-port", type=int)
    sub.add_parser("uninstall")
    sub.add_parser("serve")
    sub.add_parser("open")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    lay = Layout(app_dir=(args.app_dir or default_app_dir()).resolve(),
                 data_dir=(args.data_dir or default_data_dir()), pg_bin_override=args.pg_bin)

    if args.cmd in ("install", "uninstall"):
        from . import steps
        log = _file_logger(lay.logs_dir / f"{args.cmd}.log")
        log(f"=== ppos_setup {VERSION} {args.cmd}")
        try:
            if args.cmd == "install":
                steps.install(lay, log, app_port=args.app_port, db_port=args.db_port)
            else:
                steps.uninstall(lay, log)
        except Exception as e:  # noqa: BLE001 - ログに残して終了コードで返す
            import traceback
            log("失敗しました: " + str(e))
            log(traceback.format_exc())
            return 1
        return 0

    from . import launcher
    if args.cmd == "serve":
        return launcher.serve(lay)
    if args.cmd == "open":
        return launcher.open_ui(lay)
    if args.cmd == "status":
        cfg = launcher.load_config(lay)
        from .steps import pg_ready
        h = launcher.health(cfg)
        print(json.dumps({"setup_version": VERSION, "app_dir": str(lay.app_dir), "data_dir": str(lay.data_dir),
                          "db_port": cfg.db_port, "db_ready": pg_ready(lay, cfg.db_port),
                          "url": launcher.url(cfg), "health": h}, ensure_ascii=False, indent=2))
        return 0 if h and h.get("status") == "ok" else 3
    return 2


if __name__ == "__main__":
    sys.exit(main())
