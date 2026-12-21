"""Production frontend serving: static mount + SPA fallback + API precedence.

Uses a tiny in-process ASGI client so the suite needs no extra test
dependency (httpx/TestClient). All fixtures are synthetic.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI

from backend import main


def _get(app, path):
    """Minimal ASGI GET; returns (status, headers dict, body bytes)."""
    scope = {
        "type": "http", "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": b"", "root_path": "",
        "headers": [(b"host", b"testserver")],
        "client": ("testclient", 50000), "server": ("testserver", 80),
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in messages
                  if m["type"] == "http.response.start")
    headers = {
        k.decode().lower(): v.decode()
        for m in messages if m["type"] == "http.response.start"
        for k, v in m.get("headers", [])
    }
    body = b"".join(m.get("body", b"") for m in messages
                    if m["type"] == "http.response.body")
    return status, headers, body


def _dist(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spendlens-app</html>")
    (dist / "assets" / "app.js").write_text("console.log('example')")
    return dist


def _app_with_frontend(tmp_path):
    app = FastAPI()

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    assert main.mount_frontend(app, str(_dist(tmp_path))) is True
    return app


def test_mount_frontend_without_build_returns_false(tmp_path):
    app = FastAPI()
    assert main.mount_frontend(app, str(tmp_path / "missing")) is False


def test_static_asset_is_served(tmp_path):
    status, headers, body = _get(_app_with_frontend(tmp_path), "/assets/app.js")
    assert status == 200
    assert b"example" in body
    assert "javascript" in headers["content-type"]


def test_spa_fallback_serves_index_for_client_routes(tmp_path):
    app = _app_with_frontend(tmp_path)
    for path in ("/transactions", "/cards/example-card"):
        status, headers, body = _get(app, path)
        assert status == 200
        assert body == b"<html>spendlens-app</html>"
        assert headers["cache-control"] == "no-cache"


def test_api_routes_take_precedence_over_static_mount(tmp_path):
    status, _, body = _get(_app_with_frontend(tmp_path), "/api/ping")
    assert status == 200
    assert json.loads(body) == {"ok": True}


def test_unknown_api_path_is_json_404_not_spa(tmp_path):
    status, headers, body = _get(_app_with_frontend(tmp_path), "/api/nope")
    assert status == 404
    assert "application/json" in headers["content-type"]
    assert json.loads(body) == {"detail": "Not Found"}


def test_root_is_api_info_when_frontend_serving_off(monkeypatch):
    monkeypatch.delenv("SPENDLENS_SERVE_FRONTEND", raising=False)
    assert main.root() == {
        "name": "SpendLens API", "version": "1.0", "docs": "/docs",
    }


def test_root_serves_index_when_frontend_serving_on(tmp_path, monkeypatch):
    monkeypatch.setenv("SPENDLENS_SERVE_FRONTEND", "1")
    monkeypatch.setenv("FRONTEND_DIST", str(_dist(tmp_path)))
    response = main.root()
    assert response.path.endswith("index.html")
    assert response.headers["cache-control"] == "no-cache"
