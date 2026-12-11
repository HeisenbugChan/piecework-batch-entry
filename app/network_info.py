"""LAN IPv4 detection, .local mDNS URL, and inline SVG QR code generation."""

from __future__ import annotations

import io
import ipaddress
import socket
from typing import Any

import segno

_VIRTUAL_PREFIXES = ("127.", "198.18.", "198.19.", "169.254.")


def _is_usable_lan_ip(ip_str: str) -> bool:
    if not ip_str or any(ip_str.startswith(p) for p in _VIRTUAL_PREFIXES):
        return False
    try:
        ip_obj = ipaddress.IPv4Address(ip_str)
    except ipaddress.AddressValueError:
        return False
    if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast:
        return False
    # Skip Tailscale CGNAT range 100.64.0.0/10
    if ip_obj in ipaddress.IPv4Network("100.64.0.0/10"):
        return False
    return ip_obj.is_private


def detect_lan_ip() -> str:
    """Detect the primary physical LAN IPv4 address without sending network traffic."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("223.5.5.5", 80))
            ip_str = s.getsockname()[0]
            if _is_usable_lan_ip(ip_str):
                return ip_str
    except OSError:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            candidate = info[4][0]
            if _is_usable_lan_ip(candidate):
                return candidate
    except OSError:
        pass

    return "127.0.0.1"


def make_qr_svg(url: str) -> str:
    """Generate a crisp inline SVG QR code for the given URL."""
    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", xmldecl=False, scale=4, border=2, dark="#111827")
    return buf.getvalue().decode("utf-8")


def get_network_info(port: int, upstream_base_url: str) -> dict[str, Any]:
    """Build LAN URL, .local mDNS URL, and inline SVG QR code payload."""
    lan_ip = detect_lan_ip()
    hostname = socket.gethostname().strip() or "localhost"
    if hostname.endswith(".local"):
        mdns_host = hostname
    else:
        mdns_host = f"{hostname}.local"

    lan_url = f"http://{lan_ip}:{port}"
    mdns_url = f"http://{mdns_host}:{port}"
    local_url = f"http://127.0.0.1:{port}"
    qr_svg = make_qr_svg(lan_url)

    return {
        "lan_ip": lan_ip,
        "hostname": hostname,
        "show_mdns": hostname.lower() != "localhost",
        "port": port,
        "lan_url": lan_url,
        "mdns_url": mdns_url,
        "local_url": local_url,
        "qr_svg": qr_svg,
        "upstream_base_url": upstream_base_url,
    }
