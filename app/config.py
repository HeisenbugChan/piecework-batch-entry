"""Application configuration, frozen-safe path resolution, and redacted logging."""

from __future__ import annotations

import logging
import os
import re
import secrets
import sys
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_ID = "piecework-batch-entry"


def resolve_roots() -> tuple[Path, Path]:
    """Return (data_root, bundle_root) safely for source and PyInstaller frozen builds."""
    if getattr(sys, "frozen", False):
        data_root = Path(sys.executable).resolve().parent
        bundle_root = Path(getattr(sys, "_MEIPASS", data_root))
        return data_root, bundle_root
    project_root = Path(__file__).resolve().parent.parent
    return project_root, project_root


def generate_pin() -> str:
    """Generate a random 6-digit numeric access PIN."""
    return f"{secrets.randbelow(1_000_000):06d}"


def generate_launch_token() -> str:
    """Generate a per-process random token for zero-PIN local browser launch."""
    return secrets.token_urlsafe(24)


@dataclass
class Settings:
    """Runtime settings for the local wage helper server."""

    host: str = "0.0.0.0"
    port: int = 8765
    upstream_base_url: str = "https://wage-api.example.com"
    direct_ip: str = ""
    demo_mode: bool = False
    access_pin: str = field(default_factory=generate_pin)
    local_launch_token: str = field(default_factory=generate_launch_token)
    data_dir: Path | None = None
    logs_dir: Path | None = None
    static_dir: Path | None = None

    def __post_init__(self) -> None:
        data_root, bundle_root = resolve_roots()
        if self.data_dir is None:
            self.data_dir = data_root / "data"
        if self.logs_dir is None:
            self.logs_dir = data_root / "logs"
        if self.static_dir is None:
            self.static_dir = bundle_root / "app" / "static"
        self.upstream_base_url = self.upstream_base_url.rstrip("/")

    @classmethod
    def from_env(
        cls,
        *,
        host: str | None = None,
        port: int | None = None,
        upstream_url: str | None = None,
        pin: str | None = None,
        demo: bool | None = None,
    ) -> "Settings":
        """Build Settings from CLI overrides falling back to environment variables."""
        env_host = os.environ.get("HELPER_HOST", "0.0.0.0")
        env_port = int(os.environ.get("HELPER_PORT", "8765"))
        env_upstream = os.environ.get(
            "HELPER_UPSTREAM_URL", "https://wage-api.example.com"
        )
        env_direct_ip = os.environ.get("HELPER_DIRECT_IP", "").strip()
        env_pin = os.environ.get("HELPER_PIN", "").strip()
        env_demo = os.environ.get("HELPER_DEMO", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        chosen_pin = (pin if pin is not None else env_pin).strip() or generate_pin()
        chosen_demo = demo if demo is not None else env_demo
        return cls(
            host=host or env_host,
            port=port if port is not None else env_port,
            upstream_base_url=upstream_url or env_upstream,
            direct_ip=env_direct_ip,
            demo_mode=chosen_demo,
            access_pin=chosen_pin,
        )


class RedactingFilter(logging.Filter):
    """Mask Bearer tokens, passwords, and active PIN before writing logs."""

    _BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
    _AUTH_HDR_RE = re.compile(
        r"(['\"]?authorization['\"]?\s*[:=]\s*['\"]?)([^'\",\s}]+)", re.IGNORECASE
    )
    _SECRET_KV_RE = re.compile(
        r"(['\"]?(?:password|token|pin|access_pin)['\"]?\s*[:=]\s*['\"]?)([^'\",\s}]+)",
        re.IGNORECASE,
    )

    def __init__(self, active_pin: str = "") -> None:
        super().__init__()
        self.active_pin = active_pin

    def _scrub(self, text: str) -> str:
        text = self._BEARER_RE.sub(r"\1<REDACTED>", text)
        text = self._AUTH_HDR_RE.sub(r"\1<REDACTED>", text)
        text = self._SECRET_KV_RE.sub(r"\1<REDACTED>", text)
        if self.active_pin:
            text = text.replace(self.active_pin, "<REDACTED_PIN>")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        scrubbed = self._scrub(msg)
        if scrubbed != msg:
            record.msg = scrubbed
            record.args = ()
        return True


def setup_logging(logs_dir: Path, active_pin: str = "") -> logging.Logger:
    """Configure UTF-8 rotating file logger with secret redaction."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("wage_helper")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False

    log_file = logs_dir / "app.log"
    handler = RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)
    handler.addFilter(RedactingFilter(active_pin=active_pin))
    logger.addHandler(handler)
    return logger
