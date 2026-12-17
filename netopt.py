# -*- coding: utf-8 -*-
"""网络侧：Windows 网络栈调优 + 到客户端（Mac/iPad）的链路质量测量。"""

from __future__ import annotations

import ctypes
import re
import subprocess
import tempfile
import time
from pathlib import Path

from netutil import default_gateway, local_ip, primary_adapter

_TUNING_PS = r"""
$ErrorActionPreference = "SilentlyContinue"
reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile" /v NetworkThrottlingIndex /t REG_DWORD /d 4294967295 /f | Out-Null
reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile" /v SystemResponsiveness /t REG_DWORD /d 10 /f | Out-Null
reg add "HKLM\SYSTEM\CurrentControlSet\Services\AFD\Parameters" /v FastSendDatagramThreshold /t REG_DWORD /d 1500 /f | Out-Null
$log = @(
    "Windows Multimedia: NetworkThrottlingIndex -> 0xFFFFFFFF, SystemResponsiveness -> 10",
    "Windows UDP Stack: AFD FastSendDatagramThreshold -> 1500"
)
$adapters = @(Get-NetAdapter -Physical | Where-Object { $_.Status -eq "Up" })
if ($adapters.Count -eq 0) {
    $adapters = @(Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.Name -notmatch "FlClash|Tailscale|vEthernet|WSL|Bluetooth|Loopback|Tunnel" })
}
$targetKeywords = @("*EEE", "AdvancedEEE", "EnableGreenEthernet", "PowerSavingMode", "*InterruptModeration", "*FlowControl")
$adapters | ForEach-Object {
    $name = $_.Name
    $guid = [string]$_.InterfaceGuid
    if ($guid) {
        $ifKey = "HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\$guid"
        reg add $ifKey /v TcpAckFrequency /t REG_DWORD /d 1 /f | Out-Null
        reg add $ifKey /v TCPNoDelay /t REG_DWORD /d 1 /f | Out-Null
        $log += ("{0} / TCP Quick-ACK: TcpAckFrequency=1, TCPNoDelay=1" -f $name)
    }
    Get-NetAdapterAdvancedProperty -Name $name -ErrorAction SilentlyContinue |
        Where-Object {
            ($targetKeywords -contains $_.RegistryKeyword) -or
            ($_.DisplayName -match "Energy|Green|Power Saving|Idle Power|Ultra Low|Interrupt Moderation|Flow Control")
        } |
        ForEach-Object {
            $dn = $_.DisplayName
            $rk = $_.RegistryKeyword
            $before = $_.DisplayValue
            if ([string]$_.RegistryValue -eq "0") {
                $log += ("{0} / {1}: {2} (already Disabled)" -f $name, $dn, $before)
                return
            }
            $ok = $false
            if ($rk) {
                $err = $null
                Set-NetAdapterAdvancedProperty -Name $name -RegistryKeyword $rk -RegistryValue 0 -ErrorAction SilentlyContinue -ErrorVariable err
                if (-not $err) { $ok = $true }
            }
            if (-not $ok) {
                foreach ($dv in @("Disabled", "已禁用")) {
                    $err = $null
                    Set-NetAdapterAdvancedProperty -Name $name -DisplayName $dn -DisplayValue $dv -ErrorAction SilentlyContinue -ErrorVariable err
                    if (-not $err) { $ok = $true; break }
                }
            }
            if ($ok) {
                $log += ("{0} / {1}: {2} -> Disabled" -f $name, $dn, $before)
            } else {
                $log += ("{0} / {1}: {2} -> Failed" -f $name, $dn, $before)
            }
        }
}
$log | Out-File -FilePath "$env:TEMP\airseam_netopt_result.txt" -Encoding utf8
Write-Output "airseam-netopt-done"
"""


def _percentile(sorted_vals: list[float], pct: float) -> float:
    """计算已排序列表的百分位数（线性插值）。"""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _run(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)


def ping_quality(ip: str, count: int = 20) -> dict:
    """ping 客户端，返回 min/avg/p50/p95/p99/max 延迟与丢包率（毫秒）。"""
    if not ip:
        return {"ok": False, "error": "还没有记录到 Mac 的地址（先让 Mac 连接一次）"}
    flag = "-6" if ":" in ip else "-4"
    code, out = _run(["ping", flag, "-n", str(count), "-w", "1000", ip],
                     timeout=count * 2 + 15)
    times = [float(x) for x in re.findall(r"(?:时间|time)[=<]\s*([\d.]+)\s*ms", out, re.I)]
    if not times:
        return {"ok": False, "error": f"ping 不通 {ip}\n{out[-200:]}".strip()}
    lost = max(0, count - len(times))
    st = sorted(times)
    p50 = _percentile(st, 50.0)
    p95 = _percentile(st, 95.0)
    p99 = _percentile(st, 99.0)
    return {
        "ok": True,
        "ip": ip,
        "min": st[0],
        "avg": sum(st) / len(st),
        "p50": p50,
        "p95": p95,
        "p99": p99,
        "max": st[-1],
        "jitter_p95": max(0.0, p95 - p50),
        "sent": count,
        "lost": lost,
        "loss": lost / count * 100,
    }


