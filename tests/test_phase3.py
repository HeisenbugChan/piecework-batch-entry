"""Phase 3 tests: strict field isolation, Decimal pricing, web preview, and Excel I/O."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

import openpyxl
from fastapi.testclient import TestClient

from app.config import Settings
from app.excel_io import (
    SHEET_DICT,
    SHEET_LOAD,
    SHEET_PROD,
    generate_template_bytes,
    parse_and_validate_excel,
)
from app.main import create_app
from app.validator import (
    calculate_amounts,
    normalize_date_value,
    split_worker_names,
    validate_web_entry_batch,
)
from tests.test_phase2 import FakeUpstream


class RichFakeUpstream(FakeUpstream):
    """Fake upstream containing multi-space products and mismatched-number prices."""

    async def get_options_form(self, token: str) -> dict[str, Any]:
        return {
            "role_key": "workshop_keeper",
            "role_label": "一车间库管",
            "factory": "workshop_a",
            "role": "keeper",
            "allow_types": ["production", "loading"],
            "options": {
                "shifts": ["一车间甲班", "一车间乙班", "特种班"],
                "machine_models": ["1-4号机", "5-9号机"],
                "worker_names": [
                    "张伟",
                    "李强",
                    "王磊",
                    "赵敏",
                    "陈浩",
                    "张三 测试",
                ],
                "leader_names": [],
            },
            "products": {
                "production": [
                    {"name": "A100标准品/吨", "unit_price": 57.5},
                    {"name": "M200改性品/吨", "unit_price": 80.0},
                    {"name": "助剂B型 120元/吨  （具体型号写备注上）", "unit_price": 120.0},
                ],
                "loading": [
                    # Deliberately includes real-world mismatch: name says 10元/吨, real unit_price is 8.0 / 3.0!
                    {"name": "成品库装卸费：装货10元/吨", "unit_price": 8.0},
                    {"name": "成品库装卸费：卸退货10元/吨", "unit_price": 3.0},
                    {"name": "外仓装卸费：装8元/吨", "unit_price": 3.5},
                    {"name": "贴标作业  5元/吨", "unit_price": 5.0},
                ],
            },
        }


def _make_app(tmp_path: Path):
    cfg = Settings(
        host="127.0.0.1",
        port=8765,
        upstream_base_url="https://wage-api.example.com",
        access_pin="654321",
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        static_dir=Path(__file__).resolve().parent.parent / "app" / "static",
    )
    fake = RichFakeUpstream()
    return create_app(cfg, upstream_client=fake), fake


def test_decimal_pricing_matches_upstream_and_ignores_name_numbers() -> None:
    # Phase 1 real sample: 31.8 * 57.5 / 7 workers -> total 1828.50, per worker 4.5429t / 261.21
    calc = calculate_amounts(Decimal("31.8"), Decimal("57.5"), 7)
    assert str(calc["total_wage"]) == "1828.50"
    assert str(calc["per_worker_tonnage"]) == "4.5429"
    assert str(calc["per_worker_wage"]) == "261.21"

    # Mismatched product name number ("装货10元/吨" actually unit_price = 8.0)
    opts = {
        "allow_types": ["production", "loading"],
        "options": {"worker_names": ["赵敏", "陈浩"], "shifts": ["一车间甲班"], "machine_models": []},
        "products": {
            "production": [],
            "loading": [{"name": "成品库装卸费：装货10元/吨", "unit_price": 8.0}],
        },
    }
    res = validate_web_entry_batch(
        {
            "worker_type": "loading",
            "work_date": "2026-12-04",
            "worker_names": ["赵敏", "陈浩"],
            "load_unload": "装货",
            "common_remark": "一车",
            "items": [{"product": "成品库装卸费：装货10元/吨", "tonnage": "10", "remark": "加托"}],
        },
        opts,
    )
    assert res["valid"] is True
    item = res["items"][0]
    assert item["preview"]["unit_price"] == "8.00"
    assert item["preview"]["total_wage"] == "80.00"
    assert item["preview"]["remark"] == "一车 加托"


def test_strict_field_isolation_and_loading_per_row_override() -> None:
    opts = {
        "allow_types": ["production", "loading"],
        "options": {
            "shifts": ["一车间甲班"],
            "machine_models": ["1-4号机"],
            "worker_names": ["张伟", "李强", "赵敏"],
        },
        "products": {
            "production": [
                {"name": "A100标准品/吨", "unit_price": 57.5},
                {"name": "M200改性品/吨", "unit_price": 80.0},
            ],
            "loading": [
                {"name": "成品库装卸费：装货10元/吨", "unit_price": 8.0},
                {"name": "成品库装卸费：卸退货10元/吨", "unit_price": 3.0},
            ],
        },
    }

    # Production batch with 2 different-priced products + stray loading fields ignored
    p_res = validate_web_entry_batch(
        {
            "worker_type": "production",
            "work_date": "2026/12/4",
            "worker_names": ["张伟", "李强"],
            "shift": "一车间甲班",
            "machine_model": "1-4号机",
            "load_unload": "装货",  # must NOT leak into production payload
            "common_remark": "白班",
            "items": [
                {"product": "A100标准品/吨", "tonnage": "10", "remark": ""},
                {"product": "M200改性品/吨", "tonnage": "5", "remark": "加急"},
            ],
        },
        opts,
    )
    assert p_res["valid"] is True
    assert p_res["summary"]["count"] == 2
    assert p_res["summary"]["total_tonnage"] == "15.0000"
    assert p_res["summary"]["total_wage"] == "975.00"
    for it in p_res["items"]:
        pl = it["payload"]
        assert "load_unload" not in pl
        assert "loading_product" not in pl
        assert pl["shift"] == "一车间甲班"
        assert pl["machine_model"] == "1-4号机"
    assert p_res["items"][0]["payload"]["remark"] == "白班"
    assert p_res["items"][1]["payload"]["remark"] == "白班 加急"

    # Loading batch with header 装货 and line 2 overridden to 卸货 + stray shift ignored
    l_res = validate_web_entry_batch(
        {
            "worker_type": "loading",
            "work_date": "2026-12-04",
            "worker_names": ["赵敏"],
            "shift": "一车间甲班",  # must NOT leak into loading payload
            "machine_model": "1-4号机",
            "load_unload": "装货",
            "common_remark": "",
            "items": [
                {"product": "成品库装卸费：装货10元/吨", "tonnage": "10", "remark": ""},
                {"product": "成品库装卸费：卸退货10元/吨", "tonnage": "4", "load_unload": "卸货", "remark": "退回"},
            ],
        },
        opts,
    )
    assert l_res["valid"] is True
    assert l_res["items"][0]["payload"]["load_unload"] == "装货"
    assert l_res["items"][1]["payload"]["load_unload"] == "卸货"
    for it in l_res["items"]:
        pl = it["payload"]
        assert "shift" not in pl
        assert "machine_model" not in pl
        assert "production_product" not in pl


def test_worker_splitting_and_date_normalization() -> None:
    # Splits on 、 , ， ; ； and newlines, NEVER on spaces
    names, dups = split_worker_names("张伟、李强,张三 测试；赵敏\n张伟，陈浩")
    assert names == ["张伟", "李强", "张三 测试", "赵敏", "陈浩"]
    assert dups == ["张伟"]

    assert normalize_date_value(datetime(2026, 12, 4, 8, 30)) == "2026-12-04"
    assert normalize_date_value(date(2026, 12, 3)) == "2026-12-03"
    assert normalize_date_value("2026/12/4") == "2026-12-04"
    assert normalize_date_value("2026-12-04") == "2026-12-04"


def test_excel_template_structure_and_validation_rules(tmp_path: Path) -> None:
    app, fake = _make_app(tmp_path)
    with TestClient(app) as client:
        client.post("/api/local/pin/verify", json={"pin": "654321"})
        client.post(
            "/api/local/auth/login",
            json={"phone": "13800138000", "password": "secret-pass-test"},
        )

        # 1. Template download & RFC 5987 header
        r_tpl = client.get("/api/local/excel/template")
        assert r_tpl.status_code == 200
        cd = r_tpl.headers.get("content-disposition", "")
        assert "filename*=UTF-8''" in cd
        assert "%E8%AE%A1%E4%BB%B6" in cd

        wb = openpyxl.load_workbook(BytesIO(r_tpl.content))
        assert wb.sheetnames == [SHEET_PROD, SHEET_LOAD, SHEET_DICT]
        ws_dict = wb[SHEET_DICT]
        assert ws_dict.sheet_state == "hidden"
        assert ws_dict.protection.sheet is True

        # Check dropdown validations: single-select cols ONLY, NO dropdown on worker cols!
        ws_prod = wb[SHEET_PROD]
        prod_dv_sqrefs = [str(dv.sqref) for dv in ws_prod.data_validations.dataValidation]
        assert any("B2:B200" in s for s in prod_dv_sqrefs)  # shift
        assert any("C2:C200" in s for s in prod_dv_sqrefs)  # machine
        assert any("E2:E200" in s for s in prod_dv_sqrefs)  # product
        assert not any("D" in s for s in prod_dv_sqrefs)    # worker col D MUST NOT have dropdown

        ws_load = wb[SHEET_LOAD]
        load_dv_sqrefs = [str(dv.sqref) for dv in ws_load.data_validations.dataValidation]
        assert any("B2:B200" in s for s in load_dv_sqrefs)  # load_unload
        assert any("D2:D200" in s for s in load_dv_sqrefs)  # product
        assert not any("C" in s for s in load_dv_sqrefs)    # worker col C MUST NOT have dropdown

        # 2. Populate workbook with mixed valid + multi-space mismatch + unknown worker + date formats
        ws_prod.append([date(2026, 12, 4), "一车间甲班", "1-4号机", "张伟、李强、张伟", "助剂B型 120元/吨  （具体型号写备注上）", 5.5, "助剂"])
        ws_prod.append(["2026/12/4", "一车间甲班", "", "张伟", "助剂B型 120元/吨 （具体型号写备注上）", 2, "少1空格"])
        ws_prod.append(["2026-12-04", "一车间乙班", "", "不存在工人", "A100标准品/吨", -1, ""])
        ws_load.append(["2026/12/4", "装货", "赵敏，陈浩", "贴标作业  5元/吨", 10, "贴标"])

        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)

        r_parse = client.post(
            "/api/local/excel/parse",
            files={"file": ("test.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r_parse.status_code == 200
        res = r_parse.json()
        assert res["total_rows"] == 4
        assert res["valid_count"] == 2
        assert res["error_count"] == 2
        assert res["can_preview_all"] is False

        # Row 2 production valid & dedup warning
        r0 = res["rows"][0]
        assert r0["valid"] is True
        assert any("自动去重" in w for w in r0["warnings"])
        assert r0["preview"]["total_wage"] == "660.00"

        # Row 3 production failed with multi-space hint
        r1 = res["rows"][1]
        assert r1["valid"] is False
        assert any("连续空格数量与系统不一致" in e for e in r1["errors"])

        # Row 4 production failed with unknown worker & non-positive tonnage
        r2 = res["rows"][2]
        assert r2["valid"] is False
        assert any("不在系统名单中" in e for e in r2["errors"])
        assert any("必须大于 0" in e for e in r2["errors"])

        # Loading row valid with double-space product "贴标  5元/吨"
        r3 = res["rows"][3]
        assert r3["valid"] is True
        assert r3["payload"]["load_unload"] == "装货"
        assert r3["preview"]["total_wage"] == "50.00"

        # 3. Verify upstream path /api/records is NOT exposed directly and local submit requires PIN/auth
        routes = [r.path for r in app.routes]
        assert "/api/records" not in routes
