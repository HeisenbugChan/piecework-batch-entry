"""Phase 2 tests: PIN gate, shared auth, proxy bypass, atomic storage, ledger, and LAN QR."""

from __future__ import annotations

import concurrent.futures
import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.network_info import get_network_info
from app.storage import AtomicJsonStore, merge_remarks
from app.upstream import UpstreamAuthError, UpstreamClient


class FakeUpstream:
    """In-memory mock of authorized upstream endpoints (zero network calls)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.active_token = "MOCK_SECRET_TOKEN_SHOULD_NEVER_LEAK"

    async def aclose(self) -> None:
        return None

    async def login(self, phone: str, password: str) -> dict[str, Any]:
        self.calls.append(("login", phone))
        if password != "secret-pass-test":
            raise UpstreamAuthError("手机号或密码错误", status_code=401)
        return {
            "token": self.active_token,
            "user": {
                "id": 8,
                "phone": phone,
                "factory": "new",
                "role": "keeper",
                "status": "approved",
            },
        }

    async def logout(self, token: str) -> None:
        self.calls.append(("logout", token))

    async def me(self, token: str) -> dict[str, Any]:
        self.calls.append(("me", token))
        if token != self.active_token:
            raise UpstreamAuthError("登录失效", status_code=401)
        return {
            "id": 8,
            "phone": "13800138000",
            "factory": "workshop_a",
            "role": "keeper",
            "status": "approved",
        }

    async def get_options_form(self, token: str) -> dict[str, Any]:
        self.calls.append(("options", token))
        return {
            "role_key": "workshop_keeper",
            "role_label": "一车间库管",
            "factory": "workshop_a",
            "role": "keeper",
            "allow_types": ["production", "loading"],
            "options": {
                "shifts": ["一车间甲班", "一车间乙班"],
                "machine_models": ["1-4号机", "5-9号机"],
                "worker_names": ["张伟", "李强", "王磊"],
                "leader_names": [],
            },
            "products": {
                "production": [{"name": "A100标准品/吨", "unit_price": 57.5}],
                "loading": [{"name": "成品库装卸费：装货8元/吨", "unit_price": 8.0}],
            },
        }

    async def get_records_mine(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> list[dict[str, Any]]:
        self.calls.append(("mine", work_date, shift, product))
        return [
            {
                "batch_id": "abc12345",
                "work_date": work_date,
                "worker_type": "production",
                "worker_names": ["张伟", "李强"],
                "shift": "一车间甲班",
                "machine_model": "1-4号机",
                "production_product": "A100标准品/吨",
                "unit_price": 57.5,
                "total_tonnage": 10.0,
                "total_wage": 575.0,
                "worker_count": 2,
                "per_worker_tonnage": 5.0,
                "per_worker_wage": 287.5,
            }
        ]

    async def get_records_mine_summary(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> dict[str, Any]:
        self.calls.append(("summary", work_date, shift, product))
        return {
            "total_tonnage": 10.0,
            "total_wage": 575.0,
            "products": [
                {
                    "worker_type": "production",
                    "type_label": "生产工",
                    "product": "A100标准品/吨",
                    "tonnage": 10.0,
                    "wage": 575.0,
                }
            ],
        }


def _make_test_app(tmp_path: Path, pin: str = "123456"):
    cfg = Settings(
        host="127.0.0.1",
        port=8765,
        upstream_base_url="https://wage-api.example.com",
        access_pin=pin,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        static_dir=Path(__file__).resolve().parent.parent / "app" / "static",
    )
    fake = FakeUpstream()
    app = create_app(cfg, upstream_client=fake)
    return app, cfg, fake


def test_pin_gate_and_shared_session_no_secret_leak(tmp_path: Path) -> None:
    app, cfg, fake = _make_test_app(tmp_path, pin="246810")

    with TestClient(app) as pc_client, TestClient(app) as iphone_client:
        # 1. Protected routes reject before PIN unlock
        r = pc_client.get("/api/local/session")
        assert r.status_code == 401
        assert r.json()["detail"]["code"] == "PIN_REQUIRED"

        # 2. Wrong PIN rejected
        r_bad = pc_client.post("/api/local/pin/verify", json={"pin": "000000"})
        assert r_bad.status_code == 401

        # 3. Valid PIN sets HttpOnly cookie on PC & iPhone independently
        r_ok_pc = pc_client.post("/api/local/pin/verify", json={"pin": "246810"})
        assert r_ok_pc.status_code == 200
        assert "helper_pin_session" in pc_client.cookies

        r_ok_ios = iphone_client.post("/api/local/pin/verify", json={"pin": "246810"})
        assert r_ok_ios.status_code == 200

        # 4. PC logs in -> iPhone immediately shares login state without password
        r_login = pc_client.post(
            "/api/local/auth/login",
            json={"phone": "13800138000", "password": "secret-pass-test"},
        )
        assert r_login.status_code == 200
        login_json = r_login.json()
        assert login_json["logged_in"] is True
        assert login_json["user"]["phone"] == "138****8000"
        assert fake.active_token not in r_login.text
        assert "secret-pass-test" not in r_login.text

        r_ios_sess = iphone_client.get("/api/local/session?verify=1")
        assert r_ios_sess.status_code == 200
        ios_json = r_ios_sess.json()
        assert ios_json["logged_in"] is True
        assert ios_json["role_label"] == "一车间库管"
        assert fake.active_token not in r_ios_sess.text

        # 5. Ledger queries forward explicit work_date
        r_ledger = iphone_client.get("/api/local/records/mine?work_date=2026-12-03")
        assert r_ledger.status_code == 200
        assert r_ledger.json()["work_date"] == "2026-12-03"
        assert ("mine", "2026-12-03", "", "") in fake.calls
        assert ("summary", "2026-12-03", "", "") in fake.calls

        # Invalid date rejected cleanly
        r_bad_date = iphone_client.get("/api/local/records/mine?work_date=2026-10-99")
        assert r_bad_date.status_code == 422

        # 6. Logout from PC clears shared memory session for iPhone too
        r_out = pc_client.post("/api/local/auth/logout")
        assert r_out.status_code == 200
        r_ios_after = iphone_client.get("/api/local/session")
        assert r_ios_after.json()["logged_in"] is False

    # 7. Ensure zero token/password/PIN written to logs or data files
    for p in list((tmp_path / "logs").glob("*")) + list((tmp_path / "data").glob("*")):
        text = p.read_text(encoding="utf-8")
        assert fake.active_token not in text
        assert "secret-pass-test" not in text
        assert cfg.access_pin not in text


def test_groups_and_pinned_crud(tmp_path: Path) -> None:
    app, _, _ = _make_test_app(tmp_path, pin="111222")
    with TestClient(app) as client:
        client.post("/api/local/pin/verify", json={"pin": "111222"})

        r_create = client.post(
            "/api/local/groups",
            json={"name": "一车间甲班常用", "worker_names": ["张伟", "李强", "张伟"]},
        )
        assert r_create.status_code == 200
        gid = r_create.json()["group"]["id"]
        assert r_create.json()["group"]["worker_names"] == ["张伟", "李强"]

        r_upd = client.put(
            f"/api/local/groups/{gid}",
            json={"name": "一车间甲班7人", "worker_names": ["张伟", "王磊"]},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["group"]["name"] == "一车间甲班7人"

        r_pin = client.put(
            "/api/local/pinned",
            json={"worker_type": "production", "products": ["A100标准品/吨"]},
        )
        assert r_pin.status_code == 200
        assert r_pin.json()["production"] == ["A100标准品/吨"]
        assert r_pin.json()["loading"] == []

        r_del = client.delete(f"/api/local/groups/{gid}")
        assert r_del.status_code == 200
        assert r_del.json()["groups"] == []


def test_atomic_json_store_concurrent_writes(tmp_path: Path) -> None:
    target = tmp_path / "concurrent.json"
    store = AtomicJsonStore(target, {"seq": []})

    def worker(idx: int) -> None:
        for j in range(10):
            store.update(lambda d: {"seq": [*d["seq"], f"{idx}-{j}"]})

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(worker, range(12)))

    data = json.loads(target.read_text(encoding="utf-8"))
    assert len(data["seq"]) == 120
    leftover_tmps = list(tmp_path.glob("*.tmp.*"))
    assert leftover_tmps == []


def test_merge_remarks_rule() -> None:
    assert merge_remarks("白班", "加急") == "白班 加急"
    assert merge_remarks("  白班  ", "") == "白班"
    assert merge_remarks("", " 60吨 44托 ") == "60吨 44托"
    assert merge_remarks("   ", None) == ""


@pytest.mark.asyncio
async def test_upstream_client_disables_env_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:19999")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:19999")
    monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:19999")
    client = UpstreamClient(base_url="https://wage-api.example.com")
    try:
        assert client._client.trust_env is False
    finally:
        await client.aclose()


def test_network_info_generates_urls_and_qr() -> None:
    info = get_network_info(8765, "https://wage-api.example.com")
    assert info["lan_url"].startswith("http://")
    assert info["lan_url"].endswith(":8765")
    assert ".local:8765" in info["mdns_url"]
    assert "<svg" in info["qr_svg"]


def test_native_telemetry_disabled_avoids_otel_get_logger_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import opentelemetry._logs as otel_logs

    def one_arg_stub(name: str):
        raise AssertionError(f"Should not invoke otel get_logger({name})")

    monkeypatch.setattr(otel_logs, "get_logger_provider", lambda: object())
    monkeypatch.setattr(otel_logs, "get_logger", one_arg_stub)

    app, _cfg, _fake = _make_test_app(tmp_path)
    if hasattr(app, "_native_telemetry"):
        assert app._native_telemetry.enabled() is False

    with TestClient(app) as client:
        res = client.get("/api/local/pin/status")
        assert res.status_code == 200
        assert res.json() == {"verified": False}
