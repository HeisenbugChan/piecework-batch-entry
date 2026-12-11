"""Pre-submit multi-date deduplication engine (production vs loading isolated)."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

from app.upstream import UpstreamClient

_TON_EPS = Decimal("0.0001")


def _sorted_workers(rec: dict[str, Any]) -> tuple[str, ...]:
    return tuple(sorted(str(w).strip() for w in (rec.get("worker_names") or []) if str(w).strip()))


def _ton_dec(rec: dict[str, Any]) -> Decimal:
    raw = rec.get("total_tonnage") if "total_tonnage" in rec else rec.get("tonnage", 0)
    return Decimal(str(raw or 0))


def _product_name(rec: dict[str, Any]) -> str:
    return str(rec.get("production_product") or rec.get("loading_product") or "")


def _is_exact_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a.get("work_date") != b.get("work_date"):
        return False
    if a.get("worker_type") != b.get("worker_type"):
        return False
    if _sorted_workers(a) != _sorted_workers(b):
        return False
    if _product_name(a) != _product_name(b):
        return False
    if abs(_ton_dec(a) - _ton_dec(b)) >= _TON_EPS:
        return False
    if a.get("worker_type") == "production":
        return (
            str(a.get("shift") or "") == str(b.get("shift") or "")
            and str(a.get("machine_model") or "") == str(b.get("machine_model") or "")
        )
    return str(a.get("load_unload") or "") == str(b.get("load_unload") or "")


def _suspected_diff_fields(candidate: dict[str, Any], existing: dict[str, Any]) -> list[str] | None:
    """Return list of differing fields if candidate and existing look like suspected duplicate."""
    if candidate.get("work_date") != existing.get("work_date"):
        return None
    if candidate.get("worker_type") != existing.get("worker_type"):
        return None
    if _sorted_workers(candidate) != _sorted_workers(existing):
        return None
    if _product_name(candidate) != _product_name(existing):
        return None

    diffs: list[str] = []
    if candidate.get("worker_type") == "production":
        if str(candidate.get("shift") or "") != str(existing.get("shift") or ""):
            diffs.append("班次")
        if str(candidate.get("machine_model") or "") != str(existing.get("machine_model") or ""):
            diffs.append("机子型号")
    else:
        if str(candidate.get("load_unload") or "") != str(existing.get("load_unload") or ""):
            diffs.append("装/卸")

    if abs(_ton_dec(candidate) - _ton_dec(existing)) >= _TON_EPS:
        diffs.append("数量/吨数")
    if str(candidate.get("remark") or "").strip() != str(existing.get("remark") or "").strip():
        diffs.append("备注")
    return diffs or ["完全一致"]


def _intra_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a.get("work_date") != b.get("work_date"):
        return False
    if a.get("worker_type") != b.get("worker_type"):
        return False
    if _sorted_workers(a) != _sorted_workers(b):
        return False
    if _product_name(a) != _product_name(b):
        return False
    if a.get("worker_type") == "production":
        return str(a.get("shift") or "") == str(b.get("shift") or "")
    return str(a.get("load_unload") or "") == str(b.get("load_unload") or "")


def _brief_existing(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "batch_id": rec.get("batch_id", ""),
        "work_date": rec.get("work_date", ""),
        "worker_type": rec.get("worker_type", ""),
        "shift": rec.get("shift") or "",
        "machine_model": rec.get("machine_model") or "",
        "load_unload": rec.get("load_unload") or "",
        "product": _product_name(rec),
        "total_tonnage": rec.get("total_tonnage", rec.get("tonnage", 0)),
        "total_wage": rec.get("total_wage", 0),
        "worker_count": rec.get("worker_count", len(rec.get("worker_names") or [])),
        "worker_names": list(rec.get("worker_names") or []),
        "remark": rec.get("remark") or "",
    }


def analyze_duplicates(
    items: list[dict[str, Any]],
    existing_by_date: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Annotate each validated item with dedup_status, conflicts, and warnings."""
    counts = {
        "new": 0,
        "exact_duplicate": 0,
        "suspected_duplicate": 0,
        "intra_duplicate": 0,
    }
    annotated: list[dict[str, Any]] = []
    seen_payloads: list[tuple[int, dict[str, Any]]] = []

    for idx, item in enumerate(items, start=1):
        payload = item["payload"]
        wdate = str(payload.get("work_date") or "")
        existing_list = existing_by_date.get(wdate, [])

        exact_hits = [ex for ex in existing_list if _is_exact_match(payload, ex)]
        suspected_hits: list[tuple[dict[str, Any], list[str]]] = []
        if not exact_hits:
            for ex in existing_list:
                diffs = _suspected_diff_fields(payload, ex)
                if diffs is not None:
                    suspected_hits.append((ex, diffs))

        intra_refs = [
            prev_idx for prev_idx, prev_pl in seen_payloads if _intra_match(payload, prev_pl)
        ]

        if exact_hits:
            status = "exact_duplicate"
            default_checked = False
            conflicts = [_brief_existing(h) for h in exact_hits]
            diff_fields: list[str] = []
            reason = f"原站 {wdate} 已存在完全一致记录（#{conflicts[0]['batch_id'][:8]}）"
        elif intra_refs:
            status = "intra_duplicate"
            default_checked = False
            conflicts = []
            diff_fields = []
            reason = f"与本批次前面第 {', #'.join(str(x) for x in intra_refs)} 条重复"
        elif suspected_hits:
            status = "suspected_duplicate"
            default_checked = False
            conflicts = []
            diff_set: list[str] = []
            for ex, diffs in suspected_hits:
                brief = _brief_existing(ex)
                brief["diff_fields"] = diffs
                conflicts.append(brief)
                for df in diffs:
                    if df not in diff_set:
                        diff_set.append(df)
            diff_fields = diff_set
            reason = f"原站 {wdate} 存在同班组同产品记录（差异：{'、'.join(diff_fields)}）"
        else:
            status = "new"
            default_checked = True
            conflicts = []
            diff_fields = []
            reason = "未发现重复"

        counts[status] += 1
        seen_payloads.append((idx, payload))

        empty_machine_warning = (
            payload.get("worker_type") == "production"
            and not str(payload.get("machine_model") or "").strip()
        )

        annotated.append(
            {
                "index": idx,
                "payload": payload,
                "preview": item["preview"],
                "warnings": list(item.get("warnings") or []),
                "dedup_status": status,
                "default_checked": default_checked,
                "reason": reason,
                "diff_fields": diff_fields,
                "conflicts": conflicts,
                "empty_machine_warning": empty_machine_warning,
            }
        )

    return {
        "items": annotated,
        "counts": counts,
        "dates": sorted(existing_by_date.keys()),
    }


async def run_dedup_check(
    upstream: UpstreamClient | Any,
    token: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Fetch upstream records for every involved work_date and evaluate duplicates."""
    unique_dates = sorted(
        {str(it["payload"].get("work_date") or "") for it in items if it.get("payload")}
    )
    results = await asyncio.gather(
        *(upstream.get_records_mine(token, d) for d in unique_dates)
    )
    existing_by_date = dict(zip(unique_dates, results))
    return analyze_duplicates(items, existing_by_date)
