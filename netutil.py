# -*- coding: utf-8 -*-
"""Unified LAN IP / physical adapter / gateway detection (filtering out VPN/TUN/virtual NICs)."""

from __future__ import annotations

import ipaddress
import json
import socket
import subprocess
import threading
import time

_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")      # Tailscale / carrier-grade NAT
_BENCHMARK_NET = ipaddress.IPv4Network("198.18.0.0/15")  # FlClash / Clash / Mihomo fake-IP TUN

_VIRTUAL_KEYWORDS = (
    "wsl",
    "hyper-v",
    "vethernet",
    "tailscale",
    "clash",
    "mihomo",
    "meta tunnel",
    "wireguard",
    "tap-",
    "wintun",
    "zerotier",
    "vmware",
    "virtualbox",
    "bluetooth",
    "oray",
    "sunlogin",
    "loopback",
    "tunnel",
)

_CACHE_TTL = 30.0
_cache_time = 0.0
_cache_info: dict[str, str] | None = None
_cache_lock = threading.Lock()

_PS_QUERY = r"""
$ErrorActionPreference = 'SilentlyContinue'
$phys = @{}
Get-NetAdapter -Physical | ForEach-Object { $phys[$_.Name] = $true }
$ips = @{}
Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object {
    if (-not $ips.ContainsKey($_.InterfaceAlias) -or $_.PrefixOrigin -ne 'WellKnown') {
        $ips[$_.InterfaceAlias] = $_.IPAddress
    }
}
$routes = @{}
Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | ForEach-Object {
    if (-not $routes.ContainsKey($_.InterfaceAlias)) {
        $routes[$_.InterfaceAlias] = @{
            Gateway = $_.NextHop
            Metric = [int]($_.RouteMetric + $_.InterfaceMetric)
        }
    }
}
$rows = @(Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } | ForEach-Object {
    $n = $_.Name
    $rt = $routes[$n]
    [PSCustomObject]@{
        Name = $n
        InterfaceDescription = $_.InterfaceDescription
        Physical = [bool]$phys.ContainsKey($n)
        IPv4 = [string]$ips[$n]
        Gateway = if ($rt) { [string]$rt.Gateway } else { '' }
        Metric = if ($rt) { [int]$rt.Metric } else { 999999 }
    }
})
$rows | ConvertTo-Json -Compress
"""


def clear_cache() -> None:
    """Clear the cached LAN info."""
    global _cache_time, _cache_info
    with _cache_lock:
        _cache_time = 0.0
        _cache_info = None


def is_lan_ipv4(ip: str) -> bool:
    """Return True if ip is a genuine RFC1918 LAN IPv4 address (not VPN/TUN/link-local)."""
    if not ip or not isinstance(ip, str):
        return False
    try:
        addr = ipaddress.IPv4Address(ip.strip())
    except ValueError:
        return False
    if (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr in _CGNAT_NET
        or addr in _BENCHMARK_NET
    ):
        return False
    return addr.is_private


def _is_virtual_adapter(name: str, desc: str = "") -> bool:
    """Return True if adapter name or description matches known virtual/VPN interfaces."""
    combined = f"{name or ''} {desc or ''}".lower()
    return any(kw in combined for kw in _VIRTUAL_KEYWORDS)


def _pick_best_adapter(rows: list[dict]) -> dict[str, str]:
    """Select the highest-priority physical LAN adapter from adapter rows."""
    candidates: list[tuple[tuple, dict[str, str]]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        desc = str(row.get("InterfaceDescription") or "").strip()
        ip = str(row.get("IPv4") or "").strip()
        gw = str(row.get("Gateway") or "").strip()
        physical = bool(row.get("Physical"))
        try:
            metric = int(row.get("Metric") if row.get("Metric") is not None else 999999)
        except (TypeError, ValueError):
            metric = 999999

        if not is_lan_ipv4(ip) or _is_virtual_adapter(name, desc):
            continue

        rank = (
            not physical,
            not bool(gw),
            metric,
            0 if ip.startswith("192.168.") else 1,
        )
        candidates.append((rank, {"adapter": name, "ip": ip, "gateway": gw}))

    if not candidates:
        return {"adapter": "", "ip": "", "gateway": ""}
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _query_ps_adapters() -> list[dict]:
    """Query active Windows adapters via PowerShell as JSON rows."""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _PS_QUERY],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = (res.stdout or "").strip()
        if res.returncode != 0 or not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list):
            return [r for r in parsed if isinstance(r, dict)]
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return []


def _fallback_lan_ip() -> str:
    """Fallback IPv4 lookup using hostname resolution and UDP probe, filtered by is_lan_ipv4."""
    lan_ips: list[str] = []
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = item[4][0]
            if is_lan_ipv4(ip) and ip not in lan_ips:
                lan_ips.append(ip)
    except OSError:
        pass
    if lan_ips:
        lan_ips.sort(key=lambda addr: (0 if addr.startswith("192.168.") else 1, addr))
        return lan_ips[0]

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("223.5.5.5", 80))
            ip = s.getsockname()[0]
            if is_lan_ipv4(ip):
                return ip
        finally:
            s.close()
    except OSError:
        pass
    return ""


def get_primary_lan_info(refresh: bool = False) -> dict[str, str]:
    """Return {"adapter", "ip", "gateway"} for the primary LAN interface (cached 30s)."""
    global _cache_time, _cache_info
    now = time.monotonic()
    with _cache_lock:
        if (
            not refresh
            and _cache_info is not None
            and _cache_time > 0.0
            and (now - _cache_time) < _CACHE_TTL
        ):
            return dict(_cache_info)

    info = _pick_best_adapter(_query_ps_adapters())
    if not info["ip"]:
        info["ip"] = _fallback_lan_ip()

    with _cache_lock:
        _cache_info = dict(info)
        _cache_time = time.monotonic()
    return dict(info)


def cached_local_ip() -> str:
    """Non-blocking LAN IPv4 lookup for GUI/main-thread callers (never spawns PowerShell)."""
    global _cache_info
    with _cache_lock:
        if _cache_info is not None and _cache_info.get("ip"):
            return str(_cache_info["ip"])

    ip = _fallback_lan_ip()
    with _cache_lock:
        if _cache_info is not None and _cache_info.get("ip"):
            return str(_cache_info["ip"])
        if ip and _cache_info is None:
            # Keep _cache_time = 0.0 so background local_ip() still upgrades adapter/gateway info.
            _cache_info = {"adapter": "", "ip": ip, "gateway": ""}
    return ip


def local_ip(refresh: bool = False) -> str:
    """Return the primary LAN IPv4 address (never VPN/TUN fake-IP)."""
    return get_primary_lan_info(refresh=refresh)["ip"]


def primary_adapter(refresh: bool = False) -> str:
    """Return the primary LAN adapter name."""
    return get_primary_lan_info(refresh=refresh)["adapter"]


def default_gateway(refresh: bool = False) -> str:
    """Return the default gateway IPv4 for the primary LAN adapter."""
    return get_primary_lan_info(refresh=refresh)["gateway"]
