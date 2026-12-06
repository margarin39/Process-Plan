import json
import threading
import urllib.request

from ppos_app import API_VERSION
from ppos_app.server import LOOPBACK, make_server


def test_health_matches_contract():
    srv = make_server(port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        host, port = srv.server_address
        assert host == LOOPBACK
        with urllib.request.urlopen(f"http://{LOOPBACK}:{port}/api/v1/health", timeout=5) as r:
            body = json.load(r)
        assert body["status"] == "ok"
        assert body["api_version"] == API_VERSION
        assert {"app_version", "engine_version", "schema_version"} <= body.keys()
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_version_matches_openapi():
    from pathlib import Path
    spec = (Path(__file__).resolve().parents[2] / "contracts" / "app-api" / "openapi.yaml").read_text(encoding="utf-8")
    assert f"version: {API_VERSION}" in spec
