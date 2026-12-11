"""Strict field validation, Decimal pricing, and multi-product batch assembly."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from app.storage import merge_remarks

_DATE_TEXT_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_WORKER_SPLIT_RE = re.compile(r"[、,，;；\r\n]+")
_MULTI_SPACE_RE = re.compile(r"\s+")

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")


def normalize_date_value(raw: Any) -> str:
    """Normalize Excel date/datetime or YYYY-MM-DD / YYYY/M/D strings to YYYY-MM-DD."""
    if isinstance(raw, datetime):
        return raw.date().strftime("%Y-%m-%d")
    if isinstance(raw, date):
        return raw.strftime("%Y-%m-%d")
    if raw is None:
        raise ValueError("日期不能为空")
    text = str(raw).strip()
    if not text:
        raise ValueError("日期不能为空")
    m = _DATE_TEXT_RE.match(text)
    if not m:
        raise ValueError(f"日期格式错误「{text}」，应为 YYYY-MM-DD 或 YYYY/M/D")
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        d = date(year, month, day)
    except ValueError as exc:
        raise ValueError(f"无效日期「{text}」") from exc
    return d.strftime("%Y-%m-%d")


def split_worker_names(raw: Any) -> tuple[list[str], list[str]]:
    """Split worker string ONLY on 、 , ， ; ； and newlines (never on spaces)."""
    if raw is None:
        return [], []
    text = str(raw).strip()
    if not text:
        return [], []
    unique: list[str] = []
    seen: set[str] = set()
    dups: list[str] = []
    for part in _WORKER_SPLIT_RE.split(text):
        name = part.strip()
        if not name:
            continue
        if name in seen:
            if name not in dups:
                dups.append(name)
            continue
        seen.add(name)
        unique.append(name)
    return unique, dups


def parse_positive_decimal(raw: Any, field_label: str = "数量/吨数") -> Decimal:
    """Parse a strictly positive Decimal quantity."""
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"{field_label}不能为空")
    text = str(raw).strip()
    if not text:
        raise ValueError(f"{field_label}不能为空")
    try:
        val = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_label}「{text}」不是有效数字") from exc
    if not val.is_finite() or val <= 0:
        raise ValueError(f"{field_label}必须大于 0")
    return val


def calculate_amounts(
    tonnage: Decimal, unit_price: Decimal, worker_count: int
) -> dict[str, Any]:
    """Compute wages and per-worker shares using Decimal ROUND_HALF_UP matching upstream."""
    if worker_count <= 0:
        raise ValueError("人数必须大于 0")
    cnt = Decimal(worker_count)
    tonnage_q = tonnage.quantize(_Q4, rounding=ROUND_HALF_UP)
    unit_price_q = unit_price.quantize(_Q2, rounding=ROUND_HALF_UP)
    total_wage = (tonnage * unit_price).quantize(_Q2, rounding=ROUND_HALF_UP)
    per_worker_tonnage = (tonnage / cnt).quantize(_Q4, rounding=ROUND_HALF_UP)
    per_worker_wage = (total_wage / cnt).quantize(_Q2, rounding=ROUND_HALF_UP)
    return {
        "tonnage": tonnage_q,
        "unit_price": unit_price_q,
        "total_wage": total_wage,
        "per_worker_tonnage": per_worker_tonnage,
        "per_worker_wage": per_worker_wage,
    }


def _collapse_ws(text: str) -> str:
    return _MULTI_SPACE_RE.sub(" ", text.strip())


def _match_product(
    raw_name: str, catalog: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, str | None]:
    """Return (matched_product, error_message). Strict exact match, helpful multi-space hint."""
    name = raw_name if raw_name is not None else ""
    by_exact = {str(p.get("name", "")): p for p in catalog if p.get("name")}
    if name in by_exact:
        return by_exact[name], None

    stripped = name.strip()
    if stripped in by_exact:
        return None, f"产品名称首尾包含多余空格，请使用系统下拉项「{stripped}」"

    collapsed = _collapse_ws(name)
    for exact_name in by_exact:
        if _collapse_ws(exact_name) == collapsed:
            return (
                None,
                f"产品名称连续空格数量与系统不一致，请使用系统下拉项「{exact_name}」",
            )
    return None, f"产品「{stripped or name}」不在系统最新产品清单中"


def validate_and_build_record(
    *,
    worker_type: str,
    work_date_raw: Any,
    worker_names: list[str],
    product_name: str,
    tonnage_raw: Any,
    options_form: dict[str, Any],
    shift: str = "",
    machine_model: str = "",
    load_unload: str = "",
    common_remark: str = "",
    line_remark: str = "",
    extra_warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Validate one record against /api/options/form and return isolated upstream payload + summary."""
    errors: list[str] = []
    warnings: list[str] = list(extra_warnings or [])

    allow_types = list(options_form.get("allow_types") or ["production", "loading"])
    if worker_type not in ("production", "loading"):
        errors.append("工别仅支持生产工（production）或装卸工（loading）")
    elif worker_type not in allow_types:
        errors.append(f"当前账号无权录入该工别（{worker_type}）")

    norm_date = ""
    try:
        norm_date = normalize_date_value(work_date_raw)
    except ValueError as exc:
        errors.append(str(exc))

    opts = options_form.get("options") or {}
    valid_workers = list(opts.get("worker_names") or [])
    valid_worker_set = set(valid_workers)

    clean_workers: list[str] = []
    seen_w: set[str] = set()
    for w in worker_names or []:
        ws = str(w or "").strip()
        if not ws:
            continue
        if ws in seen_w:
            warnings.append(f"工人「{ws}」重复出现，已自动去重")
            continue
        seen_w.add(ws)
        clean_workers.append(ws)

    if not clean_workers:
        errors.append("请至少选择或填写一名工人")
    else:
        unknown_w = [w for w in clean_workers if w not in valid_worker_set]
        if unknown_w:
            errors.append(f"工人不在系统名单中：{'、'.join(unknown_w)}")

    tonnage_dec: Decimal | None = None
    try:
        tonnage_dec = parse_positive_decimal(tonnage_raw, "数量/吨数")
    except ValueError as exc:
        errors.append(str(exc))

    products_map = options_form.get("products") or {}
    catalog = list(products_map.get(worker_type) or [])
    matched_prod: dict[str, Any] | None = None
    if not str(product_name or "").strip():
        errors.append("产品名称不能为空")
    else:
        matched_prod, prod_err = _match_product(str(product_name), catalog)
        if prod_err:
            errors.append(prod_err)

    clean_shift = str(shift or "").strip()
    clean_machine = str(machine_model or "").strip()
    clean_lu = str(load_unload or "").strip()

    if worker_type == "production":
        valid_shifts = list(opts.get("shifts") or [])
        valid_machines = list(opts.get("machine_models") or [])
        if not clean_shift:
            errors.append("生产工必须选择班次")
        elif clean_shift not in valid_shifts:
            errors.append(f"班次「{clean_shift}」不在系统白名单中（可选：{'/'.join(valid_shifts)}）")
        if clean_machine and clean_machine not in valid_machines:
            errors.append(
                f"机子型号「{clean_machine}」不在系统白名单中（可选：{'/'.join(valid_machines)}）"
            )
    elif worker_type == "loading":
        if clean_lu not in ("装货", "卸货"):
            errors.append("装卸工必须选择「装货」或「卸货」")

    merged_remark = merge_remarks(common_remark, line_remark)

    if errors or matched_prod is None or tonnage_dec is None:
        return {
            "valid": False,
            "errors": errors,
            "warnings": warnings,
            "payload": None,
            "preview": None,
        }

    unit_price_dec = Decimal(str(matched_prod["unit_price"]))
    calc = calculate_amounts(tonnage_dec, unit_price_dec, len(clean_workers))

    # Strict field isolation between production and loading payloads
    if worker_type == "production":
        payload: dict[str, Any] = {
            "worker_type": "production",
            "work_date": norm_date,
            "worker_names": clean_workers,
            "shift": clean_shift,
            "machine_model": clean_machine,
            "production_product": matched_prod["name"],
            "tonnage": float(calc["tonnage"]),
            "remark": merged_remark,
        }
    else:
        payload = {
            "worker_type": "loading",
            "work_date": norm_date,
            "worker_names": clean_workers,
            "load_unload": clean_lu,
            "loading_product": matched_prod["name"],
            "tonnage": float(calc["tonnage"]),
            "remark": merged_remark,
        }

    preview = {
        "worker_type": worker_type,
        "work_date": norm_date,
        "worker_names": clean_workers,
        "worker_count": len(clean_workers),
        "shift": clean_shift if worker_type == "production" else None,
        "machine_model": clean_machine if worker_type == "production" else None,
        "load_unload": clean_lu if worker_type == "loading" else None,
        "product": matched_prod["name"],
        "tonnage": str(calc["tonnage"]),
        "unit_price": str(calc["unit_price"]),
        "total_wage": str(calc["total_wage"]),
        "per_worker_tonnage": str(calc["per_worker_tonnage"]),
        "per_worker_wage": str(calc["per_worker_wage"]),
        "remark": merged_remark,
    }
    return {
        "valid": True,
        "errors": [],
        "warnings": warnings,
        "payload": payload,
        "preview": preview,
    }


