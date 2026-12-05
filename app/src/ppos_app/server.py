"""骨組みのローカルサーバー。/api/v1/health だけを返す。

本実装のフレームワークはアプリ層担当が決める。どれを使っても次を守る:
- 127.0.0.1 だけで待ち受ける(_common.md 14)
- 応答の形は contracts/app-api/openapi.yaml に従う
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import API_VERSION, __version__

LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8765


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/v1/health":
            self._send_json(200, {
                "status": "ok",
                "app_version": __version__,
                "engine_version": "unknown",
                "schema_version": "unknown",
                "api_version": API_VERSION,
            })
            return
        self._send_json(404, {"error": {"code": "NOT_FOUND", "message": "見つかりません"}})

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass  # ログの出し方はアプリ層担当が決める


def make_server(port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((LOOPBACK, port), Handler)


def main() -> None:
    ap = argparse.ArgumentParser(description="ProcessPlanningOS local server (skeleton)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    srv = make_server(args.port)
    print(f"listening on http://{LOOPBACK}:{srv.server_address[1]}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
