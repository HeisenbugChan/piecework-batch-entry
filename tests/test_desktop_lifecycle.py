"""Desktop lifecycle tests: health app_id, port fallback, headless log, loopback PIN, shutdown."""

from __future__ import annotations

import json
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
import run as run_mod
from app.config import APP_ID, Settings
from app.main import create_app
from tests.test_phase2 import FakeUpstream


def _make_app(tmp_path: Path, *, port: int = 8765, pin: str = "246810"):
    cfg = Settings(
        host="0.0.0.0",
        port=port,
        upstream_base_url="https://wage-api.example.com",
        access_pin=pin,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        static_dir=Path(__file__).resolve().parent.parent / "app" / "static",
    )
    return create_app(cfg, upstream_client=FakeUpstream()), cfg


def _start_health_server(payload: dict | None, status: int = 200) -> tuple[ThreadingHTTPServer, int]:
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/health" and payload is not None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_health_endpoints_return_unique_app_id_and_port(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path, port=18765)
    with TestClient(app) as client:
        for endpoint in ("/api/health", "/api/local/health"):
            res = client.get(endpoint)
            assert res.status_code == 200
            body = res.json()
            assert body["ok"] is True
            assert body["app_id"] == APP_ID
            assert body["phase"] == 4
            assert body["port"] == cfg.port


def test_shutdown_requires_pin_guards_busy_and_clears_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exit_calls: list[float] = []
    monkeypatch.setattr(main_mod, "_schedule_process_exit", lambda delay=0.4: exit_calls.append(delay))

    app, _cfg = _make_app(tmp_path, pin="135790")
    with TestClient(app) as client:
        # 1. Unauthorized LAN client cannot shut down server
        r_unauth = client.post("/api/shutdown")
        assert r_unauth.status_code == 401

        # 2. Verify PIN & login upstream
        assert client.post("/api/local/pin/verify", json={"pin": "135790"}).status_code == 200
        assert (
            client.post(
                "/api/local/auth/login",
                json={"phone": "13800138000", "password": "secret-pass-test"},
            ).status_code
            == 200
        )

        # 3. Busy submitter returns 409 and does NOT trigger exit
        monkeypatch.setattr(app.state.submitter, "is_busy", lambda: True)
        r_busy = client.post("/api/shutdown")
        assert r_busy.status_code == 409
        assert exit_calls == []

        # 4. Idle submitter clears credentials and schedules exit
        monkeypatch.setattr(app.state.submitter, "is_busy", lambda: False)
        r_ok = client.post("/api/shutdown")
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True
        assert exit_calls == [0.4]

        # Session cleared immediately
        r_sess = client.get("/api/local/session")
        assert r_sess.status_code == 200
        assert r_sess.json()["logged_in"] is False


