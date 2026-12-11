"""Atomic JSON storage for non-sensitive local configuration and receipts."""

from __future__ import annotations

import copy
import json
import os
import secrets
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


def merge_remarks(common_remark: str | None, line_remark: str | None) -> str:
    """Join non-empty common and line remarks with a single space."""
    parts = [p.strip() for p in (common_remark or "", line_remark or "") if p and p.strip()]
    return " ".join(parts)


class AtomicJsonStore:
    """Thread-safe JSON store using sibling temp file + fsync + os.replace."""

    def __init__(self, path: Path, default: Any) -> None:
        self.path = path
        self._default = copy.deepcopy(default)
        self._lock = threading.Lock()

    def read(self) -> Any:
        with self._lock:
            return self._read_unlocked()

    def _read_unlocked(self) -> Any:
        if not self.path.exists():
            return copy.deepcopy(self._default)
        with self.path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def write(self, data: Any) -> None:
        with self._lock:
            self._write_unlocked(data)

    def update(self, fn: Any) -> Any:
        """Atomically read-modify-write under the per-file lock."""
        with self._lock:
            current = self._read_unlocked()
            updated = fn(current)
            self._write_unlocked(updated)
            return updated

    def _write_unlocked(self, data: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_name = f"{self.path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
        tmp_path = self.path.with_name(tmp_name)
        try:
            with tmp_path.open("w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise


class GroupsStore:
    """Manage saved common worker groups in data/groups.json."""

    def __init__(self, data_dir: Path) -> None:
        self._store = AtomicJsonStore(data_dir / "groups.json", {"groups": []})

    def ensure_initialized(self) -> None:
        if not self._store.path.exists():
            self._store.write({"groups": []})

    def list_groups(self) -> list[dict[str, Any]]:
        data = self._store.read()
        return list(data.get("groups", []))

    def create_group(self, name: str, worker_names: list[str]) -> dict[str, Any]:
        clean_name = name.strip()
        clean_workers = _dedupe_names(worker_names)
        if not clean_name:
            raise ValueError("班组名称不能为空")
        if not clean_workers:
            raise ValueError("请至少选择一名工人")

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        new_item = {
            "id": uuid.uuid4().hex[:12],
            "name": clean_name,
            "worker_names": clean_workers,
            "updated_at": now,
        }

        def _apply(doc: dict[str, Any]) -> dict[str, Any]:
            groups = list(doc.get("groups", []))
            groups.append(new_item)
            return {"groups": groups}

        self._store.update(_apply)
        return new_item

    def update_group(
        self, group_id: str, name: str, worker_names: list[str]
    ) -> dict[str, Any]:
        clean_name = name.strip()
        clean_workers = _dedupe_names(worker_names)
        if not clean_name:
            raise ValueError("班组名称不能为空")
        if not clean_workers:
            raise ValueError("请至少选择一名工人")

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        holder: dict[str, Any] = {}

        def _apply(doc: dict[str, Any]) -> dict[str, Any]:
            groups = list(doc.get("groups", []))
            for idx, g in enumerate(groups):
                if g.get("id") == group_id:
                    updated = {
                        "id": group_id,
                        "name": clean_name,
                        "worker_names": clean_workers,
                        "updated_at": now,
                    }
                    groups[idx] = updated
                    holder["item"] = updated
                    return {"groups": groups}
            raise KeyError("班组不存在")

        self._store.update(_apply)
        return holder["item"]

    def delete_group(self, group_id: str) -> bool:
        removed = {"ok": False}

        def _apply(doc: dict[str, Any]) -> dict[str, Any]:
            groups = list(doc.get("groups", []))
            filtered = [g for g in groups if g.get("id") != group_id]
            removed["ok"] = len(filtered) != len(groups)
            return {"groups": filtered}

        self._store.update(_apply)
        return removed["ok"]


class PinnedStore:
    """Manage pinned frequent products in data/pinned.json."""

    def __init__(self, data_dir: Path) -> None:
        self._store = AtomicJsonStore(
            data_dir / "pinned.json", {"production": [], "loading": []}
        )

    def ensure_initialized(self) -> None:
        if not self._store.path.exists():
            self._store.write({"production": [], "loading": []})

    def get_pinned(self) -> dict[str, list[str]]:
        data = self._store.read()
        return {
            "production": list(data.get("production", [])),
            "loading": list(data.get("loading", [])),
        }

    def set_pinned(self, worker_type: str, products: list[str]) -> dict[str, list[str]]:
        if worker_type not in ("production", "loading"):
            raise ValueError("worker_type 仅支持 production 或 loading")
        clean = _dedupe_names(products)

        def _apply(doc: dict[str, Any]) -> dict[str, Any]:
            out = {
                "production": list(doc.get("production", [])),
                "loading": list(doc.get("loading", [])),
            }
            out[worker_type] = clean
            return out

        return self._store.update(_apply)


class ReceiptsStore:
    """Manage non-sensitive batch submission receipts in data/receipts.json."""

    def __init__(self, data_dir: Path) -> None:
        self._store = AtomicJsonStore(data_dir / "receipts.json", {"jobs": []})

    def ensure_initialized(self) -> None:
        if not self._store.path.exists():
            self._store.write({"jobs": []})

    def list_jobs(self) -> list[dict[str, Any]]:
        data = self._store.read()
        jobs = list(data.get("jobs", []))
        jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
        return jobs

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        for j in self.list_jobs():
            if j.get("job_id") == job_id:
                return j
        return None

    def create_job(self, job: dict[str, Any]) -> dict[str, Any]:
        def _apply(doc: dict[str, Any]) -> dict[str, Any]:
            jobs = list(doc.get("jobs", []))
            jobs.append(copy.deepcopy(job))
            return {"jobs": jobs}

        self._store.update(_apply)
        return copy.deepcopy(job)

    def update_job(self, job: dict[str, Any]) -> dict[str, Any]:
        def _apply(doc: dict[str, Any]) -> dict[str, Any]:
            jobs = list(doc.get("jobs", []))
            for idx, existing in enumerate(jobs):
                if existing.get("job_id") == job.get("job_id"):
                    jobs[idx] = copy.deepcopy(job)
                    return {"jobs": jobs}
            jobs.append(copy.deepcopy(job))
            return {"jobs": jobs}

        self._store.update(_apply)
        return copy.deepcopy(job)

    def recover_stale_submitting(self) -> int:
        """Convert any interrupted 'submitting' items back to 'unknown' on startup."""
        changed = {"count": 0}
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        def _apply(doc: dict[str, Any]) -> dict[str, Any]:
            jobs = list(doc.get("jobs", []))
            for job in jobs:
                job_touched = False
                for item in job.get("items", []):
                    if item.get("status") == "submitting":
                        item["status"] = "unknown"
                        item["error"] = "上次提交过程中程序意外中断，请先查后补核实是否已入库"
                        job_touched = True
                        changed["count"] += 1
                if job_touched:
                    job["updated_at"] = now
                    job["status"] = summarize_job_status(job.get("items", []))
            return {"jobs": jobs}

        self._store.update(_apply)
        return changed["count"]


def summarize_job_status(items: list[dict[str, Any]]) -> str:
    """Compute overall job status from item states."""
    statuses = [it.get("status") for it in items]
    active = [s for s in statuses if s != "skipped"]
    if not active:
        return "completed"
    if any(s == "submitting" for s in active):
        return "running"
    if all(s == "success" for s in active):
        return "completed"
    if any(s == "unknown" for s in active):
        return "needs_verification"
    if any(s == "failed" for s in active) or (
        any(s == "success" for s in active) and any(s == "pending" for s in active)
    ):
        return "partial"
    if all(s == "pending" for s in active):
        return "pending"
    return "partial"


def _dedupe_names(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        val = (raw or "").strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out
