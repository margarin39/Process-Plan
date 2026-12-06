"""ローカルサーバー(アプリ API、contracts/app-api/openapi.yaml v0.2.0)。

- 127.0.0.1 だけで待ち受ける(_common.md 14)。標準ライブラリの http.server を使う(同梱しやすく、外部へ接続しない)。
- 応答の形は契約に従う。エラーは常に {"error": {code, message, ...}}。
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import re
import sys
from datetime import date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import psycopg

from . import API_VERSION, __version__, exports, masters, plans
from .config import Config
from .db import Database
from .engine import Engine
from .errors import ApiError, not_found
from .validation import parse_date, query_bool, query_date, query_int

LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8765
PREFIX = "/api/v1"
MAX_BODY = 1024 * 1024
log = logging.getLogger("ppos_app")


def _default(o):
    if isinstance(o, datetime):
        return o.isoformat()
    if isinstance(o, date):
        return o.isoformat()
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(type(o))


def dumps(body) -> bytes:
    return json.dumps(body, ensure_ascii=False, default=_default).encode("utf-8")


class App:
    """ルーティングとユースケースの呼び出し。HTTP の細部から切り離してテストしやすくする。"""

    def __init__(self, cfg: Config, db: Database | None = None, engine: Engine | None = None):
        self.cfg = cfg
        self.db = db or Database(cfg)
        self.engine = engine or Engine(cfg.engine_cmd, cfg.engine_timeout_s)
        R = self._route
        self.routes = [
            R("GET", r"/health", self.health),
            R("GET", r"/parts", self.list_parts), R("POST", r"/parts", self.create_part),
            R("GET", r"/parts/(\d+)", self.get_part), R("PATCH", r"/parts/(\d+)", self.update_part),
            R("DELETE", r"/parts/(\d+)", self.delete_part),
            R("GET", r"/orders", self.list_orders), R("POST", r"/orders", self.create_order),
            R("GET", r"/orders/(\d+)", self.get_order), R("PATCH", r"/orders/(\d+)", self.update_order),
            R("DELETE", r"/orders/(\d+)", self.delete_order),
            R("GET", r"/calendar", self.get_calendar),
            R("PUT", r"/calendar/([^/]+)", self.set_override), R("DELETE", r"/calendar/([^/]+)", self.clear_override),
            R("GET", r"/holidays", self.list_holidays),
            R("PUT", r"/holidays/([^/]+)", self.upsert_holiday), R("DELETE", r"/holidays/([^/]+)", self.delete_holiday),
            R("GET", r"/settings/plant", self.get_plant), R("PUT", r"/settings/plant", self.put_plant),
            R("GET", r"/settings/pricing", self.get_pricing), R("PUT", r"/settings/pricing", self.put_pricing),
            R("GET", r"/plans", self.list_plans), R("POST", r"/plans", self.create_plan),
            R("GET", r"/plans/(\d+)", self.get_plan),
            R("GET", r"/plans/(\d+)/adjustments", self.list_adjustments),
            R("POST", r"/plans/(\d+)/adjustments", self.create_adjustment),
            R("POST", r"/plans/(\d+)/adjustments/preview", self.preview_adjustment),
            R("POST", r"/plans/(\d+)/confirm", self.confirm),
            R("POST", r"/plans/(\d+)/replan", self.replan),
            R("POST", r"/plans/(\d+)/notes", self.add_note),
            R("GET", r"/exports/records\.zip", self.export_records),
        ]

    @staticmethod
    def _route(method, pattern, fn):
        return method, re.compile(pattern + "$"), fn

    def handle(self, method: str, path: str, query: dict, body) -> tuple[int, object, str]:
        """(status, body, content_type) を返す。body が bytes ならそのまま送る。"""
        try:
            matched = False
            for m, rx, fn in self.routes:
                mm = rx.match(path)
                if not mm:
                    continue
                matched = True
                if m == method:
                    return fn(query, body, *mm.groups())
            if matched:
                return 405, {"error": {"code": "NOT_FOUND", "message": "この操作はできません"}}, "json"
            raise not_found("ページ")
        except ApiError as e:
            return e.status, e.body(), "json"
        except psycopg.OperationalError:
            log.exception("database unavailable")
            return 500, {"error": {"code": "INTERNAL", "message": "データベースに接続できません。PC を再起動しても直らなければ担当者に知らせてください"}}, "json"
        except Exception:  # noqa: BLE001
            log.exception("internal error")
            return 500, {"error": {"code": "INTERNAL", "message": "内部エラーが起きました。担当者に知らせてください"}}, "json"

    def _tx(self, fn, *args):
        with self.db.tx() as conn:
            return fn(conn, *args)

    @staticmethod
    def _day(s: str) -> date:
        d = parse_date(unquote(s))
        if d is None:
            raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります",
                           fields=[{"field": "date", "message": "日付は YYYY-MM-DD で指定してください"}])
        return d

    @staticmethod
    def _page(q):
        return query_int(q, "limit", default=50, minimum=1, maximum=500), query_int(q, "offset", default=0, minimum=0)

    # --- system ---
    def health(self, q, b):
        return 200, {"status": "ok", "app_version": __version__, "engine_version": self.engine.version(),
                     "schema_version": self.db.schema_version(), "api_version": API_VERSION}, "json"

    # --- parts ---
    def list_parts(self, q, b):
        limit, offset = self._page(q)
        return 200, self._tx(lambda c: masters.list_parts(c, limit=limit, offset=offset, q=q.get("q"),
                                                          include_inactive=query_bool(q, "include_inactive", default=False))), "json"

    def create_part(self, q, b):
        return 201, self._tx(masters.create_part, b), "json"

    def get_part(self, q, b, pid):
        return 200, self._tx(masters.get_part, int(pid)), "json"

    def update_part(self, q, b, pid):
        return 200, self._tx(masters.update_part, int(pid), b), "json"

    def delete_part(self, q, b, pid):
        self._tx(masters.delete_part, int(pid))
        return 204, None, "json"

    # --- orders ---
    def list_orders(self, q, b):
        limit, offset = self._page(q)
        return 200, self._tx(lambda c: masters.list_orders(
            c, limit=limit, offset=offset, status=q.get("status"), due_from=query_date(q, "due_from", required=False),
            due_to=query_date(q, "due_to", required=False))), "json"

    def create_order(self, q, b):
        return 201, self._tx(masters.create_order, b), "json"

    def get_order(self, q, b, oid):
        return 200, self._tx(masters.get_order, int(oid)), "json"

    def update_order(self, q, b, oid):
        return 200, self._tx(masters.update_order, int(oid), b), "json"

    def delete_order(self, q, b, oid):
        self._tx(masters.delete_order, int(oid))
        return 204, None, "json"

    # --- calendar ---
    def get_calendar(self, q, b):
        start, end = query_date(q, "from"), query_date(q, "to")
        masters.check_range(start, end)
        plan_id = query_int(q, "plan_id", default=0, minimum=1) if q.get("plan_id") is not None else None

        def run(conn):
            pours = plans.calendar_pours(conn, start, end, plan_id)
            return {"days": masters.get_calendar_days(conn, start, end, pours)}
        return 200, self._tx(run), "json"

    def _one_day(self, conn, d: date) -> dict:
        return masters.get_calendar_days(conn, d, d, plans.calendar_pours(conn, d, d, None))[0]

    def set_override(self, q, b, d):
        day = self._day(d)

        def run(conn):
            masters.set_calendar_override(conn, day, b)
            return self._one_day(conn, day)
        return 200, self._tx(run), "json"

    def clear_override(self, q, b, d):
        day = self._day(d)

        def run(conn):
            masters.clear_calendar_override(conn, day)
            return self._one_day(conn, day)
        return 200, self._tx(run), "json"

    def list_holidays(self, q, b):
        year = query_int(q, "year", default=-1, minimum=2026, maximum=2100) if q.get("year") is not None else None
        if year is None:
            raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります", fields=[{"field": "year", "message": "必須です"}])
        return 200, self._tx(masters.list_holidays, year), "json"

    def upsert_holiday(self, q, b, d):
        return 200, self._tx(masters.upsert_holiday, self._day(d), b), "json"

    def delete_holiday(self, q, b, d):
        self._tx(masters.delete_holiday, self._day(d))
        return 204, None, "json"

    # --- settings ---
    def get_plant(self, q, b):
        return 200, self._tx(masters.get_plant_settings), "json"

    def put_plant(self, q, b):
        return 200, self._tx(masters.update_plant_settings, b), "json"

    def get_pricing(self, q, b):
        return 200, self._tx(masters.get_pricing), "json"

    def put_pricing(self, q, b):
        return 200, self._tx(masters.update_pricing, b), "json"

    # --- plans ---
    def list_plans(self, q, b):
        limit, offset = self._page(q)
        return 200, self._tx(lambda c: plans.list_plans(c, limit=limit, offset=offset)), "json"

    def create_plan(self, q, b):
        return 201, plans.create_plan(self.db, self.engine, self.cfg, b), "json"

    def get_plan(self, q, b, pid):
        return 200, self._tx(plans.get_plan, int(pid)), "json"

    def list_adjustments(self, q, b, pid):
        return 200, self._tx(plans.list_adjustments, int(pid)), "json"

    def create_adjustment(self, q, b, pid):
        return 201, plans.create_adjustment(self.db, self.engine, int(pid), b), "json"

    def preview_adjustment(self, q, b, pid):
        return 200, plans.preview_adjustment(self.db, self.engine, int(pid), b), "json"

    def confirm(self, q, b, pid):
        return 200, plans.confirm_plan(self.db, int(pid), b), "json"

    def replan(self, q, b, pid):
        return 201, plans.replan(self.db, self.engine, self.cfg, int(pid), b), "json"

    def add_note(self, q, b, pid):
        return 201, self._tx(plans.add_note, int(pid), b), "json"

    def export_records(self, q, b):
        start, end = query_date(q, "from"), query_date(q, "to")
        masters.check_range(start, end, max_days=3700)
        return 200, self._tx(exports.build_zip, start, end), "zip"


class Handler(BaseHTTPRequestHandler):
    app: App  # make_server で設定する
    server_version = "ppos-app"

    def _send(self, status: int, body, kind: str, headers: dict | None = None) -> None:
        if status == 204 or body is None:
            data, ctype = b"", None
        elif kind == "zip":
            data, ctype = body, "application/zip"
        elif kind == "raw":
            data, ctype = body, (headers or {}).pop("Content-Type", "application/octet-stream")
        else:
            data, ctype = dumps(body), "application/json; charset=utf-8"
        self.send_response(status)
        if ctype:
            self.send_header("Content-Type", ctype)
        if kind == "zip":
            self.send_header("Content-Disposition", 'attachment; filename="records.zip"')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _dispatch(self, method: str) -> None:
        url = urlsplit(self.path)
        if not url.path.startswith(PREFIX + "/") and method == "GET":
            return self._static(url.path)
        if not url.path.startswith(PREFIX + "/"):
            return self._send(404, {"error": {"code": "NOT_FOUND", "message": "見つかりません"}}, "json")
        query = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        body = None
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._send(413, {"error": {"code": "VALIDATION_ERROR", "message": "送られたデータが大きすぎます"}}, "json")
        if length:
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._send(422, {"error": {"code": "VALIDATION_ERROR", "message": "JSON を読めません"}}, "json")
        status, out, kind = self.app.handle(method, url.path[len(PREFIX):], query, body)
        self._send(status, out, kind)

    def _static(self, path: str) -> None:
        root = self.app.cfg.ui_dir
        if root is None:
            return self._send(404, {"error": {"code": "NOT_FOUND", "message": "見つかりません"}}, "json")
        root = root.resolve()
        target = (root / unquote(path).lstrip("/")).resolve()
        if root not in target.parents and target != root:
            return self._send(404, {"error": {"code": "NOT_FOUND", "message": "見つかりません"}}, "json")
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            target = root / "index.html"
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), "raw", {"Content-Type": ctype})

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        log.info("%s - %s", self.address_string(), format % args)


def make_server(port: int = DEFAULT_PORT, app: App | None = None) -> ThreadingHTTPServer:
    app = app or App(Config.from_env())
    handler = type("BoundHandler", (Handler,), {"app": app})
    return ThreadingHTTPServer((LOOPBACK, port), handler)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="ProcessPlanningOS local server")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    srv = make_server(args.port)
    print(f"listening on http://{LOOPBACK}:{srv.server_address[1]}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