def detect_vpn_conflicts() -> list[str]:
    """检测持有组播路由（224.0.0.0/4）或正在运行的 VPN/TUN 虚拟网卡。"""
    ps = r"""
$ErrorActionPreference = 'SilentlyContinue'
$mcast = @(Get-NetRoute -DestinationPrefix '224.0.0.0/4' | Select-Object -ExpandProperty InterfaceAlias)
$up = @(Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } | ForEach-Object {
    [PSCustomObject]@{
        Name = $_.Name
        Desc = $_.InterfaceDescription
        HasMcast = ($mcast -contains $_.Name)
    }
})
$up | ConvertTo-Json -Compress
"""
    code, out = _run(["powershell", "-NoProfile", "-Command", ps], timeout=15)
    if code != 0 or not out.strip():
        return []
    import json
    try:
        parsed = json.loads(out.strip())
    except ValueError:
        return []
    rows = [parsed] if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    vpn_kw = ("clash", "mihomo", "meta tunnel", "tailscale", "wireguard", "wintun", "tap-", "cfw")
    conflicts: list[str] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        name = str(r.get("Name") or "")
        desc = str(r.get("Desc") or "")
        combined = f"{name} {desc}".lower()
        if any(k in combined for k in vpn_kw):
            if r.get("HasMcast"):
                conflicts.append(f"{name}（{desc}）持有组播路由 224.0.0.0/4")
            else:
                conflicts.append(f"{name}（{desc}）运行中")
    return conflicts


def _log(msg: str) -> None:
    try:
        from datetime import datetime
        p = Path(tempfile.gettempdir()) / "Airseam.log"
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] net: {msg}\n")
    except OSError:
        pass


def arp_v4_for_mac(mac: str) -> str:
    """从 ARP 表按 MAC 找 IPv4；只接受与 PC 同网段（同 /24）的地址，避免误匹配。"""
    if not mac:
        return ""
    norm = mac.replace("-", ":").upper()
    pc_ip = local_ip()
    prefix = pc_ip.rsplit(".", 1)[0] + "." if pc_ip.count(".") == 3 else ""
    code, out = _run(["arp", "-a"], timeout=20)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            ip, hw = parts[0], parts[1].replace("-", ":").upper()
            if hw == norm and prefix and ip.startswith(prefix):
                return ip
    return ""


def diagnose_link(mac_ip: str, mac: str = "", count: int = 20,
                  streaming: bool = False) -> dict:
    """同时测到路由器（有线基线）与到 Mac（Wi-Fi 段），定位卡顿来源。"""
    gw = default_gateway()
    alt = arp_v4_for_mac(mac) if (":" in mac_ip and mac) else ""
    res = {"gateway_ip": gw,
           "mac_ip": mac_ip,
           "alt": ping_quality(alt, count) if alt else None,
           "streaming": streaming,
           "vpn_conflicts": detect_vpn_conflicts(),
           "gateway": ping_quality(gw, count) if gw else None,
           "mac": ping_quality(mac_ip, count)}
    g = res["gateway"]
    m = res["mac"]
    _log(f"target={mac_ip} family={'v6' if ':' in mac_ip else 'v4'} gateway={gw} "
         + (f"gw_avg={g['avg']:.1f}ms gw_p95={g.get('p95', g['max']):.1f}ms loss={g['loss']:.0f}% "
            if g and g.get("ok") else "gw=NA ")
         + (f"mac_avg={m['avg']:.1f}ms mac_p95={m.get('p95', m['max']):.1f}ms "
            f"jitter={m['max'] - m['min']:.1f}ms loss={m['loss']:.0f}%"
            if m.get("ok") else f"mac=NA {m.get('error', '')}"))
    return res


def _brief(q: dict) -> str:
    if not q or not q.get("ok"):
        return "无法测量（" + str((q or {}).get("error", "未知")) + "）"
    p95 = q.get("p95", q["max"])
    jitter = q.get("jitter_p95", q["max"] - q["min"])
    if q["avg"] < 5 and p95 < 10 and q["loss"] == 0:
        verdict = "很好"
    elif q["avg"] < 20 and p95 < 35 and q["loss"] < 5:
        verdict = "一般"
    else:
        verdict = "较差"
    return (f"平均 {q['avg']:.1f} / P95 {p95:.1f} / 最大 {q['max']:.1f} ms"
            f"（抖动 {jitter:.1f} ms，丢包 {q['loss']:.0f}%）→ {verdict}")