def validate_web_entry_batch(
    req_data: dict[str, Any], options_form: dict[str, Any]
) -> dict[str, Any]:
    """Validate a web multi-product entry form and return full preview + Decimal totals."""
    worker_type = str(req_data.get("worker_type") or "").strip()
    work_date = req_data.get("work_date")
    worker_names = list(req_data.get("worker_names") or [])
    shift = str(req_data.get("shift") or "")
    machine_model = str(req_data.get("machine_model") or "")
    header_lu = str(req_data.get("load_unload") or "")
    common_remark = str(req_data.get("common_remark") or "")
    items = list(req_data.get("items") or [])

    if not items:
        return {
            "valid": False,
            "errors": ["请至少填写一个产品的数量/吨数（大于 0）"],
            "items": [],
            "summary": None,
        }

    validated_items: list[dict[str, Any]] = []
    batch_errors: list[str] = []
    total_tonnage = Decimal("0.0000")
    total_wage = Decimal("0.00")

    for idx, item in enumerate(items, start=1):
        product_name = str(item.get("product") or "")
        tonnage_raw = item.get("tonnage")
        line_remark = str(item.get("remark") or "")
        row_lu = str(item.get("load_unload") or header_lu)

        res = validate_and_build_record(
            worker_type=worker_type,
            work_date_raw=work_date,
            worker_names=worker_names,
            product_name=product_name,
            tonnage_raw=tonnage_raw,
            options_form=options_form,
            shift=shift if worker_type == "production" else "",
            machine_model=machine_model if worker_type == "production" else "",
            load_unload=row_lu if worker_type == "loading" else "",
            common_remark=common_remark,
            line_remark=line_remark,
        )
        if not res["valid"]:
            for e in res["errors"]:
                msg = f"第 {idx} 项（{product_name or '未选产品'}）：{e}"
                if msg not in batch_errors:
                    batch_errors.append(msg)
        else:
            p = res["preview"]
            total_tonnage += Decimal(p["tonnage"])
            total_wage += Decimal(p["total_wage"])
            validated_items.append(
                {
                    "index": idx,
                    "payload": res["payload"],
                    "preview": p,
                    "warnings": res["warnings"],
                }
            )

    if batch_errors:
        return {
            "valid": False,
            "errors": batch_errors,
            "items": [],
            "summary": None,
        }

    worker_count = len(validated_items[0]["preview"]["worker_names"])
    cnt_dec = Decimal(worker_count)
    return {
        "valid": True,
        "errors": [],
        "items": validated_items,
        "summary": {
            "count": len(validated_items),
            "worker_count": worker_count,
            "total_tonnage": str(total_tonnage.quantize(_Q4, rounding=ROUND_HALF_UP)),
            "total_wage": str(total_wage.quantize(_Q2, rounding=ROUND_HALF_UP)),
            "per_worker_tonnage_total": str(
                (total_tonnage / cnt_dec).quantize(_Q4, rounding=ROUND_HALF_UP)
            ),
            "per_worker_wage_total": str(
                (total_wage / cnt_dec).quantize(_Q2, rounding=ROUND_HALF_UP)
            ),
        },
    }
