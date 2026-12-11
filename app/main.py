"""FastAPI application for the local piece-rate wage entry helper (Phase 2)."""

from __future__ import annotations

import asyncio
import hmac
import inspect
import ipaddress
import math
import os
import re
import socket
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.auth_store import PinSessionStore, UpstreamAuthStore
from app.config import APP_ID, Settings, setup_logging
from app.dedup import run_dedup_check
from app.demo_upstream import DemoUpstream
from app.excel_io import generate_template_bytes, parse_and_validate_excel
from app.network_info import detect_lan_ip, get_network_info
from app.storage import GroupsStore, PinnedStore, ReceiptsStore
from app.submitter import BatchSubmitter, SubmissionBusyError
from app.upstream import UpstreamAuthError, UpstreamClient, UpstreamError
from app.validator import validate_web_entry_batch

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PinVerifyReq(BaseModel):
    pin: str = Field(..., min_length=1, max_length=32)


class LoginReq(BaseModel):
    phone: str = Field(..., min_length=1, max_length=32)
    password: str = Field(..., min_length=1, max_length=128)


class GroupReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    worker_names: list[str] = Field(default_factory=list)


class PinnedReq(BaseModel):
    worker_type: str = Field(..., pattern="^(production|loading)$")
    products: list[str] = Field(default_factory=list)


class EntryItemReq(BaseModel):
    product: str = Field(..., min_length=1)
    tonnage: float | str
    remark: str = ""
    load_unload: str = ""


class EntryPreviewReq(BaseModel):
    worker_type: str = Field(..., pattern="^(production|loading)$")
    work_date: str
    worker_names: list[str] = Field(default_factory=list)
    shift: str = ""
    machine_model: str = ""
    load_unload: str = ""
    common_remark: str = ""
    items: list[EntryItemReq] = Field(default_factory=list)


class DedupItemReq(BaseModel):
    payload: dict[str, Any]
    preview: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class DedupCheckReq(BaseModel):
    items: list[DedupItemReq] = Field(default_factory=list)


class SubmitItemReq(BaseModel):
    payload: dict[str, Any]
    preview: dict[str, Any]
    dedup_status: str = "new"
    selected: bool = True


class SubmitJobReq(BaseModel):
    source: str = Field(default="web", pattern="^(web|excel)$")
    items: list[SubmitItemReq] = Field(default_factory=list)


class ResumeJobReq(BaseModel):
    item_ids: list[str] = Field(default_factory=list)


class RecordEditReq(BaseModel):
    worker_type: Literal["production", "loading"]
    work_date: str
    worker_names: list[str] = Field(default_factory=list)
    tonnage: float
    shift: str = ""
    machine_model: str = ""
    production_product: str = ""
    load_unload: str = ""
    loading_product: str = ""
    remark: str = ""


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _schedule_process_exit(delay: float = 0.4) -> None:
    """Schedule process exit slightly after HTTP response is flushed."""
    threading.Timer(delay, lambda: os._exit(0)).start()


def _extract_host_name(host_header: str) -> str:
    raw = (host_header or "").strip().lower()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        if end != -1:
            return raw[: end + 1]
        return raw
    return raw.split(":", 1)[0]


def _normalize_ip(raw: str) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return ""
    if "%" in s:
        s = s.split("%", 1)[0]
    if s.startswith("::ffff:"):
        s = s[7:]
    return s


def _get_local_machine_ips() -> set[str]:
    ips: set[str] = {"127.0.0.1", "::1"}
    lan_ip = _normalize_ip(detect_lan_ip())
    if lan_ip:
        ips.add(lan_ip)
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None):
            addr = _normalize_ip(str(info[4][0]))
            if addr:
                ips.add(addr)
    except OSError:
        pass
    return ips


def _is_loopback_request(request: Request) -> bool:
    """Return True for direct loopback or local-machine-IP requests with a local Host header."""
    host_name = _extract_host_name(request.headers.get("host", ""))
    if host_name not in {"", "127.0.0.1", "localhost", "[::1]"}:
        return False
    client_host = _normalize_ip(request.client.host if request.client else "")
    if not client_host:
        return False
    try:
        if ipaddress.ip_address(client_host).is_loopback:
            return True
    except ValueError:
        return False
    return client_host in _get_local_machine_ips()


def _validate_date(date_str: str) -> str:
    clean = (date_str or "").strip()
    if not _DATE_RE.match(clean):
        raise HTTPException(status_code=422, detail="日期格式必须为 YYYY-MM-DD")
    try:
        datetime.strptime(clean, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="无效日期，请重新选择") from exc
    return clean


