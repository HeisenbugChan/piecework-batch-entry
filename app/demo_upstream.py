"""Offline in-memory stateful demo upstream for zero-dependency evaluation."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.upstream import UpstreamAuthError, UpstreamError

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")


def _day_str(offset_days: int = 0) -> str:
    return (datetime.now() + timedelta(days=offset_days)).strftime("%Y-%m-%d")


class DemoUpstream:
    """In-memory stateful mock of upstream wage API for `--demo` mode."""

    def __init__(self) -> None:
        self._active_token = "DEMO_LOCAL_SESSION_TOKEN"
        self._phone = "13800138000"
        self._products: dict[str, list[dict[str, Any]]] = {
            "production": [
                {"name": "A100标准品/吨", "unit_price": 50.0},
                {"name": "M200改性品/吨", "unit_price": 80.0},
                {"name": "H300薄膜料/吨", "unit_price": 65.0},
                {"name": "助剂B型 120元/吨  （具体型号写备注上）", "unit_price": 120.0},
            ],
            "loading": [
                {"name": "成品库装卸费：装货10元/吨", "unit_price": 8.0},
                {"name": "成品库装卸费：卸退货10元/吨", "unit_price": 3.0},
                {"name": "外仓装卸费：装8元/吨", "unit_price": 3.5},
                {"name": "贴标作业  5元/吨", "unit_price": 5.0},
            ],
        }
        self._options: dict[str, Any] = {
            "shifts": ["一车间甲班", "一车间乙班", "特种班"],
            "machine_models": ["1-4号机", "5-9号机"],
            "worker_names": ["张伟", "李强", "王磊", "赵敏", "陈浩", "孙涛", "周杰"],
            "leader_names": [],
        }
        self._records: list[dict[str, Any]] = []
        self._seed_initial_records()

    def _seed_initial_records(self) -> None:
        today = _day_str(0)
        yesterday = _day_str(-1)
        seeds = [
            {
                "batch_id": "demo_prod_today_01",
                "work_date": today,
                "worker_type": "production",
                "worker_names": ["张伟", "李强", "王磊"],
                "shift": "一车间甲班",
                "machine_model": "1-4号机",
                "production_product": "A100标准品/吨",
                "tonnage": 12.0,
                "remark": "早班例行入库",
            },
            {
                "batch_id": "demo_prod_today_02",
                "work_date": today,
                "worker_type": "production",
                "worker_names": ["赵敏", "陈浩"],
                "shift": "一车间乙班",
                "machine_model": "5-9号机",
                "production_product": "M200改性品/吨",
                "tonnage": 6.5,
                "remark": "",
            },
            {
                "batch_id": "demo_load_today_03",
                "work_date": today,
                "worker_type": "loading",
                "worker_names": ["孙涛", "周杰"],
                "load_unload": "装货",
                "loading_product": "成品库装卸费：装货10元/吨",
                "tonnage": 15.0,
                "remark": "华东客户发运",
            },
            {
                "batch_id": "demo_prod_yest_04",
                "work_date": yesterday,
                "worker_type": "production",
                "worker_names": ["张伟", "李强"],
                "shift": "一车间甲班",
                "machine_model": "1-4号机",
                "production_product": "H300薄膜料/吨",
                "tonnage": 8.0,
                "remark": "昨日尾单",
            },
        ]
        for s in seeds:
            self._records.append(self._build_stored(s, batch_id=s["batch_id"]))

    def _unit_price(self, worker_type: str, product_name: str) -> Decimal:
        for p in self._products.get(worker_type, []):
            if p["name"] == product_name:
                return Decimal(str(p["unit_price"]))
        raise UpstreamError(f"产品「{product_name}」不存在", status_code=400)

    def _build_stored(
        self, payload: dict[str, Any], *, batch_id: str | None = None
    ) -> dict[str, Any]:
        wtype = payload["worker_type"]
        pname = (
            payload["production_product"]
            if wtype == "production"
            else payload["loading_product"]
        )
        up = self._unit_price(wtype, pname)
        ton = Decimal(str(payload["tonnage"])).quantize(_Q4, rounding=ROUND_HALF_UP)
        workers = list(payload["worker_names"])
        wc = len(workers)
        tot_w = (ton * up).quantize(_Q2, rounding=ROUND_HALF_UP)
        per_w = (tot_w / Decimal(wc)).quantize(_Q2, rounding=ROUND_HALF_UP)
        per_t = (ton / Decimal(wc)).quantize(_Q4, rounding=ROUND_HALF_UP)
        return {
            "batch_id": batch_id or uuid.uuid4().hex,
            "work_date": payload["work_date"],
            "worker_type": wtype,
            "worker_names": workers,
            "shift": payload.get("shift") if wtype == "production" else None,
            "machine_model": payload.get("machine_model") if wtype == "production" else None,
            "production_product": pname if wtype == "production" else None,
            "load_unload": payload.get("load_unload") if wtype == "loading" else None,
            "loading_product": pname if wtype == "loading" else None,
            "remark": payload.get("remark", ""),
            "unit_price": float(up),
            "total_tonnage": float(ton),
            "total_wage": float(tot_w),
            "worker_count": wc,
            "per_worker_tonnage": float(per_t),
            "per_worker_wage": float(per_w),
        }

    def _check_token(self, token: str) -> None:
        if token != self._active_token:
            raise UpstreamAuthError("演示会话已失效，请重新登录", status_code=401)

    async def aclose(self) -> None:
        return None

    async def login(self, phone: str, password: str) -> dict[str, Any]:
        clean_phone = (phone or "").strip()
        if not clean_phone or not password:
            raise UpstreamAuthError("请输入手机号和密码", status_code=401)
        self._phone = clean_phone
        return {
            "token": self._active_token,
            "user": {
                "id": 1,
                "phone": self._phone,
                "factory": "workshop_a",
                "role": "keeper",
                "status": "approved",
            },
        }

    async def logout(self, token: str) -> None:
        return None

    async def me(self, token: str) -> dict[str, Any]:
        self._check_token(token)
        return {
            "id": 1,
            "phone": self._phone,
            "factory": "workshop_a",
            "role": "keeper",
            "status": "approved",
        }

    async def get_options_form(self, token: str) -> dict[str, Any]:
        self._check_token(token)
        return {
            "role_key": "workshop_keeper",
            "role_label": "一车间库管 (演示)",
            "factory": "workshop_a",
            "role": "keeper",
            "allow_types": ["production", "loading"],
            "options": self._options,
            "products": self._products,
        }

    async def get_records_mine(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> list[dict[str, Any]]:
        self._check_token(token)
        out: list[dict[str, Any]] = []
        for r in self._records:
            if r["work_date"] != work_date:
                continue
            if shift and r.get("shift") != shift:
                continue
            pname = r.get("production_product") or r.get("loading_product") or ""
            if product and pname != product:
                continue
            out.append(dict(r))
        return out

    async def get_records_mine_summary(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> dict[str, Any]:
        rows = await self.get_records_mine(token, work_date, shift=shift, product=product)
        tot_t = sum((Decimal(str(r["total_tonnage"])) for r in rows), Decimal("0"))
        tot_w = sum((Decimal(str(r["total_wage"])) for r in rows), Decimal("0"))
        by_prod: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            wt = r["worker_type"]
            pname = r.get("production_product") or r.get("loading_product") or ""
            key = (wt, pname)
            entry = by_prod.setdefault(
                key,
                {
                    "worker_type": wt,
                    "type_label": "生产工" if wt == "production" else "装卸工",
                    "product": pname,
                    "tonnage": Decimal("0"),
                    "wage": Decimal("0"),
                },
            )
            entry["tonnage"] += Decimal(str(r["total_tonnage"]))
            entry["wage"] += Decimal(str(r["total_wage"]))
        products_summary = [
            {
                "worker_type": v["worker_type"],
                "type_label": v["type_label"],
                "product": v["product"],
                "tonnage": float(v["tonnage"].quantize(_Q4, rounding=ROUND_HALF_UP)),
                "wage": float(v["wage"].quantize(_Q2, rounding=ROUND_HALF_UP)),
            }
            for v in by_prod.values()
        ]
        return {
            "total_tonnage": float(tot_t.quantize(_Q4, rounding=ROUND_HALF_UP)),
            "total_wage": float(tot_w.quantize(_Q2, rounding=ROUND_HALF_UP)),
            "products": products_summary,
        }

    async def create_record(self, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_token(token)
        stored = self._build_stored(payload)
        self._records.append(stored)
        return {
            "batch_id": stored["batch_id"],
            "count": stored["worker_count"],
            "total_wage": stored["total_wage"],
            "per_worker_wage": stored["per_worker_wage"],
        }

    async def edit_record(
        self, token: str, batch_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self._check_token(token)
        for idx, r in enumerate(self._records):
            if r.get("batch_id") == batch_id:
                merged = dict(payload)
                merged["worker_type"] = r["worker_type"]
                self._records[idx] = self._build_stored(merged, batch_id=batch_id)
                return {"ok": True, "batch_id": batch_id}
        raise UpstreamError("记录不存在", status_code=404)

    async def delete_record(self, token: str, batch_id: str) -> dict[str, Any]:
        self._check_token(token)
        before = len(self._records)
        self._records = [r for r in self._records if r.get("batch_id") != batch_id]
        if len(self._records) == before:
            raise UpstreamError("记录不存在", status_code=404)
        return {"ok": True}
