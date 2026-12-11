"""Proxy-free HTTP client for authorized upstream endpoints (Phase 2 read-only + auth)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlparse

import httpx


class UpstreamError(Exception):
    """Base error raised when upstream communication fails."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class UpstreamAuthError(UpstreamError):
    """Raised when upstream rejects authentication (401/403)."""

    def __init__(self, message: str = "登录已过期，请重新登录", status_code: int = 401) -> None:
        super().__init__(message, status_code=status_code)


class UpstreamTimeoutError(UpstreamError):
    """Raised on network timeout/drop where upstream write state is unknown."""

    def __init__(self, message: str = "连接原工资系统超时或中断，状态待核实", status_code: int = 504) -> None:
        super().__init__(message, status_code=status_code)


class UpstreamClient:
    """Async HTTP client strictly bypassing environment/system proxies (trust_env=False)."""

    def __init__(
        self,
        base_url: str = "https://wage-api.example.com",
        direct_ip: str = "",
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.direct_ip = direct_ip.strip()
        self.timeout = timeout

        parsed = urlparse(self.base_url)
        self._target_host = parsed.netloc
        if self.direct_ip:
            port_part = f":{parsed.port}" if parsed.port else ""
            client_base = f"{parsed.scheme}://{self.direct_ip}{port_part}"
        else:
            client_base = self.base_url

        self._client = httpx.AsyncClient(
            base_url=client_base,
            timeout=self.timeout,
            trust_env=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self, token: str | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.direct_ip and self._target_host:
            headers["Host"] = self._target_host
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        try:
            resp = await self._client.request(
                method,
                path,
                headers=self._headers(token=token),
                json=json_body,
                params=params,
            )
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError("连接原工资系统超时，状态未知待核实", status_code=504) from exc
        except httpx.RequestError as exc:
            raise UpstreamTimeoutError("网络中断或连接断开，状态未知待核实", status_code=502) from exc

        data: Any = None
        try:
            data = resp.json()
        except ValueError:
            data = None

        if resp.status_code == 401:
            detail = (data or {}).get("detail") if isinstance(data, dict) else None
            raise UpstreamAuthError(detail or "登录失效或账号密码错误", status_code=401)
        if resp.status_code == 403:
            detail = (data or {}).get("detail") if isinstance(data, dict) else None
            raise UpstreamAuthError(detail or "当前账号无权限访问该功能", status_code=403)
        if resp.status_code >= 400:
            detail = (data or {}).get("detail") if isinstance(data, dict) else None
            raise UpstreamError(
                str(detail or f"原系统返回异常状态（HTTP {resp.status_code}）"),
                status_code=resp.status_code,
            )
        return data

    async def login(self, phone: str, password: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/auth/login",
            json_body={"phone": phone, "password": password},
        )

    async def logout(self, token: str) -> None:
        try:
            await self._request("POST", "/api/auth/logout", token=token)
        except UpstreamError:
            # Local memory cleanup must still succeed even if upstream token already expired.
            pass

    async def me(self, token: str) -> dict[str, Any]:
        return await self._request("GET", "/api/auth/me", token=token)

    async def get_options_form(self, token: str) -> dict[str, Any]:
        return await self._request("GET", "/api/options/form", token=token)

    async def get_records_mine(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> list[dict[str, Any]]:
        if not work_date:
            raise ValueError("work_date 不能为空（必须显式指定日期以规避原站截断缺陷）")
        params: dict[str, str] = {"work_date": work_date}
        if shift:
            params["shift"] = shift
        if product:
            params["product"] = product
        data = await self._request("GET", "/api/records/mine", token=token, params=params)
        return list(data) if isinstance(data, list) else []

    async def get_records_mine_summary(
        self, token: str, work_date: str, shift: str = "", product: str = ""
    ) -> dict[str, Any]:
        if not work_date:
            raise ValueError("work_date 不能为空（必须显式指定日期以规避原站截断缺陷）")
        params: dict[str, str] = {"work_date": work_date}
        if shift:
            params["shift"] = shift
        if product:
            params["product"] = product
        data = await self._request(
            "GET", "/api/records/mine/summary", token=token, params=params
        )
        return dict(data) if isinstance(data, dict) else {"total_tonnage": 0, "total_wage": 0, "products": []}

    async def create_record(self, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = await self._request("POST", "/api/records", token=token, json_body=payload)
        return dict(data) if isinstance(data, dict) else {}

    async def edit_record(
        self, token: str, batch_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        clean_id = (batch_id or "").strip()
        if not clean_id:
            raise ValueError("batch_id 不能为空")
        data = await self._request(
            "POST",
            f"/api/records/{quote(clean_id, safe='')}/edit",
            token=token,
            json_body=payload,
        )
        return dict(data) if isinstance(data, dict) else {"ok": True}

    async def delete_record(self, token: str, batch_id: str) -> dict[str, Any]:
        clean_id = (batch_id or "").strip()
        if not clean_id:
            raise ValueError("batch_id 不能为空")
        data = await self._request(
            "DELETE",
            f"/api/records/{quote(clean_id, safe='')}",
            token=token,
        )
        return dict(data) if isinstance(data, dict) else {"ok": True}
