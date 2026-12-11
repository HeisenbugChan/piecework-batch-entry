"""In-memory-only PIN session store and shared upstream login state."""

from __future__ import annotations

import asyncio
import hmac
import secrets
import time
from datetime import datetime
from typing import Any


def mask_phone(phone: str | None) -> str:
    """Mask middle digits of a phone number for safe display."""
    s = str(phone or "").strip()
    if len(s) >= 7:
        return f"{s[:3]}****{s[-4:]}"
    if len(s) >= 3:
        return f"{s[0]}***{s[-1]}"
    return "***" if s else ""


class PinSessionStore:
    """In-memory LAN access PIN verifier and HttpOnly session cookie registry."""

    COOKIE_NAME = "helper_pin_session"
    MAX_FAILURES = 5
    COOLDOWN_SECONDS = 10.0

    def __init__(self, expected_pin: str) -> None:
        self._expected_pin = expected_pin
        self._sessions: set[str] = set()
        self._failures: dict[str, tuple[int, float]] = {}

    def verify_pin(self, pin: str, client_ip: str = "unknown") -> tuple[bool, str]:
        now = time.monotonic()
        fail_count, locked_until = self._failures.get(client_ip, (0, 0.0))
        if locked_until > now:
            wait_sec = int(locked_until - now) + 1
            return False, f"口令错误次数过多，请 {wait_sec} 秒后再试"

        candidate = (pin or "").strip()
        if hmac.compare_digest(candidate, self._expected_pin):
            self._failures.pop(client_ip, None)
            return True, ""

        fail_count += 1
        if fail_count >= self.MAX_FAILURES:
            self._failures[client_ip] = (0, now + self.COOLDOWN_SECONDS)
            return False, f"口令错误次数过多，请 {int(self.COOLDOWN_SECONDS)} 秒后再试"
        self._failures[client_ip] = (fail_count, 0.0)
        return False, f"访问口令错误（还可尝试 {self.MAX_FAILURES - fail_count} 次）"

    def create_session(self) -> str:
        sid = secrets.token_urlsafe(32)
        self._sessions.add(sid)
        return sid

    def is_valid(self, sid: str | None) -> bool:
        return bool(sid and sid in self._sessions)

    def revoke(self, sid: str | None) -> None:
        if sid:
            self._sessions.discard(sid)


class UpstreamAuthStore:
    """In-memory-only shared upstream session across PC and iPhone clients."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._token: str | None = None
        self._user: dict[str, Any] | None = None
        self._options_form: dict[str, Any] | None = None
        self._logged_in_at: str | None = None
        self._options_updated_at: str | None = None

    @property
    def lock(self) -> asyncio.Lock:
        return self._lock

    async def set_session(
        self, token: str, user: dict[str, Any], options_form: dict[str, Any]
    ) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        async with self._lock:
            self._token = token
            self._user = dict(user)
            self._options_form = dict(options_form)
            self._logged_in_at = now
            self._options_updated_at = now

    async def update_options(
        self, options_form: dict[str, Any], user: dict[str, Any] | None = None
    ) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        async with self._lock:
            if user is not None:
                self._user = dict(user)
            self._options_form = dict(options_form)
            self._options_updated_at = now

    async def get_token(self) -> str | None:
        async with self._lock:
            return self._token

    async def clear(self) -> None:
        async with self._lock:
            self._token = None
            self._user = None
            self._options_form = None
            self._logged_in_at = None
            self._options_updated_at = None

    async def public_state(self) -> dict[str, Any]:
        """Return safe session metadata for frontend (strictly NEVER includes token)."""
        async with self._lock:
            if not self._token or not self._user or not self._options_form:
                return {
                    "logged_in": False,
                    "user": None,
                    "role_label": "",
                    "allow_types": [],
                    "options": {},
                    "products": {"production": [], "loading": []},
                    "logged_in_at": None,
                    "options_updated_at": None,
                }

            safe_user = {
                "id": self._user.get("id"),
                "phone": mask_phone(self._user.get("phone")),
                "factory": self._user.get("factory"),
                "role": self._user.get("role"),
                "status": self._user.get("status"),
            }
            return {
                "logged_in": True,
                "user": safe_user,
                "role_label": self._options_form.get("role_label", ""),
                "allow_types": list(self._options_form.get("allow_types", [])),
                "options": self._options_form.get("options", {}),
                "products": self._options_form.get(
                    "products", {"production": [], "loading": []}
                ),
                "logged_in_at": self._logged_in_at,
                "options_updated_at": self._options_updated_at,
            }
