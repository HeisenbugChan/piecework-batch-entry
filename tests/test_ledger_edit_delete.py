"""Regression tests for editing and deleting daily ledger records."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.upstream import UpstreamAuthError, UpstreamError
from tests.test_phase4 import StatefulMockUpstream


class EditableMockUpstream(StatefulMockUpstream):
    """StatefulMockUpstream extended with edit_record & delete_record."""

    def __init__(self) -> None:
        super().__init__()
        self.edit_calls: list[tuple[str, dict[str, Any]]] = []
        self.delete_calls: list[str] = []
        self.edit_delay: float = 0.0
        self.force_error: tuple[int, str] | None = None

    async def edit_record(
        self, token: str, batch_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if token != self.active_token:
            raise UpstreamAuthError("登录失效", status_code=401)
        if self.edit_delay > 0:
            await asyncio.sleep(self.edit_delay)
        if self.force_error:
            code, msg = self.force_error
            if code in (401, 403):
                raise UpstreamAuthError(msg, status_code=code)
            raise UpstreamError(msg, status_code=code)
        self.edit_calls.append((batch_id, dict(payload)))
        rec = next((r for r in self.db_records if r.get("batch_id") == batch_id), None)
        if not rec:
            raise UpstreamError("记录不存在", status_code=404)

        wtype = rec["worker_type"]
        rec["worker_names"] = list(payload["worker_names"])
        rec["worker_count"] = len(payload["worker_names"])
        rec["work_date"] = payload["work_date"]
        rec["remark"] = payload.get("remark", "")
        ton = Decimal(str(payload["tonnage"]))
        opts = await self.get_options_form(token)
        pname = (
            payload["production_product"]
            if wtype == "production"
            else payload["loading_product"]
        )
        prod_obj = next(
            (p for p in opts["products"][wtype] if p["name"] == pname),
            {"unit_price": rec["unit_price"]},
        )
        up = Decimal(str(prod_obj["unit_price"]))
        tot_w = (ton * up).quantize(Decimal("0.01"))
        rec["unit_price"] = float(up)
        rec["total_tonnage"] = float(ton)
        rec["total_wage"] = float(tot_w)
        rec["per_worker_tonnage"] = float((ton / Decimal(rec["worker_count"])).quantize(Decimal("0.0001")))
        rec["per_worker_wage"] = float((tot_w / Decimal(rec["worker_count"])).quantize(Decimal("0.01")))
        if wtype == "production":
            rec["shift"] = payload["shift"]
            rec["machine_model"] = payload.get("machine_model", "")
            rec["production_product"] = pname
        else:
            rec["load_unload"] = payload["load_unload"]
            rec["loading_product"] = pname
        return {"ok": True, "batch_id": batch_id}

    async def delete_record(self, token: str, batch_id: str) -> dict[str, Any]:
        if token != self.active_token:
            raise UpstreamAuthError("登录失效", status_code=401)
        if self.force_error:
            code, msg = self.force_error
            if code in (401, 403):
                raise UpstreamAuthError(msg, status_code=code)
            raise UpstreamError(msg, status_code=code)
        self.delete_calls.append(batch_id)
        before = len(self.db_records)
        self.db_records = [r for r in self.db_records if r.get("batch_id") != batch_id]
        if len(self.db_records) == before:
            raise UpstreamError("记录不存在", status_code=404)
        return {"ok": True}


def _make_edit_app(tmp_path: Path, mock: EditableMockUpstream):
    cfg = Settings(
        host="127.0.0.1",
        port=8765,
        upstream_base_url="https://wage-api.example.com",
        access_pin="654321",
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        static_dir=Path(__file__).resolve().parent.parent / "app" / "static",
    )
    return create_app(cfg, upstream_client=mock)


def _auth_client(client: TestClient) -> None:
    assert client.post("/api/local/pin/verify", json={"pin": "654321"}).status_code == 200
    assert (
        client.post(
            "/api/local/auth/login",
            json={"phone": "13800138000", "password": "secret-pass-test"},
        ).status_code
        == 200
    )


def _seed_legacy_and_loading(mock: EditableMockUpstream) -> None:
    mock.seed_record(
        {
            "batch_id": "legacy_prod_01",
            "work_date": "2026-10-16",
            "worker_type": "production",
            "worker_names": ["张伟", "李强"],
            "shift": "乙班",
            "machine_model": "老1号机",
            "production_product": "A100标准品/吨",
            "load_unload": None,
            "loading_product": None,
            "remark": "历史备注",
            "unit_price": 57.5,
            "total_tonnage": 10.0,
            "total_wage": 575.0,
            "worker_count": 2,
            "per_worker_tonnage": 5.0,
            "per_worker_wage": 287.5,
        }
    )
    mock.seed_record(
        {
            "batch_id": "load_batch_02",
            "work_date": "2026-10-16",
            "worker_type": "loading",
            "worker_names": ["王磊", "赵敏"],
            "shift": None,
            "machine_model": None,
            "production_product": None,
            "load_unload": "装货",
            "loading_product": "成品库装卸费：装货10元/吨",
            "remark": "",
            "unit_price": 8.0,
            "total_tonnage": 12.0,
            "total_wage": 96.0,
            "worker_count": 2,
            "per_worker_tonnage": 6.0,
            "per_worker_wage": 48.0,
        }
    )


def test_edit_preserves_legacy_shift_and_machine_and_isolates_fields(tmp_path: Path) -> None:
    mock = EditableMockUpstream()
    _seed_legacy_and_loading(mock)
    app = _make_edit_app(tmp_path, mock)

    with TestClient(app) as client:
        _auth_client(client)

        # Production edit with legacy shift "乙班" & legacy machine "老1号机"
        r_prod = client.post(
            "/api/local/records/legacy_prod_01/edit",
            json={
                "worker_type": "production",
                "work_date": "2026-10-16",
                "worker_names": ["张伟", "李强", "张伟"],
                "shift": "乙班",
                "machine_model": "老1号机",
                "production_product": "A100标准品/吨",
                "load_unload": "装货",
                "loading_product": "ignored",
                "tonnage": 20.0,
                "remark": "更正吨数",
            },
        )
        assert r_prod.status_code == 200
        bid, sent_prod = mock.edit_calls[0]
        assert bid == "legacy_prod_01"
        assert sent_prod["shift"] == "乙班"
        assert sent_prod["machine_model"] == "老1号机"
        assert sent_prod["worker_names"] == ["张伟", "李强"]
        assert "load_unload" not in sent_prod
        assert "loading_product" not in sent_prod

        # Loading edit strictly isolates loading fields
        r_load = client.post(
            "/api/local/records/load_batch_02/edit",
            json={
                "worker_type": "loading",
                "work_date": "2026-10-16",
                "worker_names": ["王磊"],
                "shift": "ignored",
                "machine_model": "ignored",
                "production_product": "ignored",
                "load_unload": "卸货",
                "loading_product": "成品库装卸费：卸退货10元/吨",
                "tonnage": 15.0,
                "remark": "改卸货",
            },
        )
        assert r_load.status_code == 200
        _, sent_load = mock.edit_calls[1]
        assert sent_load["load_unload"] == "卸货"
        assert "shift" not in sent_load
        assert "machine_model" not in sent_load
        assert "production_product" not in sent_load

        mine = client.get("/api/local/records/mine", params={"work_date": "2026-10-16"}).json()
        by_id = {b["batch_id"]: b for b in mine["batches"]}
        assert by_id["legacy_prod_01"]["total_wage"] == 1150.0
        assert by_id["legacy_prod_01"]["shift"] == "乙班"
        assert by_id["load_batch_02"]["total_wage"] == 45.0


def test_delete_record_removes_from_ledger_and_updates_summary(tmp_path: Path) -> None:
    mock = EditableMockUpstream()
    _seed_legacy_and_loading(mock)
    app = _make_edit_app(tmp_path, mock)

    with TestClient(app) as client:
        _auth_client(client)

        r_del = client.delete("/api/local/records/load_batch_02")
        assert r_del.status_code == 200
        assert mock.delete_calls == ["load_batch_02"]

        mine = client.get("/api/local/records/mine", params={"work_date": "2026-10-16"}).json()
        assert len(mine["batches"]) == 1
        assert mine["batches"][0]["batch_id"] == "legacy_prod_01"
        assert mine["summary"]["total_wage"] == 575.0


def test_edit_and_delete_validation_and_auth_guards(tmp_path: Path) -> None:
    mock = EditableMockUpstream()
    _seed_legacy_and_loading(mock)
    app = _make_edit_app(tmp_path, mock)

    with TestClient(app) as client:
        # Requires PIN first
        assert (
            client.delete("/api/local/records/legacy_prod_01").status_code == 401
        )
        _auth_client(client)

        bad_payloads = [
            {
                "worker_type": "production",
                "work_date": "2026-10-16",
                "worker_names": [],
                "shift": "乙班",
                "production_product": "A100标准品/吨",
                "tonnage": 5.0,
            },
            {
                "worker_type": "production",
                "work_date": "2026-10-16",
                "worker_names": ["张伟"],
                "shift": "乙班",
                "production_product": "A100标准品/吨",
                "tonnage": 0,
            },
            {
                "worker_type": "production",
                "work_date": "2026-13-40",
                "worker_names": ["张伟"],
                "shift": "乙班",
                "production_product": "A100标准品/吨",
                "tonnage": 5.0,
            },
            {
                "worker_type": "production",
                "work_date": "2026-10-16",
                "worker_names": ["张伟"],
                "shift": "",
                "production_product": "A100标准品/吨",
                "tonnage": 5.0,
            },
            {
                "worker_type": "loading",
                "work_date": "2026-10-16",
                "worker_names": ["张伟"],
                "load_unload": "其他",
                "loading_product": "成品库装卸费：装货10元/吨",
                "tonnage": 5.0,
            },
        ]
        for bad in bad_payloads:
            r = client.post("/api/local/records/legacy_prod_01/edit", json=bad)
            assert r.status_code == 422

        # Upstream 404 / 403 passthrough
        assert client.delete("/api/local/records/not_found").status_code == 404
        mock.force_error = (403, "无权限")
        r_403 = client.post(
            "/api/local/records/legacy_prod_01/edit",
            json={
                "worker_type": "production",
                "work_date": "2026-10-16",
                "worker_names": ["张伟"],
                "shift": "乙班",
                "production_product": "A100标准品/吨",
                "tonnage": 5.0,
            },
        )
        assert r_403.status_code == 403


@pytest.mark.asyncio
async def test_concurrent_same_batch_edit_rejected_with_409(tmp_path: Path) -> None:
    mock = EditableMockUpstream()
    mock.edit_delay = 0.25
    _seed_legacy_and_loading(mock)
    app = _make_edit_app(tmp_path, mock)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        await ac.post("/api/local/pin/verify", json={"pin": "654321"})
        await ac.post(
            "/api/local/auth/login",
            json={"phone": "13800138000", "password": "secret-pass-test"},
        )
        body = {
            "worker_type": "production",
            "work_date": "2026-10-16",
            "worker_names": ["张伟"],
            "shift": "乙班",
            "machine_model": "老1号机",
            "production_product": "A100标准品/吨",
            "tonnage": 8.0,
        }
        r1, r2 = await asyncio.gather(
            ac.post("/api/local/records/legacy_prod_01/edit", json=body),
            ac.post("/api/local/records/legacy_prod_01/edit", json=body),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 409]
