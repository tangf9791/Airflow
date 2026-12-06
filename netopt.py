# -*- coding: utf-8 -*-
"""网络侧：Windows 网络栈调优 + 到客户端（Mac/iPad）的链路质量测量。"""

from __future__ import annotations

import ctypes
import re
import subprocess
import tempfile
from pathlib import Path

_TUNING_PS = r"""
$ErrorActionPreference = "SilentlyContinue"
reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile" /v NetworkThrottlingIndex /t REG_DWORD /d 4294967295 /f | Out-Null
reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile" /v SystemResponsiveness /t REG_DWORD /d 10 /f | Out-Null
$log = @()
Get-NetAdapter | Where-Object { $_.Status -eq "Up" } | ForEach-Object {
    $name = $_.Name
    Get-NetAdapterAdvancedProperty -Name $name -ErrorAction SilentlyContinue |
        Where-Object { $_.DisplayName -match "Energy|Green|Power Saving|Idle Power|Ultra Low" } |
        ForEach-Object {
            $dn = $_.DisplayName
            Set-NetAdapterAdvancedProperty -Name $name -DisplayName $dn -DisplayValue "Disabled" -ErrorAction SilentlyContinue
            $log += ($name + " / " + $dn + " -> Disabled")
        }
}
$log | Out-File -FilePath "$env:TEMP\airflow_netopt_result.txt" -Encoding utf8
Write-Output "airflow-netopt-done"
"""


def _run(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)


def ping_quality(ip: str, count: int = 15) -> dict:
    """ping 客户端，返回 min/avg/max 延迟与丢包率（毫秒）。"""
    if not ip:
        return {"ok": False, "error": "还没有记录到 Mac 的地址（先让 Mac 连接一次）"}
    flag = "-6" if ":" in ip else "-4"
    code, out = _run(["ping", flag, "-n", str(count), "-w", "1000", ip],
                     timeout=count * 2 + 15)
    times = [float(x) for x in re.findall(r"(?:时间|time)[=<]\s*([\d.]+)\s*ms", out, re.I)]
    if not times:
        return {"ok": False, "error": f"ping 不通 {ip}\n{out[-200:]}".strip()}
    lost = max(0, count - len(times))
    return {
        "ok": True,
        "ip": ip,
        "min": min(times),
        "avg": sum(times) / len(times),
        "max": max(times),
        "sent": count,
        "lost": lost,
        "loss": lost / count * 100,
    }


def _log(msg: str) -> None:
    try:
        from datetime import datetime
        import tempfile
        p = Path(tempfile.gettempdir()) / "Airflow.log"
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] net: {msg}\n")
    except OSError:
        pass


def default_gateway() -> str:
    code, out = _run(["powershell", "-NoProfile", "-Command",
                      "(Get-NetRoute -DestinationPrefix 0.0.0.0/0 | "
                      "Sort-Object RouteMetric | Select-Object -First 1).NextHop"], timeout=25)
    for line in reversed(out.strip().splitlines()):
        line = line.strip()
        if line and line[0].isdigit():
            return line
    return ""


def arp_v4_for_mac(mac: str) -> str:
    """从 ARP 表按 MAC 找 IPv4；只接受与 PC 同网段（同 /24）的地址，避免误匹配。"""
    if not mac:
        return ""
    norm = mac.replace("-", ":").upper()
    prefix = local_ip().rsplit(".", 1)[0] + "." if local_ip().count(".") == 3 else ""
    code, out = _run(["arp", "-a"], timeout=20)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            ip, hw = parts[0], parts[1].replace("-", ":").upper()
            if hw == norm and prefix and ip.startswith(prefix):
                return ip
    return ""