@pytest.mark.asyncio
async def test_loopback_auto_unlock_and_qr_pin_without_disk_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, cfg = _make_app(tmp_path, pin="975310")

    # Non-loopback LAN IP stays gated (even with spoofed Host header)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.168.1.99", 51000)),
        base_url="http://127.0.0.1:8765",
    ) as lan_client:
        r_lan = await lan_client.get("/api/local/pin/status")
        assert r_lan.status_code == 200
        assert r_lan.headers.get("cache-control") == "no-store"
        assert r_lan.json() == {"verified": False}
        assert "helper_pin_session" not in lan_client.cookies
        r_lan_net = await lan_client.get("/api/local/network-info")
        assert r_lan_net.status_code == 401

    # Loopback IP with malicious Host header (DNS rebinding) is rejected
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 51001)),
        base_url="http://evil.com:8765",
    ) as rebind_client:
        r_rebind = await rebind_client.get("/api/local/pin/status")
        assert r_rebind.status_code == 200
        assert r_rebind.json() == {"verified": False}

    # Loopback IPv4 with local Host auto-unlocks and returns PIN in network-info
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 51002)),
        base_url="http://127.0.0.1:8765",
    ) as local_client:
        r_local = await local_client.get("/api/local/pin/status")
        assert r_local.status_code == 200
        assert r_local.headers.get("cache-control") == "no-store"
        assert r_local.json() == {"verified": True}
        assert "helper_pin_session" in local_client.cookies

        r_net = await local_client.get("/api/local/network-info")
        assert r_net.status_code == 200
        assert r_net.json()["access_pin"] == "975310"

    # Cookie-less direct loopback request still passes require_pin
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 51004)),
        base_url="http://127.0.0.1:8765",
    ) as cookieless_client:
        r_direct = await cookieless_client.get("/api/local/network-info")
        assert r_direct.status_code == 200
        assert r_direct.json()["access_pin"] == "975310"

    # IPv4-mapped IPv6 ::ffff:127.0.0.1 and ::1 auto-unlock
    for addr, base in [("::ffff:127.0.0.1", "http://127.0.0.1:8765"), ("::1", "http://[::1]:8765")]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(addr, 51003)),
            base_url=base,
        ) as v6_client:
            r_v6 = await v6_client.get("/api/local/pin/status")
            assert r_v6.status_code == 200
            assert r_v6.json() == {"verified": True}

    # Local machine adapter IP (e.g. Windows TUN 172.18.0.1) + local Host auto-unlocks
    monkeypatch.setattr(main_mod, "_get_local_machine_ips", lambda: {"127.0.0.1", "::1", "172.18.0.1"})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("172.18.0.1", 51005)),
        base_url="http://127.0.0.1:8765",
    ) as tun_client:
        r_tun = await tun_client.get("/api/local/pin/status")
        assert r_tun.status_code == 200
        assert r_tun.json() == {"verified": True}

    # One-time local_token on GET / sets cookie & redirects, invalid token does not
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.168.1.99", 51006)),
        base_url="http://127.0.0.1:8765",
        follow_redirects=False,
    ) as tok_client:
        r_bad_tok = await tok_client.get("/?local_token=wrong-token")
        assert r_bad_tok.status_code == 200
        assert "helper_pin_session" not in tok_client.cookies

        r_ok_tok = await tok_client.get(f"/?local_token={cfg.local_launch_token}")
        assert r_ok_tok.status_code == 302
        assert r_ok_tok.headers.get("location") == "/"
        assert "helper_pin_session" in tok_client.cookies

    # PIN and launch token must never be written to logs/, data/, or state/
    for folder in (cfg.logs_dir, cfg.data_dir, tmp_path / "state"):
        if folder and folder.exists():
            for p in folder.glob("*"):
                if p.is_file():
                    text = p.read_text(encoding="utf-8")
                    assert cfg.access_pin not in text
                    assert cfg.local_launch_token not in text


def test_setup_headless_streams_redirects_and_rotates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Attached console returns False and does not create state/app.log
    assert run_mod._setup_headless_streams(tmp_path) is False
    assert not (tmp_path / "state" / "app.log").exists()

    # 2. Seed oversized state/app.log (> 2 MB) and simulate --noconsole None streams
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    log_path = state_dir / "app.log"
    log_path.write_bytes(b"x" * (2 * 1024 * 1024 + 64))

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    assert run_mod._setup_headless_streams(tmp_path) is True
    assert (state_dir / "app.log.old").exists()
    assert sys.stdout is not None and sys.stderr is not None
    print("headless-log-line", flush=True)
    sys.stdout.close()
    assert "headless-log-line" in log_path.read_text(encoding="utf-8")


def test_resolve_listen_port_handles_free_same_app_and_conflict() -> None:
    # 1. Free port -> returns (preferred, False)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]
    assert run_mod.resolve_listen_port("127.0.0.1", free_port) == (free_port, False)

    # 2. Same app running -> returns (port, True) even when bind host is 0.0.0.0
    same_srv, same_port = _start_health_server({"ok": True, "app_id": APP_ID})
    try:
        assert run_mod.resolve_listen_port("0.0.0.0", same_port) == (same_port, True)
        assert run_mod.resolve_listen_port("127.0.0.1", same_port) == (same_port, True)
    finally:
        same_srv.shutdown()
        same_srv.server_close()

    # 3. Different app (e.g. other-local-app) -> falls back to next free port
    other_srv, other_port = _start_health_server({"ok": True, "app_id": "other-local-app"})
    try:
        chosen, already = run_mod.resolve_listen_port("0.0.0.0", other_port, max_scan=20)
        assert already is False
        assert other_port < chosen <= other_port + 20
    finally:
        other_srv.shutdown()
        other_srv.server_close()


def test_packaging_and_frontend_shutdown_markers() -> None:
    root = Path(__file__).resolve().parent.parent
    spec_text = (root / "build_win.spec").read_text(encoding="utf-8")
    assert "console=False" in spec_text
    assert 'collect_all("pydantic")' in spec_text
    assert 'collect_all("pydantic_core")' in spec_text

    bat_raw = (root / "build_win.bat").read_bytes()
    assert not bat_raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in bat_raw
    assert b"\n" not in bat_raw.replace(b"\r\n", b"")
    bat_text = bat_raw.decode("utf-8")
    assert not re.search(r"(?im)^\s*if\b.*\(\s*$", bat_text)

    js_text = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "/api/shutdown" in js_text
    assert "退出助手" in js_text
