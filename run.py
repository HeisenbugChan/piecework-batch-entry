"""Desktop launcher for the Piecework Batch Entry Helper."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

os.environ.setdefault("OTEL_SDK_DISABLED", "true")

import httpx
import uvicorn

from app.config import APP_ID, Settings, resolve_roots
from app.main import create_app
from app.network_info import get_network_info


def _setup_headless_streams(base_dir: Path | None = None) -> bool:
    """Redirect None stdout/stderr in PyInstaller --noconsole mode to state/app.log.

    Returns True when running without an attached console.
    """
    headless = (sys.stdout is None) or (sys.stderr is None)
    if not headless:
        return False

    log_dir = (base_dir or resolve_roots()[0]) / "state"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "app.log"
    if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
        old_path = log_dir / "app.log.old"
        try:
            if old_path.exists():
                old_path.unlink()
            log_path.replace(old_path)
        except OSError:
            pass

    log_stream = log_path.open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_stream
    if sys.stderr is None:
        sys.stderr = log_stream
    return True


def _probe_host(bind_host: str) -> str:
    """Translate wildcard bind addresses to a connectable loopback IP."""
    clean = (bind_host or "").strip()
    return "127.0.0.1" if clean in ("", "0.0.0.0", "::") else clean


def _is_port_available(host: str, port: int) -> bool:
    """Return True if TCP host:port can be bound cleanly."""
    probe = _probe_host(host)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        if sock.connect_ex((probe, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def _is_same_app_running(host: str, port: int) -> bool:
    """Check if the process already listening on host:port is piecework-batch-entry."""
    probe = _probe_host(host)
    try:
        with httpx.Client(trust_env=False, timeout=1.5) as client:
            resp = client.get(f"http://{probe}:{port}/api/health")
            if resp.status_code == 200:
                return resp.json().get("app_id") == APP_ID
    except Exception:
        pass
    return False


def resolve_listen_port(
    host: str, preferred_port: int, max_scan: int = 20
) -> tuple[int, bool]:
    """Check preferred_port; return (port, already_running_same_app)."""
    if _is_port_available(host, preferred_port):
        return preferred_port, False
    if _is_same_app_running(host, preferred_port):
        return preferred_port, True
    for candidate in range(preferred_port + 1, preferred_port + max_scan + 1):
        if _is_port_available(host, candidate):
            return candidate, False
        if _is_same_app_running(host, candidate):
            return candidate, True
    raise RuntimeError(
        f"端口 {preferred_port}~{preferred_port + max_scan} 均被占用，无法启动服务"
    )


def _can_open_browser() -> bool:
    """Return True only when a desktop browser launcher is actually available."""
    if sys.platform == "win32":
        return True
    if "microsoft" in platform.release().lower():
        return False
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    return bool(shutil.which("xdg-open"))


def _open_browser_later(url: str) -> None:
    if not _can_open_browser():
        return

    def _worker() -> None:
        time.sleep(1.0)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def main() -> None:
    headless = _setup_headless_streams()

    parser = argparse.ArgumentParser(description="工人计件工资批量录入助手")
    parser.add_argument("--host", default=None, help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认 8765）")
    parser.add_argument("--pin", default=None, help="本地访问口令（留空则自动生成 6 位 PIN）")
    parser.add_argument(
        "--upstream-url",
        default=None,
        help="原系统地址（默认 https://wage-api.example.com）",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="启用离线演示模式（内置模拟数据，无需外网和真实账号）",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="启动时不自动打开本机浏览器"
    )
    args = parser.parse_args()

    cfg = Settings.from_env(
        host=args.host,
        port=args.port,
        upstream_url=args.upstream_url,
        pin=args.pin,
        demo=True if args.demo else None,
    )
    listen_port, already_running = resolve_listen_port(cfg.host, cfg.port)
    local_url = f"http://{_probe_host(cfg.host)}:{listen_port}"

    if already_running:
        print(
            f"检测到计件批量录入助手已在运行中 ({local_url})，已直接打开页面...",
            flush=True,
        )
        if not args.no_browser and _can_open_browser():
            webbrowser.open(local_url)
        return

    if listen_port != cfg.port:
        print(
            f"[提示] 默认端口 {cfg.port} 已被其他程序占用，已自动切换至空闲端口 {listen_port} ({local_url})",
            flush=True,
        )
        cfg.port = listen_port

    net = get_network_info(cfg.port, cfg.upstream_base_url)

    print("=" * 60)
    print("  计件工资批量录入助手（本地工作台）")
    print("=" * 60)
    print(f"  本机访问地址 : {net['local_url']}")
    print(f"  手机局域网   : {net['lan_url']}")
    if net.get("show_mdns"):
        print(f"  mDNS 主机名  : {net['mdns_url']}")
    if headless:
        print("  本地访问口令 : <已隐藏，请在网页「手机扫码」中查看>")
    else:
        print(f"  本地访问口令 : {cfg.access_pin}   (仅本次启动有效，不会写入日志)")
    if cfg.demo_mode:
        print("  运行模式     : [DEMO 离线演示模式] 任意手机号/密码均可登录（推荐 13800138000 / demo123）")
    else:
        print(f"  上游目标站点 : {cfg.upstream_base_url}")
    print("-" * 60)
    print("  提示：Windows 首次启动若弹出防火墙提示，请勾选「专用网络」允许。")
    print("        请通过网页右上角「退出助手」按钮安全关闭后台服务。")
    print("=" * 60)
    print(f"[startup] 计件批量录入助手启动监听 {net['local_url']} (headless={headless})", flush=True)

    if not args.no_browser:
        _open_browser_later(f"{net['local_url']}/?local_token={cfg.local_launch_token}")

    app = create_app(cfg)
    run_kwargs: dict[str, Any] = {
        "host": cfg.host,
        "port": cfg.port,
        "log_level": "warning",
        "access_log": False,
    }
    if headless:
        run_kwargs["log_config"] = None
    uvicorn.run(app, **run_kwargs)


if __name__ == "__main__":
    main()
