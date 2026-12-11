"""Phase 4 tests: dedup engine, sequential submitter, timeout recovery, crash recovery, reconciliation."""

from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.storage import ReceiptsStore
from app.upstream import UpstreamError, UpstreamTimeoutError
from tests.test_phase3 import RichFakeUpstream


class StatefulMockUpstream(RichFakeUpstream):
    """Stateful in-memory mock upstream supporting fault injection & reconciliation."""

    def __init__(self, *, omit_batch_id: bool = False) -> None:
        super().__init__()
        self.omit_batch_id = omit_batch_id
        self.db_records: list[dict[str, Any]] = []
        self.post_behaviors: list[str] = []  # "ok" | "fail_400" | "timeout_saved" | "timeout_unsaved"
        self.post_delay: float = 0.0
        self.corrupt_summary_delta: bool = False
        self.post_calls: list[dict[str, Any]] = []

    def seed_record(self, rec: dict[str, Any]) -> None:
        self.db_records.append(rec)

    async def get_records_mine(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> list[dict[str, Any]]:
        self.calls.append(("mine", work_date, shift, product))
        out = []
        for r in self.db_records:
            if r["work_date"] != work_date:
                continue
            if shift and r.get("shift") != shift:
                continue
            pname = r.get("production_product") or r.get("loading_product") or ""
            if product and pname != product:
                continue
            out.append(r)
        return out

    async def get_records_mine_summary(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> dict[str, Any]:
        self.calls.append(("summary", work_date, shift, product))
        rows = await self.get_records_mine(token, work_date, shift, product)
        tot_t = sum((Decimal(str(r["total_tonnage"])) for r in rows), Decimal("0"))
        tot_w = sum((Decimal(str(r["total_wage"])) for r in rows), Decimal("0"))
        if self.corrupt_summary_delta and rows:
            tot_w += Decimal("50.00")
        return {
            "total_tonnage": float(tot_t),
            "total_wage": float(tot_w),
            "products": [],
        }

    async def create_record(self, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.post_calls.append(payload)
        if self.post_delay > 0:
            await asyncio.sleep(self.post_delay)
        behavior = self.post_behaviors.pop(0) if self.post_behaviors else "ok"
        if behavior == "fail_400":
            raise UpstreamError("模拟业务校验失败（400）", status_code=400)

        wtype = payload["worker_type"]
        pname = (
            payload["production_product"]
            if wtype == "production"
            else payload["loading_product"]
        )
        opts = await self.get_options_form(token)
        prod_obj = next(p for p in opts["products"][wtype] if p["name"] == pname)
        up = Decimal(str(prod_obj["unit_price"]))
        ton = Decimal(str(payload["tonnage"]))
        wc = len(payload["worker_names"])
        tot_w = (ton * up).quantize(Decimal("0.01"))
        per_w = (tot_w / Decimal(wc)).quantize(Decimal("0.01"))
        per_t = (ton / Decimal(wc)).quantize(Decimal("0.0001"))

        new_bid = uuid.uuid4().hex
        stored = {
            "batch_id": new_bid,
            "work_date": payload["work_date"],
            "worker_type": wtype,
            "worker_names": list(payload["worker_names"]),
            "shift": payload.get("shift") if wtype == "production" else None,
            "machine_model": payload.get("machine_model") if wtype == "production" else None,
            "production_product": payload.get("production_product") if wtype == "production" else None,
            "load_unload": payload.get("load_unload") if wtype == "loading" else None,
            "loading_product": payload.get("loading_product") if wtype == "loading" else None,
            "remark": payload.get("remark", ""),
            "unit_price": float(up),
            "total_tonnage": float(ton),
            "total_wage": float(tot_w),
            "worker_count": wc,
            "per_worker_tonnage": float(per_t),
            "per_worker_wage": float(per_w),
        }

        if behavior == "timeout_saved":
            self.db_records.append(stored)
            raise UpstreamTimeoutError("模拟写入后响应超时")
        if behavior == "timeout_unsaved":
            raise UpstreamTimeoutError("模拟连接超时未到达服务端")

        self.db_records.append(stored)
        receipt: dict[str, Any] = {
            "count": wc,
            "total_wage": float(tot_w),
            "per_worker_wage": float(per_w),
        }
        if not self.omit_batch_id:
            receipt["batch_id"] = new_bid
        return receipt


def _setup_client(tmp_path: Path, mock: StatefulMockUpstream, pin: str = "654321"):
    cfg = Settings(
        host="127.0.0.1",
        port=8765,
        upstream_base_url="https://wage-api.example.com",
        access_pin=pin,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        static_dir=Path(__file__).resolve().parent.parent / "app" / "static",
    )
    app = create_app(cfg, upstream_client=mock)
    return app, cfg


def _auth(client: TestClient, pin: str = "654321") -> None:
    assert client.post("/api/local/pin/verify", json={"pin": pin}).status_code == 200
    assert (
        client.post(
            "/api/local/auth/login",
            json={"phone": "13800138000", "password": "secret-pass-test"},
        ).status_code
        == 200
    )


def _item(
    *,
    wdate: str = "2026-12-04",
    wtype: str = "production",
    workers: list[str] | None = None,
    product: str = "A100标准品/吨",
    tonnage: float = 10.0,
    unit_price: float = 57.5,
    shift: str = "一车间甲班",
    machine: str = "1-4号机",
    load_unload: str = "装货",
    remark: str = "",
) -> dict[str, Any]:
    wn = workers or ["张伟", "李强"]
    tot_w = (Decimal(str(tonnage)) * Decimal(str(unit_price))).quantize(Decimal("0.01"))
    per_w = (tot_w / Decimal(len(wn))).quantize(Decimal("0.01"))
    per_t = (Decimal(str(tonnage)) / Decimal(len(wn))).quantize(Decimal("0.0001"))
    if wtype == "production":
        payload = {
            "worker_type": "production",
            "work_date": wdate,
            "worker_names": wn,
            "shift": shift,
            "machine_model": machine,
            "production_product": product,
            "tonnage": tonnage,
            "remark": remark,
        }
    else:
        payload = {
            "worker_type": "loading",
            "work_date": wdate,
            "worker_names": wn,
            "load_unload": load_unload,
            "loading_product": product,
            "tonnage": tonnage,
            "remark": remark,
        }
    return {
        "payload": payload,
        "preview": {
            "worker_type": wtype,
            "work_date": wdate,
            "worker_names": wn,
            "worker_count": len(wn),
            "shift": shift if wtype == "production" else None,
            "machine_model": machine if wtype == "production" else None,
            "load_unload": load_unload if wtype == "loading" else None,
            "product": product,
            "tonnage": f"{Decimal(str(tonnage)):.4f}",
            "unit_price": f"{Decimal(str(unit_price)):.2f}",
            "total_wage": str(tot_w),
            "per_worker_tonnage": str(per_t),
            "per_worker_wage": str(per_w),
            "remark": remark,
        },
        "warnings": [],
    }


def test_dedup_all_4_categories_and_empty_machine_warning(tmp_path: Path) -> None:
    mock = StatefulMockUpstream()
    # Seed existing records on two dates (workers in reverse order to test sorted match!)
    mock.seed_record(
        {
            "batch_id": "exist_exact_01",
            "work_date": "2026-12-04",
            "worker_type": "production",
            "worker_names": ["李强", "张伟"],
            "shift": "一车间甲班",
            "machine_model": "1-4号机",
            "production_product": "A100标准品/吨",
            "total_tonnage": 10.0,
            "total_wage": 575.0,
            "worker_count": 2,
        }
    )
    mock.seed_record(
        {
            "batch_id": "exist_load_02",
            "work_date": "2026-12-03",
            "worker_type": "loading",
            "worker_names": ["赵敏", "陈浩"],
            "load_unload": "装货",
            "loading_product": "贴标作业  5元/吨",
            "total_tonnage": 8.0,
            "total_wage": 40.0,
            "worker_count": 2,
        }
    )
    app, _ = _setup_client(tmp_path, mock)
    with TestClient(app) as client:
        _auth(client)
        items = [
            _item(wdate="2026-12-04", product="A100标准品/吨", tonnage=10.0),  # exact_duplicate
            _item(wdate="2026-12-04", product="A100标准品/吨", tonnage=12.0),  # intra_duplicate (matches #1)
            _item(wdate="2026-12-04", product="M200改性品/吨", tonnage=5.0, unit_price=80.0, machine=""),  # new + empty machine warn
            _item(wdate="2026-12-03", wtype="loading", workers=["陈浩", "赵敏"], product="贴标作业  5元/吨", tonnage=8.0, unit_price=5.0, load_unload="卸货"),  # suspected_duplicate (diff 装/卸)
        ]
        r = client.post("/api/local/dedup/check", json={"items": items})
        assert r.status_code == 200
        d = r.json()
        assert d["counts"] == {
            "new": 1,
            "exact_duplicate": 1,
            "suspected_duplicate": 1,
            "intra_duplicate": 1,
        }
        assert d["items"][0]["dedup_status"] == "exact_duplicate"
        assert d["items"][0]["default_checked"] is False
        assert d["items"][1]["dedup_status"] == "intra_duplicate"
        assert d["items"][1]["default_checked"] is False
        assert d["items"][2]["dedup_status"] == "new"
        assert d["items"][2]["default_checked"] is True
        assert d["items"][2]["empty_machine_warning"] is True
        # Ensure original worker order wasn't mutated by sorted dedup compare
        assert d["items"][3]["dedup_status"] == "suspected_duplicate"
        assert "装/卸" in d["items"][3]["diff_fields"]
        assert d["items"][3]["payload"]["worker_names"] == ["陈浩", "赵敏"]


def test_submit_all_success_and_batch_id_backfill_when_post_omits_it(tmp_path: Path) -> None:
    mock = StatefulMockUpstream(omit_batch_id=True)
    app, cfg = _setup_client(tmp_path, mock)
    with TestClient(app) as client:
        _auth(client)
        payload = {
            "source": "web",
            "items": [
                {**_item(product="A100标准品/吨", tonnage=10.0, unit_price=57.5), "dedup_status": "new", "selected": True},
                {**_item(product="M200改性品/吨", tonnage=5.0, unit_price=80.0), "dedup_status": "new", "selected": True},
                {**_item(product="A100标准品/吨", tonnage=1.0), "dedup_status": "exact_duplicate", "selected": False},
            ],
        }
        r = client.post("/api/local/submit", json=payload)
        assert r.status_code == 200
        job = r.json()
        assert job["status"] == "completed"
        assert job["items"][0]["status"] == "success"
        assert job["items"][1]["status"] == "success"
        assert job["items"][2]["status"] == "skipped"
        # Backfilled real batch_ids even though POST omitted batch_id
        assert len(job["items"][0]["batch_id"]) == 32
        assert len(job["items"][1]["batch_id"]) == 32
        assert job["items"][0]["batch_id"] != job["items"][1]["batch_id"]
        assert job["reconciliation"]["all_matched"] is True

        # Completed job refuses resume
        r_chk = client.post(f"/api/local/jobs/{job['job_id']}/check-resume")
        assert r_chk.status_code == 422

    # Zero credentials in receipts or logs
    for f in list(cfg.data_dir.glob("*")) + list(cfg.logs_dir.glob("*")):
        txt = f.read_text(encoding="utf-8")
        assert mock.active_token not in txt
        assert "secret-pass-test" not in txt
        assert cfg.access_pin not in txt


def test_submit_item2_fails_stops_immediately_then_resumes_without_resubmitting_item1(tmp_path: Path) -> None:
    mock = StatefulMockUpstream()
    mock.post_behaviors = ["ok", "fail_400", "ok"]
    app, _ = _setup_client(tmp_path, mock)
    with TestClient(app) as client:
        _auth(client)
        items = [
            {**_item(product="A100标准品/吨", tonnage=10.0, unit_price=57.5), "selected": True},
            {**_item(product="M200改性品/吨", tonnage=5.0, unit_price=80.0), "selected": True},
            {**_item(product="助剂B型 120元/吨  （具体型号写备注上）", tonnage=2.0, unit_price=120.0), "selected": True},
        ]
        job = client.post("/api/local/submit", json={"source": "web", "items": items}).json()
        assert job["status"] == "partial"
        assert [it["status"] for it in job["items"]] == ["success", "failed", "pending"]
        assert len(mock.post_calls) == 2  # stopped immediately, did NOT send item 3 or retry item 2

        # Check-resume confirms items 2 and 3 absent
        chk = client.post(f"/api/local/jobs/{job['job_id']}/check-resume").json()
        assert chk["promoted_count"] == 0
        assert len(chk["candidates"]) == 2

        # Attempt to force re-submit item 1 (already success) must be rejected 422
        r_bad = client.post(
            f"/api/local/jobs/{job['job_id']}/resume",
            json={"item_ids": [job["items"][0]["item_id"]]},
        )
        assert r_bad.status_code == 422

        # Resume items 2 & 3 -> succeeds, total POST calls == 2 + 2 == 4 (item 1 never repeated)
        resumed = client.post(
            f"/api/local/jobs/{job['job_id']}/resume",
            json={"item_ids": [c["item_id"] for c in chk["candidates"]]},
        ).json()
        assert resumed["status"] == "completed"
        assert [it["status"] for it in resumed["items"]] == ["success", "success", "success"]
        assert resumed["reconciliation"]["all_matched"] is True
        assert len(mock.post_calls) == 4


def test_timeout_when_server_saved_promotes_to_success_and_skips_resubmit(tmp_path: Path) -> None:
    mock = StatefulMockUpstream()
    mock.post_behaviors = ["ok", "timeout_saved", "ok"]
    app, _ = _setup_client(tmp_path, mock)
    with TestClient(app) as client:
        _auth(client)
        items = [
            {**_item(product="A100标准品/吨", tonnage=10.0, unit_price=57.5), "selected": True},
            {**_item(product="M200改性品/吨", tonnage=5.0, unit_price=80.0), "selected": True},
            {**_item(product="助剂B型 120元/吨  （具体型号写备注上）", tonnage=2.0, unit_price=120.0), "selected": True},
        ]
        job = client.post("/api/local/submit", json={"source": "web", "items": items}).json()
        assert job["status"] == "needs_verification"
        assert [it["status"] for it in job["items"]] == ["success", "unknown", "pending"]
        assert job["reconciliation"]["all_matched"] is False  # unknown prevents claiming full match
        assert len(mock.post_calls) == 2  # NEVER auto-retried on timeout

        # Check-resume finds item #2 already in upstream -> auto-promotes to success!
        chk = client.post(f"/api/local/jobs/{job['job_id']}/check-resume").json()
        assert chk["promoted_count"] == 1
        assert chk["promoted"][0]["product"] == "M200改性品/吨"
        assert len(chk["candidates"]) == 1
        assert chk["candidates"][0]["index"] == 3

        # Resume ONLY submits item #3
        resumed = client.post(
            f"/api/local/jobs/{job['job_id']}/resume",
            json={"item_ids": [chk["candidates"][0]["item_id"]]},
        ).json()
        assert resumed["status"] == "completed"
        assert [it["status"] for it in resumed["items"]] == ["success", "success", "success"]
        assert resumed["reconciliation"]["all_matched"] is True
        assert len(mock.post_calls) == 3  # 2 initially + 1 resumed (#2 was NOT re-posted!)


def test_timeout_when_server_unsaved_allows_clean_resume(tmp_path: Path) -> None:
    mock = StatefulMockUpstream()
    mock.post_behaviors = ["ok", "timeout_unsaved", "ok", "ok"]
    app, _ = _setup_client(tmp_path, mock)
    with TestClient(app) as client:
        _auth(client)
        items = [
            {**_item(product="A100标准品/吨", tonnage=10.0, unit_price=57.5), "selected": True},
            {**_item(product="M200改性品/吨", tonnage=5.0, unit_price=80.0), "selected": True},
            {**_item(product="助剂B型 120元/吨  （具体型号写备注上）", tonnage=2.0, unit_price=120.0), "selected": True},
        ]
        job = client.post("/api/local/submit", json={"source": "web", "items": items}).json()
        assert job["status"] == "needs_verification"
        assert [it["status"] for it in job["items"]] == ["success", "unknown", "pending"]

        chk = client.post(f"/api/local/jobs/{job['job_id']}/check-resume").json()
        assert chk["promoted_count"] == 0
        assert len(chk["candidates"]) == 2

        resumed = client.post(
            f"/api/local/jobs/{job['job_id']}/resume",
            json={"item_ids": [c["item_id"] for c in chk["candidates"]]},
        ).json()
        assert resumed["status"] == "completed"
        assert resumed["reconciliation"]["all_matched"] is True
        assert len(mock.post_calls) == 4


def test_crash_recovery_converts_submitting_to_unknown_on_startup(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    store = ReceiptsStore(data_dir)
    store.ensure_initialized()
    store.create_job(
        {
            "job_id": "crashjob01",
            "source": "web",
            "created_at": "2026-12-04 20:00:00",
            "updated_at": "2026-12-04 20:00:00",
            "status": "running",
            "baselines": {},
            "items": [
                {
                    "item_id": "it1",
                    "index": 1,
                    "status": "success",
                    "payload": _item()["payload"],
                    "preview": _item()["preview"],
                    "batch_id": "b1",
                    "error": "",
                },
                {
                    "item_id": "it2",
                    "index": 2,
                    "status": "submitting",
                    "payload": _item(product="M200改性品/吨", tonnage=5.0, unit_price=80.0)["payload"],
                    "preview": _item(product="M200改性品/吨", tonnage=5.0, unit_price=80.0)["preview"],
                    "batch_id": "",
                    "error": "",
                },
            ],
            "reconciliation": None,
        }
    )

    mock = StatefulMockUpstream()
    app, _ = _setup_client(tmp_path, mock)
    with TestClient(app) as client:
        _auth(client)
        r = client.get("/api/local/jobs/crashjob01")
        assert r.status_code == 200
        job = r.json()
        assert job["status"] == "needs_verification"
        assert job["items"][0]["status"] == "success"
        assert job["items"][1]["status"] == "unknown"
        assert "中断" in job["items"][1]["error"]


def test_reconciliation_detects_mismatch_red_alert(tmp_path: Path) -> None:
    mock = StatefulMockUpstream()
    mock.corrupt_summary_delta = True
    app, _ = _setup_client(tmp_path, mock)
    with TestClient(app) as client:
        _auth(client)
        items = [{**_item(product="A100标准品/吨", tonnage=10.0, unit_price=57.5), "selected": True}]
        job = client.post("/api/local/submit", json={"source": "web", "items": items}).json()
        assert job["status"] == "completed"
        assert job["reconciliation"]["all_matched"] is False


@pytest.mark.asyncio
async def test_concurrent_submit_rejected_with_409(tmp_path: Path) -> None:
    mock = StatefulMockUpstream()
    mock.post_delay = 0.25
    app, _ = _setup_client(tmp_path, mock)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        await client.post("/api/local/pin/verify", json={"pin": "654321"})
        await client.post(
            "/api/local/auth/login",
            json={"phone": "13800138000", "password": "secret-pass-test"},
        )
        body = {
            "source": "web",
            "items": [{**_item(product="A100标准品/吨", tonnage=10.0, unit_price=57.5), "selected": True}],
        }
        r1, r2 = await asyncio.gather(
            client.post("/api/local/submit", json=body),
            client.post("/api/local/submit", json=body),
        )
        codes = sorted([r1.status_code, r2.status_code])
        assert codes == [200, 409]


def test_demo_mode_full_lifecycle_without_external_upstream(tmp_path: Path) -> None:
    cfg = Settings(
        host="127.0.0.1",
        port=8765,
        demo_mode=True,
        access_pin="123456",
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        static_dir=Path(__file__).resolve().parent.parent / "app" / "static",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["demo_mode"] is True
        assert client.post("/api/local/pin/verify", json={"pin": "123456"}).status_code == 200
        assert client.get("/api/local/network-info").json()["demo_mode"] is True

        r_login = client.post(
            "/api/local/auth/login",
            json={"phone": "13800138000", "password": "demo123"},
        )
        assert r_login.status_code == 200
        assert r_login.json()["logged_in"] is True
        assert len(client.get("/api/local/groups").json()["groups"]) >= 1

        today = client.get("/api/local/records/mine").json()
        assert len(today["batches"]) == 3

        preview = client.post(
            "/api/local/entry/preview",
            json={
                "worker_type": "production",
                "work_date": today["work_date"],
                "worker_names": ["张伟", "李强"],
                "shift": "一车间甲班",
                "machine_model": "1-4号机",
                "items": [{"product": "M200改性品/吨", "tonnage": 3.0}],
            },
        )
        assert preview.status_code == 200
        p_data = preview.json()
        dedup = client.post("/api/local/dedup/check", json={"items": p_data["items"]})
        assert dedup.status_code == 200
        assert dedup.json()["counts"]["new"] == 1

        sub_items = [{**dedup.json()["items"][0], "selected": True}]
        job = client.post("/api/local/submit", json={"source": "web", "items": sub_items}).json()
        assert job["status"] == "completed"
        assert job["reconciliation"]["all_matched"] is True

        bid = job["items"][0]["batch_id"]
        assert (
            client.post(
                f"/api/local/records/{bid}/edit",
                json={
                    "worker_type": "production",
                    "work_date": today["work_date"],
                    "worker_names": ["张伟"],
                    "shift": "一车间甲班",
                    "machine_model": "1-4号机",
                    "production_product": "M200改性品/吨",
                    "tonnage": 4.0,
                },
            ).status_code
            == 200
        )
        assert client.delete(f"/api/local/records/{bid}").status_code == 200