def create_app(
    settings: Settings | None = None,
    upstream_client: Any = None,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    logger = setup_logging(cfg.logs_dir, active_pin=cfg.access_pin)

    pin_store = PinSessionStore(cfg.access_pin)
    auth_store = UpstreamAuthStore()
    groups_store = GroupsStore(cfg.data_dir)
    pinned_store = PinnedStore(cfg.data_dir)
    receipts_store = ReceiptsStore(cfg.data_dir)

    owns_client = upstream_client is None
    if upstream_client is not None:
        upstream = upstream_client
    elif cfg.demo_mode:
        upstream = DemoUpstream()
    else:
        upstream = UpstreamClient(
            base_url=cfg.upstream_base_url,
            direct_ip=cfg.direct_ip,
        )
    submitter = BatchSubmitter(upstream, receipts_store)
    in_flight_batches: set[str] = set()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        groups_store.ensure_initialized()
        pinned_store.ensure_initialized()
        receipts_store.ensure_initialized()
        if cfg.demo_mode:
            if not groups_store.list_groups():
                groups_store.create_group("一车间甲班常用", ["张伟", "李强", "王磊"])
            cur_pinned = pinned_store.get_pinned()
            if not cur_pinned.get("production"):
                pinned_store.set_pinned("production", ["A100标准品/吨", "M200改性品/吨"])
            if not cur_pinned.get("loading"):
                pinned_store.set_pinned("loading", ["成品库装卸费：装货10元/吨"])
        recovered = receipts_store.recover_stale_submitting()
        if recovered:
            logger.warning("Recovered %d interrupted submitting items -> unknown", recovered)
        logger.info(
            "Local helper started on %s:%s (upstream=%s)",
            cfg.host,
            cfg.port,
            cfg.upstream_base_url,
        )
        try:
            yield
        finally:
            await auth_store.clear()
            if owns_client:
                await upstream.aclose()
            logger.info("Local helper stopped and in-memory credentials cleared")

    fastapi_kwargs: dict[str, Any] = {
        "title": "计件批量录入助手",
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
        "lifespan": lifespan,
    }
    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        fastapi_kwargs["telemetry"] = {
            "tracing": False,
            "metrics": False,
            "logs": False,
            "auto_configure": False,
        }
    app = FastAPI(**fastapi_kwargs)

    app.state.settings = cfg
    app.state.pin_store = pin_store
    app.state.auth_store = auth_store
    app.state.groups_store = groups_store
    app.state.pinned_store = pinned_store
    app.state.receipts_store = receipts_store
    app.state.upstream = upstream
    app.state.submitter = submitter

    def require_pin(request: Request) -> str:
        sid = request.cookies.get(PinSessionStore.COOKIE_NAME)
        if pin_store.is_valid(sid):
            return sid  # type: ignore[return-value]
        if _is_loopback_request(request):
            return "loopback"
        raise HTTPException(
            status_code=401,
            detail={"message": "请输入本地访问口令", "code": "PIN_REQUIRED"},
        )

    async def require_upstream_token() -> str:
        token = await auth_store.get_token()
        if not token:
            raise HTTPException(
                status_code=401,
                detail={"message": "请先登录原工资系统", "code": "UPSTREAM_AUTH_REQUIRED"},
            )
        return token

    static_dir = cfg.static_dir
    if static_dir and static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/")
    async def index(local_token: str = Query(default="")) -> Response:
        if local_token and cfg.local_launch_token and hmac.compare_digest(
            local_token, cfg.local_launch_token
        ):
            new_sid = pin_store.create_session()
            resp = RedirectResponse(
                url="/",
                status_code=302,
                headers={"Cache-Control": "no-store"},
            )
            resp.set_cookie(
                key=PinSessionStore.COOKIE_NAME,
                value=new_sid,
                httponly=True,
                samesite="lax",
                path="/",
            )
            return resp
        if not static_dir or not (static_dir / "index.html").exists():
            raise HTTPException(status_code=404, detail="前端资源缺失")
        return FileResponse(
            str(static_dir / "index.html"),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    @app.get("/api/health")
    async def root_health() -> dict[str, Any]:
        return {
            "ok": True,
            "app_id": APP_ID,
            "phase": 4,
            "port": cfg.port,
            "demo_mode": cfg.demo_mode,
        }

    @app.get("/api/local/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "app_id": APP_ID,
            "phase": 4,
            "port": cfg.port,
            "demo_mode": cfg.demo_mode,
        }

    @app.get("/api/local/pin/status")
    async def pin_status(request: Request, response: Response) -> dict[str, bool]:
        response.headers["Cache-Control"] = "no-store"
        sid = request.cookies.get(PinSessionStore.COOKIE_NAME)
        if pin_store.is_valid(sid):
            return {"verified": True}
        if _is_loopback_request(request):
            new_sid = pin_store.create_session()
            response.set_cookie(
                key=PinSessionStore.COOKIE_NAME,
                value=new_sid,
                httponly=True,
                samesite="lax",
                path="/",
            )
            return {"verified": True}
        logger.info(
            "PIN gate required for client=%s host=%s",
            request.client.host if request.client else "",
            request.headers.get("host", ""),
        )
        return {"verified": False}

    @app.post("/api/local/pin/verify")
    async def pin_verify(body: PinVerifyReq, request: Request, response: Response) -> dict[str, bool]:
        client_ip = request.client.host if request.client else "unknown"
        ok, err_msg = pin_store.verify_pin(body.pin, client_ip=client_ip)
        if not ok:
            logger.warning("PIN verification failed from %s", client_ip)
            raise HTTPException(status_code=401, detail=err_msg)

        sid = pin_store.create_session()
        response.set_cookie(
            key=PinSessionStore.COOKIE_NAME,
            value=sid,
            httponly=True,
            samesite="lax",
            path="/",
        )
        logger.info("PIN verified from %s", client_ip)
        return {"verified": True}

    @app.post("/api/local/pin/logout")
    async def pin_logout(request: Request, response: Response) -> dict[str, bool]:
        sid = request.cookies.get(PinSessionStore.COOKIE_NAME)
        pin_store.revoke(sid)
        response.delete_cookie(key=PinSessionStore.COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/api/local/network-info")
    async def network_info(_sid: str = Depends(require_pin)) -> dict[str, Any]:
        info = get_network_info(cfg.port, cfg.upstream_base_url)
        info["access_pin"] = cfg.access_pin
        info["demo_mode"] = cfg.demo_mode
        return info

    @app.post("/api/shutdown")
    async def shutdown_server(_sid: str = Depends(require_pin)) -> dict[str, Any]:
        if submitter.is_busy():
            raise HTTPException(
                status_code=409,
                detail="当前正在批量提交工资单，请等待提交完成后再退出助手",
            )
        await auth_store.clear()
        logger.info("Shutdown requested from UI; in-memory credentials cleared")
        print("[shutdown] received exit request from UI, stopping...", flush=True)
        _schedule_process_exit(0.4)
        return {"ok": True, "message": "计件批量录入助手后台服务已安全关闭"}

    @app.get("/api/local/session")
    async def get_session(
        verify: bool = Query(default=False),
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        if verify:
            token = await auth_store.get_token()
            if token:
                try:
                    await upstream.me(token)
                except UpstreamAuthError:
                    await auth_store.clear()
                    logger.info("Shared upstream session expired and cleared")
                except UpstreamError:
                    pass
        return await auth_store.public_state()

    @app.post("/api/local/auth/login")
    async def upstream_login(
        body: LoginReq,
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        phone = body.phone.strip()
        if not phone or not body.password:
            raise HTTPException(status_code=422, detail="请输入手机号和密码")
        try:
            login_resp = await upstream.login(phone, body.password)
            token = login_resp.get("token")
            user = login_resp.get("user") or {}
            if not token:
                raise UpstreamError("原系统未返回有效登录凭证", status_code=502)
            options_form = await upstream.get_options_form(token)
        except UpstreamAuthError as exc:
            logger.warning("Upstream login rejected (status=%s)", exc.status_code)
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            logger.warning("Upstream login failed: %s", exc)
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        await auth_store.set_session(token, user, options_form)
        logger.info(
            "Upstream login succeeded for role=%s factory=%s",
            user.get("role"),
            user.get("factory"),
        )
        return await auth_store.public_state()

    @app.post("/api/local/auth/logout")
    async def upstream_logout(_sid: str = Depends(require_pin)) -> dict[str, bool]:
        token = await auth_store.get_token()
        if token:
            await upstream.logout(token)
        await auth_store.clear()
        logger.info("Upstream session logged out and cleared")
        return {"ok": True}

    @app.post("/api/local/options/refresh")
    async def refresh_options(_sid: str = Depends(require_pin)) -> dict[str, Any]:
        token = await require_upstream_token()
        try:
            user, options_form = await asyncio.gather(
                upstream.me(token),
                upstream.get_options_form(token),
            )
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        await auth_store.update_options(options_form, user=user)
        logger.info("Refreshed options/form from upstream")
        return await auth_store.public_state()

    @app.get("/api/local/groups")
    async def list_groups(_sid: str = Depends(require_pin)) -> dict[str, Any]:
        return {"groups": groups_store.list_groups()}

    @app.post("/api/local/groups")
    async def create_group(
        body: GroupReq, _sid: str = Depends(require_pin)
    ) -> dict[str, Any]:
        try:
            item = groups_store.create_group(body.name, body.worker_names)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"group": item, "groups": groups_store.list_groups()}

    @app.put("/api/local/groups/{gid}")
    async def update_group(
        gid: str, body: GroupReq, _sid: str = Depends(require_pin)
    ) -> dict[str, Any]:
        try:
            item = groups_store.update_group(gid, body.name, body.worker_names)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="班组不存在") from exc
        return {"group": item, "groups": groups_store.list_groups()}

    @app.delete("/api/local/groups/{gid}")
    async def delete_group(
        gid: str, _sid: str = Depends(require_pin)
    ) -> dict[str, Any]:
        ok = groups_store.delete_group(gid)
        if not ok:
            raise HTTPException(status_code=404, detail="班组不存在")
        return {"ok": True, "groups": groups_store.list_groups()}

    @app.get("/api/local/pinned")
    async def get_pinned(_sid: str = Depends(require_pin)) -> dict[str, Any]:
        return pinned_store.get_pinned()

    @app.put("/api/local/pinned")
    async def set_pinned(
        body: PinnedReq, _sid: str = Depends(require_pin)
    ) -> dict[str, Any]:
        try:
            return pinned_store.set_pinned(body.worker_type, body.products)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/local/records/mine")
    async def get_records_mine(
        work_date: str | None = Query(default=None),
        shift: str = Query(default=""),
        product: str = Query(default=""),
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        target_date = _validate_date(work_date if work_date else _today_str())
        token = await require_upstream_token()
        try:
            batches, summary = await asyncio.gather(
                upstream.get_records_mine(
                    token, target_date, shift=shift.strip(), product=product.strip()
                ),
                upstream.get_records_mine_summary(
                    token, target_date, shift=shift.strip(), product=product.strip()
                ),
            )
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        return {
            "work_date": target_date,
            "batches": batches,
            "summary": summary,
        }

    @app.post("/api/local/records/{batch_id}/edit")
    async def edit_record(
        batch_id: str,
        body: RecordEditReq,
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        bid = (batch_id or "").strip()
        if not bid:
            raise HTTPException(status_code=422, detail="缺少记录批次号")
        target_date = _validate_date(body.work_date)
        if not math.isfinite(body.tonnage) or body.tonnage <= 0:
            raise HTTPException(status_code=422, detail="吨数必须大于 0")

        dedup_workers: list[str] = []
        seen_workers: set[str] = set()
        for w in body.worker_names:
            name = (w or "").strip()
            if name and name not in seen_workers:
                seen_workers.add(name)
                dedup_workers.append(name)
        if not dedup_workers:
            raise HTTPException(status_code=422, detail="请至少选择一名工人")

        payload: dict[str, Any] = {
            "worker_names": dedup_workers,
            "tonnage": float(body.tonnage),
            "work_date": target_date,
            "remark": (body.remark or "").strip(),
        }
        if body.worker_type == "production":
            shift = (body.shift or "").strip()
            prod = (body.production_product or "").strip()
            if not shift:
                raise HTTPException(status_code=422, detail="请选择班次")
            if not prod:
                raise HTTPException(status_code=422, detail="请选择生产产品")
            payload["shift"] = shift
            payload["machine_model"] = (body.machine_model or "").strip()
            payload["production_product"] = prod
        else:
            lu = (body.load_unload or "").strip()
            prod = (body.loading_product or "").strip()
            if lu not in {"装货", "卸货"}:
                raise HTTPException(status_code=422, detail="装卸类型必须为装货或卸货")
            if not prod:
                raise HTTPException(status_code=422, detail="请选择产品名")
            payload["load_unload"] = lu
            payload["loading_product"] = prod

        token = await require_upstream_token()
        if bid in in_flight_batches:
            raise HTTPException(status_code=409, detail="该条记录正在处理中，请勿重复点击")
        in_flight_batches.add(bid)
        try:
            res = await upstream.edit_record(token, bid, payload)
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        finally:
            in_flight_batches.discard(bid)

        logger.info("Edited upstream record batch_id=%s", bid)
        return {"ok": True, "batch_id": bid, "result": res}

    @app.delete("/api/local/records/{batch_id}")
    async def delete_record(
        batch_id: str,
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        bid = (batch_id or "").strip()
        if not bid:
            raise HTTPException(status_code=422, detail="缺少记录批次号")

        token = await require_upstream_token()
        if bid in in_flight_batches:
            raise HTTPException(status_code=409, detail="该条记录正在处理中，请勿重复点击")
        in_flight_batches.add(bid)
        try:
            res = await upstream.delete_record(token, bid)
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        finally:
            in_flight_batches.discard(bid)

        logger.info("Deleted upstream record batch_id=%s", bid)
        return {"ok": True, "batch_id": bid, "result": res}

    @app.post("/api/local/entry/preview")
    async def preview_web_entry(
        body: EntryPreviewReq,
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        await require_upstream_token()
        sess = await auth_store.public_state()
        res = validate_web_entry_batch(body.model_dump(), sess)
        if not res["valid"]:
            raise HTTPException(
                status_code=422,
                detail={"message": res["errors"][0], "errors": res["errors"]},
            )
        return res

    @app.get("/api/local/excel/template")
    async def download_excel_template(
        _sid: str = Depends(require_pin),
    ) -> Response:
        await require_upstream_token()
        sess = await auth_store.public_state()
        content = generate_template_bytes(sess)
        today = _today_str()
        ascii_name = f"wage_template_{today}.xlsx"
        utf8_name = quote(f"计件批量录入模板_{today}.xlsx")
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'
                ),
                "Cache-Control": "no-cache",
            },
        )

    @app.post("/api/local/excel/parse")
    async def parse_excel_upload(
        file: UploadFile = File(...),
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        await require_upstream_token()
        filename = (file.filename or "").strip()
        if not filename.lower().endswith(".xlsx"):
            raise HTTPException(status_code=422, detail="仅支持上传 .xlsx 格式的 Excel 文件")
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=422, detail="上传文件为空")
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=422, detail="Excel 文件不能超过 5 MB")

        sess = await auth_store.public_state()
        try:
            return parse_and_validate_excel(raw, sess)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/local/dedup/check")
    async def check_dedup(
        body: DedupCheckReq,
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        token = await require_upstream_token()
        if not body.items:
            raise HTTPException(status_code=422, detail="待查重清单不能为空")
        try:
            return await run_dedup_check(
                upstream, token, [it.model_dump() for it in body.items]
            )
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/local/submit")
    async def submit_job(
        body: SubmitJobReq,
        _sid: str = Depends(require_pin),
    ) -> dict[str, Any]:
        token = await require_upstream_token()
        try:
            return await submitter.submit_new_job(
                token,
                source=body.source,
                items_input=[it.model_dump() for it in body.items],
            )
        except SubmissionBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.get("/api/local/jobs")
    async def list_jobs(_sid: str = Depends(require_pin)) -> dict[str, Any]:
        return {"jobs": receipts_store.list_jobs()}

    @app.get("/api/local/jobs/{job_id}")
    async def get_job(
        job_id: str, _sid: str = Depends(require_pin)
    ) -> dict[str, Any]:
        job = receipts_store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务回执不存在")
        return job

    @app.post("/api/local/jobs/{job_id}/check-resume")
    async def check_resume(
        job_id: str, _sid: str = Depends(require_pin)
    ) -> dict[str, Any]:
        token = await require_upstream_token()
        try:
            return await submitter.check_job_for_resume(token, job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="任务回执不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/local/jobs/{job_id}/resume")
    async def resume_job(
        job_id: str, body: ResumeJobReq, _sid: str = Depends(require_pin)
    ) -> dict[str, Any]:
        token = await require_upstream_token()
        try:
            return await submitter.resume_job(token, job_id, body.item_ids)
        except SubmissionBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="任务回执不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except UpstreamAuthError as exc:
            if exc.status_code == 401:
                await auth_store.clear()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except UpstreamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.exception_handler(Exception)
    async def fallback_exc(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "本地服务内部异常"})

    return app