def format_link(d: dict) -> str:
    lines = []
    if d.get("gateway"):
        lines.append(f"到路由器（有线）：{_brief(d['gateway'])}")
    else:
        lines.append("到路由器：未能识别网关")
    lines.append(f"到 Mac（{d.get('mac_ip') or '?'}）：{_brief(d['mac'])}")
    if d.get("alt"):
        lines.append(f"到 Mac（IPv4 对照）：{_brief(d['alt'])}")
    if d.get("vpn_conflicts"):
        lines.append("")
        lines.append("⚠ 检测到 VPN/TUN 虚拟网卡（可能干扰 mDNS/AirPlay）：")
        for c in d["vpn_conflicts"]:
            lines.append(f"   - {c}")
        lines.append("   建议在 FlClash / Surge 等代理的 TUN 绕行列表加入：192.168.10.0/24、224.0.0.0/4、*.local")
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
    p50 = q.get("p50", q["avg"])
    p95 = q.get("p95", q["max"])
    p99 = q.get("p99", q["max"])
    jitter = q.get("jitter_p95", q["max"] - q["min"])
    verdict = "很好" if q["avg"] < 5 and p95 < 10 and q["loss"] == 0 else (
        "一般（可能有卡顿）" if q["avg"] < 20 and p95 < 35 and q["loss"] < 5 else "较差（容易卡顿）")
    return (f"目标：{q['ip']}\n"
            f"延迟：最小 {q['min']:.1f} / P50 {p50:.1f} / 平均 {q['avg']:.1f} / "
            f"P95 {p95:.1f} / P99 {p99:.1f} / 最大 {q['max']:.1f} ms\n"
            f"抖动：{jitter:.1f} ms    丢包：{q['lost']}/{q['sent']}（{q['loss']:.0f}%）\n"
            f"判定：{verdict}")


def _shell32():
    import ctypes
    s = ctypes.windll.shell32
    s.ShellExecuteW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    s.ShellExecuteW.restype = ctypes.c_void_p
    return s


def _resolve_adapter(adapter: str = "") -> str:
    return adapter or primary_adapter() or "Ethernet"


def ipv6_enabled(adapter: str = "") -> bool:
    target = _resolve_adapter(adapter).replace("'", "''")
    code, out = _run(["powershell", "-NoProfile", "-Command",
                      f"(Get-NetAdapterBinding -Name '{target}' -ComponentID ms_tcpip6).Enabled"],
                     timeout=25)
    return "true" in out.lower()


def set_ipv6_enabled(enabled: bool, adapter: str = "") -> str:
    """开启/关闭指定网卡的 IPv6（需管理员权限），并等待验证结果。"""
    target = _resolve_adapter(adapter)
    safe_target = target.replace("'", "''")
    cmd = "Enable-NetAdapterBinding" if enabled else "Disable-NetAdapterBinding"
    script = f"{cmd} -Name '{safe_target}' -ComponentID ms_tcpip6"
    try:
        rc = _shell32().ShellExecuteW(None, "runas", "powershell.exe",
                                      f'-NoProfile -Command "{script}"', None, 0)
    except OSError as exc:
        return f"调用失败：{exc}"
    if not rc or int(rc) <= 32:
        return "未执行（可能取消了管理员授权）"
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if ipv6_enabled(target) == enabled:
            _log(f"ipv6 {'enabled' if enabled else 'disabled'} on {target}")
            return f"已{'开启' if enabled else '关闭'} {target} 的 IPv6（已验证）"
        time.sleep(0.3)
    actual = ipv6_enabled(target)
    _log(f"ipv6 set {enabled} on {target} -> actual={actual}")
    return f"已请求修改 {target} 的 IPv6，当前状态：{'开启' if actual else '关闭'}"


def apply_tuning() -> str:
    """以管理员权限执行网络调优（会弹一次 UAC），并回读实际变更明细。"""
    tmp = Path(tempfile.gettempdir())
    script = tmp / "airseam_netopt.ps1"
    result_file = tmp / "airseam_netopt_result.txt"
    try:
        result_file.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        script.write_text(_TUNING_PS, encoding="utf-8-sig")
    except OSError as exc:
        return f"写入脚本失败：{exc}"
    try:
        rc = _shell32().ShellExecuteW(
            None, "runas", "powershell.exe",
            f'-NoProfile -ExecutionPolicy Bypass -File "{script}"', None, 0)
        if not rc or int(rc) <= 32:
            return "未执行（可能取消了管理员授权）"
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if result_file.is_file() and result_file.stat().st_size > 0:
                time.sleep(0.15)
                try:
                    details = result_file.read_text(encoding="utf-8-sig", errors="replace").strip()
                except OSError:
                    details = ""
                if details:
                    _log("tuning applied:\n" + details)
                    return f"网络优化已完成（按 F5 重启投屏生效）：\n\n{details}"
                break
            time.sleep(0.25)
        return "已请求管理员权限执行，完成后按 F5 重启投屏生效。"
    except OSError as exc:
        return f"调用失败：{exc}"