def local_ip() -> str:
    """PC 的局域网 IPv4。"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("223.5.5.5", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return ""


def _is_streaming() -> bool:
    code, out = _run(["tasklist", "/FI", "IMAGENAME eq uxplay.exe"])
    return "uxplay.exe" in out.lower()


def diagnose_link(mac_ip: str, mac: str = "", count: int = 15) -> dict:
    """同时测到路由器（有线基线）与到 Mac（Wi-Fi 段），定位卡顿来源。"""
    gw = default_gateway()
    alt = arp_v4_for_mac(mac) if (":" in mac_ip and mac) else ""
    res = {"gateway_ip": gw,
           "mac_ip": mac_ip,
           "alt": ping_quality(alt, count) if alt else None,
           "streaming": _is_streaming(),
           "gateway": ping_quality(gw, count) if gw else None,
           "mac": ping_quality(mac_ip, count)}
    g = res["gateway"]
    m = res["mac"]
    _log(f"target={mac_ip} family={'v6' if ':' in mac_ip else 'v4'} gateway={gw} "
         + (f"gw_avg={g['avg']:.1f}ms loss={g['loss']:.0f}% " if g and g.get("ok") else "gw=NA ")
         + (f"mac_avg={m['avg']:.1f}ms jitter={m['max'] - m['min']:.1f}ms loss={m['loss']:.0f}%"
            if m.get("ok") else f"mac=NA {m.get('error', '')}"))
    return res


def _brief(q: dict) -> str:
    if not q or not q.get("ok"):
        return "无法测量（" + str((q or {}).get("error", "未知")) + "）"
    jitter = q["max"] - q["min"]
    if q["avg"] < 5 and q["loss"] == 0 and jitter < 10:
        verdict = "很好"
    elif q["avg"] < 20 and q["loss"] < 5:
        verdict = "一般"
    else:
        verdict = "较差"
    return (f"{q['avg']:.1f} ms（最小 {q['min']:.1f} / 最大 {q['max']:.1f}，"
            f"抖动 {jitter:.1f} ms，丢包 {q['loss']:.0f}%）→ {verdict}")


def format_link(d: dict) -> str:
    lines = []
    if d.get("gateway"):
        lines.append(f"到路由器（有线）：{_brief(d['gateway'])}")
    else:
        lines.append("到路由器：未能识别网关")
    lines.append(f"到 Mac（{d.get('mac_ip') or '?'}）：{_brief(d['mac'])}")
    if d.get("alt"):
        lines.append(f"到 Mac（IPv4 对照）：{_brief(d['alt'])}")
    if d.get("streaming"):
        lines.append("")
        lines.append("⚠ 这次是在投屏过程中测量的：ping 会与视频抢空口，")
        lines.append("   延迟/抖动偏高属正常（关键看丢包率）。想看链路本底，")
        lines.append("   请先让 Mac 断开投屏再测一次。")
    lines.append("")
    lines.append("判断方法：路由器这段很好、Mac 这段一般/较差 → 瓶颈在 Wi‑Fi 空口；")
    lines.append("两段都差 → 问题在电脑或系统负载。")
    return "\n".join(lines)


def format_quality(q: dict) -> str:
    if not q.get("ok"):
        return "网络质量：无法测量\n" + str(q.get("error", ""))
    jitter = q["max"] - q["min"]
    verdict = "很好" if q["avg"] < 5 and q["loss"] == 0 and jitter < 10 else (
        "一般（可能有卡顿）" if q["avg"] < 20 and q["loss"] < 5 else "较差（容易卡顿）")
    return (f"目标：{q['ip']}\n"
            f"延迟：最小 {q['min']:.1f} / 平均 {q['avg']:.1f} / 最大 {q['max']:.1f} ms\n"
            f"抖动：{jitter:.1f} ms    丢包：{q['lost']}/{q['sent']}（{q['loss']:.0f}%）\n"
            f"判定：{verdict}")


def _shell32():
    import ctypes
    s = ctypes.windll.shell32
    s.ShellExecuteW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    s.ShellExecuteW.restype = ctypes.c_void_p
    return s


def ipv6_enabled(adapter: str = "Ethernet") -> bool:
    code, out = _run(["powershell", "-NoProfile", "-Command",
                      f"(Get-NetAdapterBinding -Name '{adapter}' -ComponentID ms_tcpip6).Enabled"],
                     timeout=25)
    return "true" in out.lower()


def set_ipv6_enabled(enabled: bool, adapter: str = "Ethernet") -> str:
    """开启/关闭指定网卡的 IPv6（需管理员权限）。"""
    cmd = "Enable-NetAdapterBinding" if enabled else "Disable-NetAdapterBinding"
    script = f"{cmd} -Name '{adapter}' -ComponentID ms_tcpip6"
    try:
        rc = _shell32().ShellExecuteW(None, "runas", "powershell.exe",
                                      f'-NoProfile -Command "{script}"', None, 0)
    except OSError as exc:
        return f"调用失败：{exc}"
    if rc <= 32:
        return "未执行（可能取消了管理员授权）"
    _log(f"ipv6 {'enabled' if enabled else 'disabled'} on {adapter}")
    return f"已{'开启' if enabled else '关闭'} {adapter} 的 IPv6（管理员授权）"


def apply_tuning() -> str:
    """以管理员权限执行网络调优（会弹一次 UAC）。"""
    script = Path(tempfile.gettempdir()) / "airflow_netopt.ps1"
    try:
        script.write_text(_TUNING_PS, encoding="utf-8-sig")
    except OSError as exc:
        return f"写入脚本失败：{exc}"
    try:
        shell32 = ctypes.windll.shell32
        shell32.ShellExecuteW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                          ctypes.c_wchar_p, ctypes.c_wchar_p,
                                          ctypes.c_wchar_p, ctypes.c_int]
        shell32.ShellExecuteW.restype = ctypes.c_void_p
        rc = shell32.ShellExecuteW(
            None, "runas", "powershell.exe",
            f'-NoProfile -ExecutionPolicy Bypass -File "{script}"', None, 1)
        if rc <= 32:
            return "未执行（可能取消了管理员授权）"
        return "已请求管理员权限执行，完成后按 F5 重启投屏生效。"
    except OSError as exc:
        return f"调用失败：{exc}"