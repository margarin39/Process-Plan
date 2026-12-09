"""ローカルサーバーの起動と、画面を開くこと(利用者の権限で動く)。"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from .layout import IS_WINDOWS, AppConfig, Layout

log = logging.getLogger("ppos_setup")


def url(cfg: AppConfig) -> str:
    return f"http://127.0.0.1:{cfg.app_port}/"


def health(cfg: AppConfig, timeout: float = 2.0) -> dict | None:
    """ローカルサーバーの /api/v1/health。応答がなければ None。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{cfg.app_port}/api/v1/health", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def load_config(lay: Layout) -> AppConfig:
    cfg = AppConfig.load(lay.app_ini)
    if cfg is None:
        raise SystemExit(f"設定ファイルがありません: {lay.app_ini}。インストールをやり直してください。")
    return cfg


def _setup_logging(lay: Layout) -> None:
    try:
        lay.logs_dir.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.handlers.RotatingFileHandler(
            lay.logs_dir / "server.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler(sys.stderr) if sys.stderr else logging.NullHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def serve(lay: Layout) -> int:
    """ローカルサーバーをこのプロセスで動かす。すでに動いていれば何もしない。"""
    cfg = load_config(lay)
    _setup_logging(lay)
    if health(cfg):
        log.info("すでに動いています: %s", url(cfg))
        return 0
    os.environ["PPOS_DATABASE_URL"] = cfg.conninfo()
    os.environ["PPOS_MIGRATIONS_DIR"] = str(lay.migrations_dir)
    os.environ["PPOS_UI_DIR"] = str(lay.ui_dir)
    os.environ.pop("PPOS_ENGINE", None)
    from ppos_app.config import Config
    from ppos_app.server import App, make_server
    app_cfg = Config.from_env()
    # 空白を含むパス(C:\Program Files\...)をそのまま渡すため、環境変数 PPOS_ENGINE を経由しない
    app_cfg.engine_cmd = [str(lay.engine)]
    try:
        srv = make_server(cfg.app_port, App(app_cfg))
    except OSError as e:
        log.error("ポート %s で待ち受けられません: %s", cfg.app_port, e)
        return 1
    log.info("listening on %s", url(cfg))
    try:
        srv.serve_forever()
    finally:
        srv.server_close()
    return 0


def start_background(lay: Layout) -> None:
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe") if IS_WINDOWS else py
    if not pyw.exists():
        pyw = py
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "close_fds": True, "cwd": str(lay.app_dir)}
    if IS_WINDOWS:
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                                   | subprocess.CREATE_NO_WINDOW)
    else:
        kwargs["start_new_session"] = True
    args = [str(pyw), "-m", "ppos_setup", "--app-dir", str(lay.app_dir), "--data-dir", str(lay.data_dir), "serve"]
    if lay.pg_bin_override:
        args[3:3] = ["--pg-bin", str(lay.pg_bin_override)]
    subprocess.Popen(args, **kwargs)


def ensure_running(lay: Layout, timeout_s: float = 60) -> AppConfig:
    cfg = load_config(lay)
    if health(cfg):
        return cfg
    start_background(lay)
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if health(cfg):
            return cfg
        time.sleep(0.5)
    raise RuntimeError(f"ローカルサーバーが起動しません。{lay.logs_dir / 'server.log'} を見てください。")


def open_browser(target: str) -> None:
    if IS_WINDOWS:
        try:
            # Edge で開く(README: 画面は Edge)。なければ既定のブラウザ
            os.startfile("microsoft-edge:" + target)  # type: ignore[attr-defined]
            return
        except OSError:
            os.startfile(target)  # type: ignore[attr-defined]
            return
    import webbrowser
    webbrowser.open(target)


def message_box(text: str) -> None:
    if IS_WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "ProcessPlanningOS", 0x10)
    else:
        print(text, file=sys.stderr)


def open_ui(lay: Layout) -> int:
    try:
        cfg = ensure_running(lay)
    except Exception as e:  # noqa: BLE001 - 利用者に見せる
        message_box(str(e))
        return 1
    open_browser(url(cfg))
    return 0
