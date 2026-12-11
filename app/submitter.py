"""Sequential batch submission state machine, crash-safe receipts, and reconciliation."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.dedup import _is_exact_match
from app.storage import ReceiptsStore, summarize_job_status
from app.upstream import UpstreamAuthError, UpstreamError, UpstreamTimeoutError

logger = logging.getLogger("wage_helper")

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")
_TON_EPS = Decimal("0.0001")
_WAGE_EPS = Decimal("0.02")


class SubmissionBusyError(Exception):
    """Raised when another submission or resume operation is already in progress."""


class BatchSubmitter:
    """Manage sequential POST /api/records submission, timeout recovery, and reconciliation."""

    def __init__(self, upstream: Any, receipts_store: ReceiptsStore) -> None:
        self._upstream = upstream
        self._receipts = receipts_store
        self._lock = asyncio.Lock()

    def is_busy(self) -> bool:
        """Return True while a batch submission or resume operation holds the lock."""
        return self._lock.locked()

    async def _capture_baselines(
        self, token: str, dates: list[str]
    ) -> dict[str, dict[str, Any]]:
        baselines: dict[str, dict[str, Any]] = {}
        if not dates:
            return baselines
        mine_calls = [self._upstream.get_records_mine(token, d) for d in dates]
        sum_calls = [self._upstream.get_records_mine_summary(token, d) for d in dates]
        all_res = await asyncio.gather(*mine_calls, *sum_calls)
        n = len(dates)
        for i, d in enumerate(dates):
            batches = all_res[i]
            summary = all_res[n + i]
            baselines[d] = {
                "work_date": d,
                "count": len(batches),
                "total_tonnage": str(
                    Decimal(str(summary.get("total_tonnage", 0) or 0)).quantize(
                        _Q4, rounding=ROUND_HALF_UP
                    )
                ),
                "total_wage": str(
                    Decimal(str(summary.get("total_wage", 0) or 0)).quantize(
                        _Q2, rounding=ROUND_HALF_UP
                    )
                ),
                "existing_batch_ids": [
                    str(b.get("batch_id")) for b in batches if b.get("batch_id")
                ],
            }
        return baselines

    async def _reconcile_and_backfill(
        self,
        token: str,
        job: dict[str, Any],
        baselines: dict[str, dict[str, Any]],
        newly_succeeded_ids: set[str],
    ) -> dict[str, Any]:
        """Compare after - baseline against expected succeeded items and backfill batch_ids."""
        involved_dates = sorted(baselines.keys())
        if not involved_dates:
            return {"all_matched": True, "checked_at": _now_str(), "dates": []}

        mine_calls = [self._upstream.get_records_mine(token, d) for d in involved_dates]
        sum_calls = [
            self._upstream.get_records_mine_summary(token, d) for d in involved_dates
        ]
        all_res = await asyncio.gather(*mine_calls, *sum_calls)
        n = len(involved_dates)

        # Claimed batch_ids across existing job items so we never assign same batch_id twice
        claimed_ids: set[str] = {
            str(it.get("batch_id"))
            for it in job.get("items", [])
            if it.get("batch_id")
        }

        date_reports: list[dict[str, Any]] = []
        all_matched = True

        for i, d in enumerate(involved_dates):
            after_batches = all_res[i]
            after_summary = all_res[n + i]
            base = baselines[d]

            base_ids = set(base.get("existing_batch_ids", []))
            after_count = len(after_batches)
            after_tons = Decimal(str(after_summary.get("total_tonnage", 0) or 0)).quantize(
                _Q4, rounding=ROUND_HALF_UP
            )
            after_wage = Decimal(str(after_summary.get("total_wage", 0) or 0)).quantize(
                _Q2, rounding=ROUND_HALF_UP
            )

            delta_count = after_count - int(base.get("count", 0))
            delta_tons = (after_tons - Decimal(base.get("total_tonnage", "0.0000"))).quantize(
                _Q4, rounding=ROUND_HALF_UP
            )
            delta_wage = (after_wage - Decimal(base.get("total_wage", "0.00"))).quantize(
                _Q2, rounding=ROUND_HALF_UP
            )

            round_success_items = [
                it
                for it in job.get("items", [])
                if it.get("item_id") in newly_succeeded_ids
                and it.get("status") == "success"
                and it.get("payload", {}).get("work_date") == d
            ]
            exp_count = len(round_success_items)
            exp_tons = sum(
                (Decimal(it["preview"]["tonnage"]) for it in round_success_items),
                Decimal("0.0000"),
            ).quantize(_Q4, rounding=ROUND_HALF_UP)
            exp_wage = sum(
                (Decimal(it["preview"]["total_wage"]) for it in round_success_items),
                Decimal("0.00"),
            ).quantize(_Q2, rounding=ROUND_HALF_UP)

            # Backfill missing batch_id & confirm each item exists in upstream
            unverified_items: list[str] = []
            for it in round_success_items:
                bid = str(it.get("batch_id") or "")
                if bid:
                    matched = any(str(b.get("batch_id")) == bid for b in after_batches)
                    if not matched:
                        unverified_items.append(it["preview"]["product"])
                    continue
                # Find a matching newly-appeared upstream batch
                found_bid = ""
                for b in after_batches:
                    cand_id = str(b.get("batch_id") or "")
                    if not cand_id or cand_id in base_ids or cand_id in claimed_ids:
                        continue
                    if _is_exact_match(it["payload"], b):
                        found_bid = cand_id
                        break
                if found_bid:
                    it["batch_id"] = found_bid
                    claimed_ids.add(found_bid)
                else:
                    unverified_items.append(it["preview"]["product"])

            # Include any unknown items in this date as reconciliation warning too
            unknown_count = sum(
                1
                for it in job.get("items", [])
                if it.get("status") == "unknown"
                and it.get("payload", {}).get("work_date") == d
            )

            matched = (
                delta_count == exp_count
                and abs(delta_tons - exp_tons) < _TON_EPS
                and abs(delta_wage - exp_wage) <= _WAGE_EPS
                and not unverified_items
                and unknown_count == 0
            )
            if not matched:
                all_matched = False

            date_reports.append(
                {
                    "work_date": d,
                    "baseline_count": base.get("count", 0),
                    "baseline_tonnage": base.get("total_tonnage", "0.0000"),
                    "baseline_wage": base.get("total_wage", "0.00"),
                    "after_count": after_count,
                    "after_tonnage": str(after_tons),
                    "after_wage": str(after_wage),
                    "delta_count": delta_count,
                    "delta_tonnage": str(delta_tons),
                    "delta_wage": str(delta_wage),
                    "expected_count": exp_count,
                    "expected_tonnage": str(exp_tons),
                    "expected_wage": str(exp_wage),
                    "unverified_products": unverified_items,
                    "unknown_count": unknown_count,
                    "matched": matched,
                }
            )

        return {
            "all_matched": all_matched,
            "checked_at": _now_str(),
            "dates": date_reports,
        }

    async def submit_new_job(
        self,
        token: str,
        *,
        source: str,
        items_input: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self._lock.locked():
            raise SubmissionBusyError("当前已有正在提交的任务，请等待完成后再试")

        async with self._lock:
            now = _now_str()
            job_items: list[dict[str, Any]] = []
            selected_dates: set[str] = set()

            for idx, entry in enumerate(items_input, start=1):
                selected = bool(entry.get("selected", True))
                status = "pending" if selected else "skipped"
                if selected:
                    selected_dates.add(str(entry["payload"].get("work_date") or ""))
                job_items.append(
                    {
                        "item_id": uuid.uuid4().hex[:10],
                        "index": idx,
                        "status": status,
                        "dedup_status": entry.get("dedup_status", "new"),
                        "payload": entry["payload"],
                        "preview": entry["preview"],
                        "batch_id": "",
                        "error": "",
                        "server_receipt": None,
                        "updated_at": now,
                    }
                )

            if not selected_dates:
                raise ValueError("请至少勾选一条记录再提交")

            baselines = await self._capture_baselines(token, sorted(selected_dates))

            job = {
                "job_id": uuid.uuid4().hex[:12],
                "source": source,
                "created_at": now,
                "updated_at": now,
                "status": "running",
                "baselines": baselines,
                "items": job_items,
                "reconciliation": None,
            }
            self._receipts.create_job(job)

            newly_succeeded: set[str] = set()
            await self._execute_sequential_items(
                token, job, [it["item_id"] for it in job_items if it["status"] == "pending"], newly_succeeded
            )

            try:
                recon = await self._reconcile_and_backfill(
                    token, job, baselines, newly_succeeded
                )
            except UpstreamError as exc:
                recon = {
                    "all_matched": False,
                    "checked_at": _now_str(),
                    "error": f"提交后核账拉取失败：{exc}",
                    "dates": [],
                }
            job["reconciliation"] = recon
            job["updated_at"] = _now_str()
            job["status"] = summarize_job_status(job["items"])
            self._receipts.update_job(job)
            return job

    async def _execute_sequential_items(
        self,
        token: str,
        job: dict[str, Any],
        target_item_ids: list[str],
        newly_succeeded: set[str],
    ) -> None:
        id_set = set(target_item_ids)
        for item in job["items"]:
            if item["item_id"] not in id_set:
                continue
            if item["status"] == "success":
                # Hard safeguard: NEVER re-submit already succeeded items
                continue

            # Persist 'submitting' BEFORE calling POST /api/records (crash-safe)
            item["status"] = "submitting"
            item["error"] = ""
            item["updated_at"] = _now_str()
            job["updated_at"] = item["updated_at"]
            job["status"] = "running"
            self._receipts.update_job(job)

            try:
                resp = await self._upstream.create_record(token, item["payload"])
            except UpstreamTimeoutError as exc:
                item["status"] = "unknown"
                item["error"] = str(exc)
                item["updated_at"] = _now_str()
                job["updated_at"] = item["updated_at"]
                job["status"] = summarize_job_status(job["items"])
                self._receipts.update_job(job)
                logger.warning(
                    "Submission interrupted with unknown state on job=%s item=%s",
                    job["job_id"],
                    item["item_id"],
                )
                break
            except (UpstreamAuthError, UpstreamError) as exc:
                item["status"] = "failed"
                item["error"] = str(exc)
                item["updated_at"] = _now_str()
                job["updated_at"] = item["updated_at"]
                job["status"] = summarize_job_status(job["items"])
                self._receipts.update_job(job)
                logger.warning(
                    "Submission failed on job=%s item=%s: %s",
                    job["job_id"],
                    item["item_id"],
                    exc,
                )
                break

            item["status"] = "success"
            item["batch_id"] = str(resp.get("batch_id") or "")
            item["server_receipt"] = resp
            item["error"] = ""
            item["updated_at"] = _now_str()
            newly_succeeded.add(item["item_id"])
            job["updated_at"] = item["updated_at"]
            self._receipts.update_job(job)

    async def check_job_for_resume(self, token: str, job_id: str) -> dict[str, Any]:
        """Step 1 of check-before-resume: query upstream dates & promote confirmed unknown items."""
        job = self._receipts.get_job(job_id)
        if not job:
            raise KeyError("任务回执不存在")

        unresolved = [
            it
            for it in job.get("items", [])
            if it.get("status") in ("unknown", "failed", "pending")
        ]
        if not unresolved:
            raise ValueError("该任务所有勾选记录均已成功，禁止重复提交")

        dates = sorted({str(it["payload"].get("work_date") or "") for it in unresolved})
        mine_lists = await asyncio.gather(
            *(self._upstream.get_records_mine(token, d) for d in dates)
        )
        upstream_by_date = dict(zip(dates, mine_lists))

        claimed_ids: set[str] = {
            str(it.get("batch_id"))
            for it in job.get("items", [])
            if it.get("status") == "success" and it.get("batch_id")
        }

        promoted: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []

        for it in job["items"]:
            st = it.get("status")
            if st not in ("unknown", "failed", "pending"):
                continue

            d = str(it["payload"].get("work_date") or "")
            batches = upstream_by_date.get(d, [])
            matched_batch = None
            if st in ("unknown", "failed"):
                for b in batches:
                    bid = str(b.get("batch_id") or "")
                    if bid and bid in claimed_ids:
                        continue
                    if _is_exact_match(it["payload"], b):
                        matched_batch = b
                        break

            if matched_batch is not None:
                bid = str(matched_batch.get("batch_id") or "")
                if bid:
                    claimed_ids.add(bid)
                it["status"] = "success"
                it["batch_id"] = bid
                it["error"] = ""
                it["resolved_by_check"] = True
                it["updated_at"] = _now_str()
                promoted.append(
                    {
                        "item_id": it["item_id"],
                        "product": it["preview"]["product"],
                        "work_date": d,
                        "batch_id": bid,
                    }
                )
            else:
                candidates.append(
                    {
                        "item_id": it["item_id"],
                        "index": it["index"],
                        "previous_status": st,
                        "error": it.get("error", ""),
                        "payload": it["payload"],
                        "preview": it["preview"],
                        "confirmed_absent": True,
                    }
                )

        job["updated_at"] = _now_str()
        job["status"] = summarize_job_status(job["items"])
        self._receipts.update_job(job)

        return {
            "job": job,
            "promoted_count": len(promoted),
            "promoted": promoted,
            "candidates": candidates,
        }

    async def resume_job(
        self, token: str, job_id: str, item_ids: list[str]
    ) -> dict[str, Any]:
        """Step 2 of check-before-resume: submit only human-confirmed non-success items."""
        if self._lock.locked():
            raise SubmissionBusyError("当前已有正在提交的任务，请等待完成后再试")

        async with self._lock:
            job = self._receipts.get_job(job_id)
            if not job:
                raise KeyError("任务回执不存在")

            req_ids = set(item_ids)
            if not req_ids:
                raise ValueError("请至少选择一条待续传记录")

            target_items = [it for it in job["items"] if it["item_id"] in req_ids]
            if not target_items:
                raise ValueError("未找到匹配的待续传记录")

            for it in target_items:
                if it["status"] == "success":
                    raise ValueError(
                        f"第 {it['index']} 条（{it['preview']['product']}）已提交成功，禁止重复提交"
                    )
                if it["status"] == "skipped":
                    raise ValueError(
                        f"第 {it['index']} 条（{it['preview']['product']}）为已跳过记录"
                    )

            dates = sorted({str(it["payload"].get("work_date") or "") for it in target_items})
            baselines = await self._capture_baselines(token, dates)

            newly_succeeded: set[str] = set()
            await self._execute_sequential_items(
                token, job, [it["item_id"] for it in target_items], newly_succeeded
            )

            try:
                recon = await self._reconcile_and_backfill(
                    token, job, baselines, newly_succeeded
                )
            except UpstreamError as exc:
                recon = {
                    "all_matched": False,
                    "checked_at": _now_str(),
                    "error": f"续传后核账拉取失败：{exc}",
                    "dates": [],
                }
            job["reconciliation"] = recon
            job["updated_at"] = _now_str()
            job["status"] = summarize_job_status(job["items"])
            self._receipts.update_job(job)
            return job


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
