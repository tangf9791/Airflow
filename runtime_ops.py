# -*- coding: utf-8 -*-
"""运行时环境与系统守护：uxplay 查找、--onedir 直跑、防火墙、Bonjour、mDNS 巡检与遥测解析。"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from config import APP_NAME
from win32_hooks import shell32

FIREWALL_RULE = "Airflow uxplay"
FIREWALL_LINK_RULE = "Airflow Link"


def runtime_dir() -> Path:
    """固定运行目录（LOCALAPPDATA/Airflow），供旧版单文件解压兜底使用。"""
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME


def _is_onedir_meipass(app_dir: Path, meipass: Path) -> bool:
    """判断 sys._MEIPASS 是否位于安装目录内部（--onedir），而非临时 _MEI*。"""
    try:
        resolved_app = app_dir.resolve()
        resolved_mei = meipass.resolve()
        return resolved_mei == resolved_app or resolved_mei.is_relative_to(resolved_app)
    except OSError:
        return False


def ensure_uxplay_runtime(app_version: str, log_fn=None) -> Path | None:
    """定位或准备永久路径的 uxplay.exe。

    --onedir 安装目录版（_internal\\uxplay）路径天然固定，直接返回，0ms 启动；
    仅当处于 --onefile 临时目录（%TEMP%\\_MEI*）时才复制到 LOCALAPPDATA。
    """
    log = log_fn or (lambda _m: None)
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        meipass_raw = getattr(sys, "_MEIPASS", "")
        meipass = Path(meipass_raw) if meipass_raw else None
        ext = app_dir / "uxplay" / "uxplay.exe"
        if ext.is_file():
            return ext
        if meipass is not None and _is_onedir_meipass(app_dir, meipass):
            bundled = meipass / "uxplay" / "uxplay.exe"
            if bundled.is_file():
                return bundled

    stable = runtime_dir() / "uxplay"
    exe = stable / "uxplay.exe"
    marker = stable / ".bundle-version"
    meipass_str = getattr(sys, "_MEIPASS", "")
    src = Path(meipass_str) / "uxplay" if meipass_str else None
    if src is not None and src.is_dir():
        try:
            fresh = (exe.is_file() and marker.is_file()
                     and marker.read_text(encoding="utf-8", errors="ignore").strip() == app_version)
        except OSError:
            fresh = False
        if not fresh:
            log(f"runtime: 复制 uxplay 到固定目录 {stable}")
            try:
                stable.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src, stable, dirs_exist_ok=True)
                marker.write_text(app_version, encoding="utf-8")
                log("runtime: 复制完成")
            except (OSError, shutil.Error) as exc:
                log(f"runtime: 复制失败（{exc}），继续使用现有文件")
    return exe if exe.is_file() else None


def kill_orphan_uxplay(log_fn=None) -> None:
    """清理没有 Airflow 托管的残留 uxplay（上次异常退出留下的）。"""
    log = log_fn or (lambda _m: None)
    try:
        res = subprocess.run(
            ["taskkill", "/IM", "uxplay.exe", "/F"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            log("清理残留 uxplay 进程")
    except (OSError, subprocess.SubprocessError):
        pass


def _parse_firewall_rule_ok(output: str, exe_path: str) -> bool:
    """解析 netsh show rule verbose 输出，判断放行规则是否启用且指向目标 exe。"""
    if not output or not exe_path:
        return False
    text = output.lower()
    if exe_path.lower() not in text:
        return False
    if "allow" not in text and "允许" not in text:
        return False
    for line in text.splitlines():
        if ":" in line:
            key, val = line.split(":", 1)
            if key.strip() in ("enabled", "已启用") and val.strip() in ("no", "否"):
                return False
    return True


def _firewall_rule_ok(exe: Path, rule_name: str = FIREWALL_RULE) -> bool:
    """检查放行规则是否已存在且指向当前 exe。"""
    try:
        res = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             f"name={rule_name}", "verbose"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if res.returncode != 0:
        return False
    return _parse_firewall_rule_ok(res.stdout or "", str(exe))


def ensure_firewall_rule(exe: Path, log_fn=None) -> None:
    """确保 uxplay 的入站放行规则存在（只需一次管理员确认）。"""
    log = log_fn or (lambda _m: None)
    if _firewall_rule_ok(exe, FIREWALL_RULE):
        return
    log("firewall: 添加 uxplay 放行规则（如弹出 UAC 请点“是”）")
    args = (f'/c netsh advfirewall firewall delete rule name="{FIREWALL_RULE}" >nul 2>&1 & '
            f'netsh advfirewall firewall add rule name="{FIREWALL_RULE}" dir=in action=allow '
            f'program="{exe}" enable=yes profile=any')
    try:
        shell32.ShellExecuteW(None, "runas", "cmd.exe", args, None, 0)
    except OSError as exc:
        log(f"firewall: 调用失败 {exc}")


def ensure_link_firewall_rule(exe: Path, log_fn=None) -> None:
    """确保 Airflow.exe 的伴侣/局域网分享入站规则存在（仅打包版，只需一次 UAC）。"""
    log = log_fn or (lambda _m: None)
    if _firewall_rule_ok(exe, FIREWALL_LINK_RULE):
        return
    log("firewall: 添加 Airflow Link 放行规则（如弹出 UAC 请点“是”）")
    args = (f'/c netsh advfirewall firewall delete rule name="{FIREWALL_LINK_RULE}" >nul 2>&1 & '
            f'netsh advfirewall firewall add rule name="{FIREWALL_LINK_RULE}" dir=in action=allow '
            f'program="{exe}" enable=yes profile=any')
    try:
        shell32.ShellExecuteW(None, "runas", "cmd.exe", args, None, 0)
    except OSError as exc:
        log(f"firewall: Airflow Link 调用失败 {exc}")


def _bonjour_query_info() -> dict:
    """查询 Bonjour Service 状态与退出码（识别 1067 秒崩）。"""
    try:
        res = subprocess.run(
            ["sc", "query", "Bonjour Service"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return {"state": "UNKNOWN", "win32_exit_code": 0}
    if res.returncode != 0:
        return {"state": "MISSING", "win32_exit_code": 0}
    out = res.stdout or ""
    up = out.upper()
    state = "UNKNOWN"
    for cand in ("STOP_PENDING", "START_PENDING", "RUNNING", "STOPPED"):
        if cand in up:
            state = cand
            break
    mo = re.search(r"WIN32_EXIT_CODE\s*:\s*(\d+)", up)
    exit_code = int(mo.group(1)) if mo else 0
    return {"state": state, "win32_exit_code": exit_code}


def _bonjour_state() -> str:
    """查询 Bonjour Service 状态：MISSING | RUNNING | STOP_PENDING | START_PENDING | STOPPED | UNKNOWN。"""
    return _bonjour_query_info()["state"]


def _sleep_step(secs: float, process_qt_events: bool) -> None:
    if process_qt_events:
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
    time.sleep(secs)


def _wait_bonjour_running(timeout: float = 12.0, process_qt_events: bool = True) -> bool:
    """轮询等待 Bonjour Service 进入 RUNNING 状态。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _bonjour_state() == "RUNNING":
            return True
        _sleep_step(0.4, process_qt_events)
    return _bonjour_state() == "RUNNING"


def _wait_bonjour_stable(timeout: float = 12.0, settle: float = 2.2,
                         process_qt_events: bool = True) -> tuple[bool, dict]:
    """等待 Bonjour Service 运行并在 settle 观察期内未秒崩（防止 0xc0000409/1067 假阳性）。"""
    deadline = time.monotonic() + timeout
    info = _bonjour_query_info()
    while info["state"] != "RUNNING" and time.monotonic() < deadline:
        _sleep_step(0.4, process_qt_events)
        info = _bonjour_query_info()
    if info["state"] != "RUNNING":
        return False, info
    settle_end = time.monotonic() + settle
    while time.monotonic() < settle_end:
        _sleep_step(0.35, process_qt_events)
        info = _bonjour_query_info()
        if info["state"] != "RUNNING":
            return False, info
    info = _bonjour_query_info()
    return info["state"] == "RUNNING", info


_REPAIR_BONJOUR_PS = r"""
param([string]$OutJson, [string]$LanIp = '')
$ErrorActionPreference = 'SilentlyContinue'
function Get-BonjourStatus {
    $raw = (sc.exe query "Bonjour Service" 2>&1 | Out-String)
    $st = 'UNKNOWN'
    foreach ($s in @('STOP_PENDING','START_PENDING','RUNNING','STOPPED')) {
        if ($raw.ToUpper().Contains($s)) { $st = $s; break }
    }
    $code = 0
    if ($raw -match 'WIN32_EXIT_CODE\s*:\s*(\d+)') { $code = [int]$matches[1] }
    return @{ state = $st; exit_code = $code }
}
net stop "Bonjour Service" /y | Out-Null
taskkill /IM mDNSResponder.exe /F | Out-Null
Start-Sleep -Milliseconds 300
sc.exe start "Bonjour Service" | Out-Null
Start-Sleep -Milliseconds 2500
$info = Get-BonjourStatus
$crashed1067 = ($info.state -ne 'RUNNING' -and $info.exit_code -eq 1067)
$disabled = @()
if ($info.state -ne 'RUNNING') {
    $adapters = Get-NetAdapter | Where-Object {
        $_.Status -eq 'Up' -and (($_.Name + ' ' + $_.InterfaceDescription) -match 'clash|mihomo|meta tunnel|wintun')
    }
    foreach ($a in $adapters) {
        $b = Get-NetAdapterBinding -Name $a.Name -ComponentID ms_tcpip6
        if ($b -and $b.Enabled) {
            Disable-NetAdapterBinding -Name $a.Name -ComponentID ms_tcpip6 -Confirm:$false | Out-Null
            $disabled += $a.Name
        }
    }
    if ($disabled.Count -gt 0) {
        Start-Sleep -Milliseconds 500
        taskkill /IM mDNSResponder.exe /F | Out-Null
        sc.exe start "Bonjour Service" | Out-Null
        Start-Sleep -Milliseconds 2600
        $info = Get-BonjourStatus
        if ($info.state -ne 'RUNNING' -and $info.exit_code -eq 1067) { $crashed1067 = $true }
    }
}
$pinnedMdns = $false
$lanAdapter = ''
$lanIfIndex = $null
if ($LanIp) {
    $ipObj = Get-NetIPAddress -AddressFamily IPv4 -IPAddress $LanIp | Select-Object -First 1
    if ($ipObj) {
        $lanIfIndex = [int]$ipObj.InterfaceIndex
        $lanAdapter = [string]$ipObj.InterfaceAlias
    }
}
if (-not $lanIfIndex) {
    $phys = Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' } | Select-Object -First 1
    if ($phys) {
        $lanIfIndex = [int]$phys.ifIndex
        $lanAdapter = [string]$phys.Name
    }
}
if ($info.state -eq 'RUNNING' -and $lanIfIndex) {
    $lanRoute = Get-NetRoute -DestinationPrefix '224.0.0.0/4' -InterfaceIndex $lanIfIndex -AddressFamily IPv4 | Select-Object -First 1
    $lanMetric = if ($lanRoute) { [int]$lanRoute.RouteMetric + [int]$lanRoute.InterfaceMetric } else { 999999 }
    $upIfs = @{}
    Get-NetIPInterface -AddressFamily IPv4 | Where-Object { $_.ConnectionState -eq 'Connected' } | ForEach-Object {
        $upIfs[[int]$_.ifIndex] = [int]$_.InterfaceMetric
    }
    $hasConflict = $false
    foreach ($r in (Get-NetRoute -DestinationPrefix '224.0.0.0/4' -AddressFamily IPv4)) {
        $idx = [int]$r.ifIndex
        if ($idx -eq $lanIfIndex -or $r.InterfaceAlias -match 'Loopback' -or -not $upIfs.ContainsKey($idx)) { continue }
        $ifaceMet = if ($r.InterfaceMetric -ne $null) { [int]$r.InterfaceMetric } else { $upIfs[$idx] }
        $tot = [int]$r.RouteMetric + $ifaceMet
        if ($tot -lt $lanMetric) {
            $hasConflict = $true
            break
        }
    }
    $existingPin = Get-NetRoute -DestinationPrefix '224.0.0.251/32' -InterfaceIndex $lanIfIndex -AddressFamily IPv4 -PolicyStore ActiveStore | Select-Object -First 1
    if ($hasConflict -or $existingPin) {
        Remove-NetRoute -DestinationPrefix '224.0.0.251/32' -PolicyStore ActiveStore -Confirm:$false | Out-Null
        New-NetRoute -DestinationPrefix '224.0.0.251/32' -InterfaceIndex $lanIfIndex -NextHop '0.0.0.0' -RouteMetric 1 -PolicyStore ActiveStore | Out-Null
        $verifyPin = Get-NetRoute -DestinationPrefix '224.0.0.251/32' -InterfaceIndex $lanIfIndex -AddressFamily IPv4 -PolicyStore ActiveStore | Select-Object -First 1
        if ($verifyPin) { $pinnedMdns = $true }
    }
}
$payload = [ordered]@{
    ok = ($info.state -eq 'RUNNING')
    state = $info.state
    exit_code = $info.exit_code
    disabled_tun_ipv6 = @($disabled)
    crashed_1067 = $crashed1067
    pinned_mdns_route = $pinnedMdns
    lan_adapter = $lanAdapter
}
$payload | ConvertTo-Json -Compress | Set-Content -Path $OutJson -Encoding UTF8
"""


def repair_bonjour(log_fn=None, process_qt_events: bool = True) -> dict:
    """提权修复 Bonjour 服务：处理 TUN IPv6 秒崩（1067）并锁定 224.0.0.251/32 mDNS 路由到物理网卡。"""
    log = log_fn or (lambda _m: None)
    log("bonjour: 启动诊断与自动修复")
    lan_ip = ""
    try:
        from netutil import local_ip
        lan_ip = local_ip()
    except Exception:  # noqa: BLE001
        lan_ip = ""
    tmp = Path(tempfile.gettempdir())
    script_file = tmp / "airflow_bonjour_repair.ps1"
    result_file = tmp / "airflow_bonjour_repair.json"
    try:
        result_file.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        script_file.write_text(_REPAIR_BONJOUR_PS, encoding="utf-8-sig")
    except OSError as exc:
        log(f"bonjour: 写入修复脚本失败 {exc}")
        info = _bonjour_query_info()
        return {
            "ok": False, "state": info["state"], "exit_code": info["win32_exit_code"],
            "disabled_tun_ipv6": [], "crashed_1067": False, "pinned_mdns_route": False,
        }

    lan_ip_arg = f' -LanIp "{lan_ip}"' if lan_ip else ""
    try:
        rc = shell32.ShellExecuteW(
            None, "runas", "powershell.exe",
            f'-NoProfile -ExecutionPolicy Bypass -File "{script_file}" -OutJson "{result_file}"{lan_ip_arg}',
            None, 0,
        )
        if not rc or int(rc) <= 32:
            log(f"bonjour: 修复授权失败 rc={rc}")
            info = _bonjour_query_info()
            return {
                "ok": False, "state": info["state"], "exit_code": info["win32_exit_code"],
                "disabled_tun_ipv6": [], "crashed_1067": False, "pinned_mdns_route": False,
                "uac_cancelled": True,
            }
    except OSError as exc:
        log(f"bonjour: 修复调用失败 {exc}")
        info = _bonjour_query_info()
        return {
            "ok": False, "state": info["state"], "exit_code": info["win32_exit_code"],
            "disabled_tun_ipv6": [], "crashed_1067": False, "pinned_mdns_route": False,
        }

    deadline = time.monotonic() + 20.0
    parsed: dict | None = None
    while time.monotonic() < deadline:
        if result_file.is_file() and result_file.stat().st_size > 2:
            time.sleep(0.15)
            try:
                parsed = json.loads(result_file.read_text(encoding="utf-8-sig", errors="replace"))
                if isinstance(parsed, dict):
                    break
            except (OSError, ValueError):
                parsed = None
        _sleep_step(0.35, process_qt_events)

    if not isinstance(parsed, dict):
        stable, info = _wait_bonjour_stable(timeout=4.0, settle=2.0, process_qt_events=process_qt_events)
        parsed = {
            "ok": stable,
            "state": info["state"],
            "exit_code": info["win32_exit_code"],
            "disabled_tun_ipv6": [],
            "crashed_1067": (not stable and info["win32_exit_code"] == 1067),
            "pinned_mdns_route": False,
        }
    else:
        # 即使脚本刚写完 JSON，再稳妥复核一次实际系统服务状态
        info = _bonjour_query_info()
        parsed["state"] = info["state"]
        parsed["exit_code"] = info["win32_exit_code"]
        parsed["ok"] = info["state"] == "RUNNING"
        parsed.setdefault("pinned_mdns_route", False)
        if not parsed["ok"] and info["win32_exit_code"] == 1067:
            parsed["crashed_1067"] = True

    log(
        f"bonjour: 修复结果 ok={parsed['ok']} state={parsed['state']} "
        f"exit={parsed['exit_code']} disabled_tun_ipv6={parsed.get('disabled_tun_ipv6')} "
        f"pinned_mdns_route={parsed.get('pinned_mdns_route')}"
    )
    return parsed


def restart_bonjour(log_fn=None, process_qt_events: bool = True) -> bool:
    """重启/修复 Bonjour 服务并等待稳定运行。"""
    return bool(repair_bonjour(log_fn=log_fn, process_qt_events=process_qt_events).get("ok"))


def ensure_bonjour_running(log_fn=None, process_qt_events: bool = True) -> bool:
    """Bonjour 服务若存在但未运行，尝试启动并验证没有立即崩溃（1067）。"""
    log = log_fn or (lambda _m: None)
    info = _bonjour_query_info()
    state = info["state"]
    if state == "RUNNING":
        return True
    if state == "MISSING":
        return False
    if state in ("START_PENDING", "STOP_PENDING"):
        log(f"bonjour: 当前状态 {state}，等待过渡完成")
        ok, info = _wait_bonjour_stable(timeout=6.0, settle=1.5, process_qt_events=process_qt_events)
        if ok:
            return True
        state = info["state"]
    log(f"bonjour: 服务未运行（{state}, exit={info['win32_exit_code']}），尝试启动")
    if state == "STOP_PENDING":
        return repair_bonjour(log_fn=log, process_qt_events=process_qt_events).get("ok", False)
    try:
        subprocess.run(
            ["sc", "start", "Bonjour Service"], capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        pass
    stable, info = _wait_bonjour_stable(timeout=4.0, settle=2.0, process_qt_events=process_qt_events)
    if stable:
        return True
    if info["win32_exit_code"] == 1067:
        log("bonjour: 启动后秒崩（WIN32_EXIT_CODE=1067，常见于虚拟 TUN IPv6 冲突，请点修复）")
        return False
    try:
        rc = shell32.ShellExecuteW(
            None, "runas", "cmd.exe", '/c sc start "Bonjour Service"', None, 0,
        )
        if rc and int(rc) > 32:
            stable, info = _wait_bonjour_stable(timeout=8.0, settle=2.0, process_qt_events=process_qt_events)
            if not stable:
                log(f"bonjour: 提权启动后仍未稳定运行 state={info['state']} exit={info['win32_exit_code']}")
            return stable
    except OSError as exc:
        log(f"bonjour: 提权启动失败 {exc}")
    return False


def resolve_uxplay() -> Path | None:
    """按优先级查找 uxplay.exe（外部 uxplay\\ > --onedir _internal\\uxplay\\ > 缓存）。"""
    env = os.environ.get("UXPLAY_EXE")
    if env and Path(env).is_file():
        return Path(env)
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        meipass = Path(getattr(sys, "_MEIPASS", app_dir))
        candidates = [app_dir, app_dir / "uxplay"]
        if _is_onedir_meipass(app_dir, meipass):
            candidates.append(meipass / "uxplay")
        candidates += [runtime_dir() / "uxplay", meipass / "uxplay", Path.cwd()]
    else:
        app_dir = Path(__file__).resolve().parent
        candidates = [app_dir, app_dir / "uxplay", Path.cwd()]
    for d in candidates:
        p = d / "uxplay.exe"
        if p.is_file():
            return p
    found = shutil.which("uxplay.exe")
    return Path(found) if found else None


def gstreamer_env(uxplay_path: Path) -> dict[str, str]:
    """Windows GStreamer 版 uxplay 需要指定插件/扫描器路径，并持久化插件缓存。"""
    d = uxplay_path.parent
    env: dict[str, str] = {}
    if (d / "bin").is_dir():
        env["PATH"] = str(d / "bin") + os.pathsep + os.environ.get("PATH", "")
    if (d / "lib" / "gstreamer-1.0").is_dir():
        env["GST_PLUGIN_PATH"] = str(d / "lib" / "gstreamer-1.0")
    scanner = d / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner.exe"
    if scanner.is_file():
        env["GST_PLUGIN_SCANNER"] = str(scanner)
    schemas = d / "share" / "glib-2.0" / "schemas"
    if schemas.is_dir():
        env["GSETTINGS_SCHEMA_DIR"] = str(schemas)
    try:
        rt = runtime_dir()
        rt.mkdir(parents=True, exist_ok=True)
        env["GST_REGISTRY"] = str(rt / "gstreamer-registry.bin")
    except OSError:
        pass
    return env


def bonjour_installed() -> bool:
    """检查 Bonjour 服务是否已安装。"""
    try:
        res = subprocess.run(
            ["sc", "query", "Bonjour Service"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return res.returncode == 0
    except OSError:
        return False


def find_bonjour_msi() -> Path | None:
    app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    meipass = Path(getattr(sys, "_MEIPASS", app_dir))
    for base in (app_dir, meipass, Path.cwd()):
        p = base / "uxplay" / "third_party" / "Bonjour64.msi"
        if p.is_file():
            return p
    return None


def install_bonjour(log_fn=None) -> bool:
    """自动安装 Apple Bonjour（申请管理员权限，静默安装并等待完成）。"""
    log = log_fn or (lambda _m: None)
    msi = find_bonjour_msi()
    if msi is None:
        log("bonjour: installer not found")
        return False
    log(f"bonjour: installing from {msi}")
    args = f'/i "{msi}" /passive /norestart'
    rc = shell32.ShellExecuteW(None, "runas", "msiexec.exe", args, None, 1)
    if not rc or int(rc) <= 32:
        log(f"bonjour: launch failed rc={rc}（用户取消或权限不足）")
        return False
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        if bonjour_installed():
            log("bonjour: installed")
            return True
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
        time.sleep(0.5)
    log("bonjour: install timeout")
    return bonjour_installed()


def find_dnssd_exe() -> str | None:
    """查找 Apple Bonjour 附带的 dns-sd.exe。"""
    found = shutil.which("dns-sd.exe") or shutil.which("dns-sd")
    if found:
        return found
    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "dns-sd.exe"
    return str(sys32) if sys32.is_file() else None


def mac_asset_text(filename: str) -> str | None:
    """读取 mac/ 目录下的资源文件（如 Swift 源码或安装脚本）。"""
    app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    meipass = Path(getattr(sys, "_MEIPASS", app_dir))
    for base in (app_dir, meipass, Path.cwd()):
        p = base / "mac" / filename
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8")
            except OSError:
                return None
    return None


def can_bind_port(port: int, proto: str = "tcp") -> bool:
    """探测端口是否可绑定（可准确识别 Hyper-V/WSL 系统保留端口段与进程占用）。"""
    sock_type = socket.SOCK_STREAM if proto == "tcp" else socket.SOCK_DGRAM
    sock = socket.socket(socket.AF_INET, sock_type)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        sock.bind(("0.0.0.0", int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _find_free_port(proto: str, start: int, used: set[int]) -> int | None:
    """从 start 起查找未被 Hyper-V/WSL 或其他进程占用的可用端口。"""
    for port in range(max(10000, int(start)), 49000):
        if port not in used and can_bind_port(port, proto):
            return port
    return None


def choose_uxplay_port_base(prefer_legacy: bool = True, start_base: int = 17000) -> int | None:
    """为 uxplay 选择无冲突的监听端口基准值。

    返回值：
      * 0    -> 标准 AirPlay 端口（TCP 7000/7001/7100 + UDP 6000/6001/7011）全部可用，传 `-p`
      * >0   -> 返回空闲高端口基准值 base，传 `-p <base>` 避开 Hyper-V/WSL 保留段
      * None -> 所有尝试失败，改由系统动态分配（不传 `-p`）
    """
    if prefer_legacy and start_base == 17000:
        tcp_ok = all(can_bind_port(p, "tcp") for p in (7000, 7001, 7100))
        udp_ok = all(can_bind_port(p, "udp") for p in (6000, 6001, 7011))
        if tcp_ok and udp_ok:
            return 0
    for base in range(max(10000, int(start_base)), 49000, 100):
        tcp_ok = all(can_bind_port(p, "tcp") for p in (base, base + 1, base + 2))
        udp_ok = all(can_bind_port(p, "udp") for p in (base, base + 1, base + 2))
        if tcp_ok and udp_ok:
            return base
    return None


def choose_uxplay_ports(prefer_legacy: bool = True, start_base: int = 17100) -> dict:
    """精细端口分配：仅迁移被 Hyper-V/WSL 或进程占用的端口，尽量保留标准 7000/7001。"""
    std_tcp = (7000, 7001, 7100)
    std_udp = (6000, 6001, 7011)
    if prefer_legacy:
        used_tcp: set[int] = set()
        used_udp: set[int] = set()
        tcp_out: list[int] = []
        udp_out: list[int] = []
        relocated: list[int] = []
        failed = False

        next_tcp = max(10000, int(start_base))
        for p in std_tcp:
            if p not in used_tcp and can_bind_port(p, "tcp"):
                tcp_out.append(p)
                used_tcp.add(p)
            else:
                alt = _find_free_port("tcp", next_tcp, used_tcp)
                if alt is None:
                    failed = True
                    break
                tcp_out.append(alt)
                used_tcp.add(alt)
                relocated.append(p)
                next_tcp = alt + 1

        if not failed:
            next_udp = max(10000, int(start_base))
            for p in std_udp:
                if p not in used_udp and can_bind_port(p, "udp"):
                    udp_out.append(p)
                    used_udp.add(p)
                else:
                    alt = _find_free_port("udp", next_udp, used_udp)
                    if alt is None:
                        failed = True
                        break
                    udp_out.append(alt)
                    used_udp.add(alt)
                    relocated.append(p)
                    next_udp = alt + 1

        if not failed:
            if not relocated:
                return {
                    "args": ["-p"],
                    "tcp": std_tcp,
                    "udp": std_udp,
                    "control_port": 7000,
                    "relocated": [],
                    "mode": "legacy",
                }
            return {
                "args": [
                    "-p", "tcp", f"{tcp_out[0]},{tcp_out[1]},{tcp_out[2]}",
                    "-p", "udp", f"{udp_out[0]},{udp_out[1]},{udp_out[2]}",
                ],
                "tcp": tuple(tcp_out),
                "udp": tuple(udp_out),
                "control_port": tcp_out[1],
                "relocated": relocated,
                "mode": "hybrid",
            }

    base = choose_uxplay_port_base(prefer_legacy=False, start_base=start_base)
    if base is not None and base > 0:
        blk = (base, base + 1, base + 2)
        return {
            "args": ["-p", str(base)],
            "tcp": blk,
            "udp": blk,
            "control_port": base + 1,
            "relocated": list(std_tcp),
            "mode": "custom",
        }
    return {
        "args": [],
        "tcp": (),
        "udp": (),
        "control_port": 0,
        "relocated": [],
        "mode": "dynamic",
    }


def find_listening_tcp_port(ports: tuple[int, ...] | list[int], pid: int = 0) -> int:
    """零连接扰动探测本机正在 LISTENING 的 TCP 控制端口（兼容 uxplay -p 监听 7000 或 7001）。"""
    cand = [int(p) for p in ports if p and int(p) > 0]
    if not cand:
        return 0
    suffixes = {f":{p}": p for p in cand}
    target_pid = str(int(pid)) if pid and int(pid) > 0 else ""
    try:
        res = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True, text=True, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and res.stdout:
            found: set[int] = set()
            for line in res.stdout.splitlines():
                parts = line.split()
                if len(parts) < 5 or parts[0].upper() != "TCP":
                    continue
                if parts[3].upper() not in ("LISTENING", "侦听", "正在侦听"):
                    continue
                if target_pid and parts[-1] != target_pid:
                    continue
                for sfx, p in suffixes.items():
                    if parts[1].endswith(sfx):
                        found.add(p)
            for p in cand:
                if p in found:
                    return p
            return 0
    except (OSError, subprocess.SubprocessError):
        pass
    for p in cand:
        if not can_bind_port(p, "tcp"):
            return p
    return 0


def is_tcp_port_listening(port: int, pid: int = 0) -> bool:
    """零连接扰动探测本机单个 TCP 端口是否已处于 LISTENING。"""
    return find_listening_tcp_port([port], pid=pid) > 0


def tcp_port_reachable(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    """探测本机 TCP 控制端口是否已真正开始监听并接受连接。"""
    if not port or int(port) <= 0:
        return False
    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
        return True
    except OSError:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _dnssd_browse_once(exe: str, service_type: str, timeout: float = 1.6) -> str:
    try:
        proc = subprocess.Popen(
            [exe, "-B", service_type, "local."],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return ""
    try:
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
        return out or ""
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
        return ""


def check_airplay_mdns(device_name: str, timeout: float = 2.5) -> bool:
    """巡检 _airplay._tcp.local 是否在 Bonjour 广播中可见。"""
    exe = find_dnssd_exe()
    if not exe or not device_name:
        return True
    out = _dnssd_browse_once(exe, "_airplay._tcp", timeout=timeout)
    return device_name.lower() in out.lower()


def check_airplay_mdns_full(device_name: str, timeout: float = 1.6) -> dict:
    """同时巡检 _airplay._tcp 与 _raop._tcp.local 的 Bonjour 注册可见性。"""
    exe = find_dnssd_exe()
    if not exe or not device_name:
        return {"dnssd_available": False, "airplay_ok": True, "raop_ok": True, "ok": True}
    procs: dict[str, subprocess.Popen] = {}
    outs: dict[str, str] = {"_airplay._tcp": "", "_raop._tcp": ""}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for svc in ("_airplay._tcp", "_raop._tcp"):
        try:
            procs[svc] = subprocess.Popen(
                [exe, "-B", svc, "local."],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=flags,
            )
        except OSError:
            pass
    deadline = time.monotonic() + float(timeout)
    for svc, proc in procs.items():
        rem = max(0.15, deadline - time.monotonic())
        try:
            out, _ = proc.communicate(timeout=rem)
            outs[svc] = out or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                out, _ = proc.communicate(timeout=1.0)
                outs[svc] = out or ""
            except (OSError, subprocess.SubprocessError):
                pass
        except OSError:
            pass
    needle = device_name.lower()
    airplay_ok = needle in outs["_airplay._tcp"].lower()
    raop_ok = needle in outs["_raop._tcp"].lower()
    return {
        "dnssd_available": True,
        "airplay_ok": airplay_ok,
        "raop_ok": raop_ok,
        "ok": airplay_ok and raop_ok,
    }


def _parse_multicast_routes(route_output: str, lan_ip: str = "") -> dict:
    """解析 `route print 224.0.0.0` 与 `224.0.0.251` 输出，识别虚拟网卡抢占及 mDNS /32 锁定状态。"""
    lan_metric: int | None = None
    hijacker_ip = ""
    hijacker_metric: int | None = None
    pin_lan_metric: int | None = None
    pin_other_ip = ""
    pin_other_metric: int | None = None
    routes: list[dict] = []
    for raw in (route_output or "").splitlines():
        parts = raw.split()
        if len(parts) < 5:
            continue
        dest, mask = parts[0], parts[1]
        if not ((dest == "224.0.0.0" and mask == "240.0.0.0") or (dest == "224.0.0.251" and mask == "255.255.255.255")):
            continue
        iface_ip = parts[-2].strip()
        try:
            metric = int(parts[-1])
        except ValueError:
            continue
        routes.append({"prefix": f"{dest}/32" if dest == "224.0.0.251" else "224.0.0.0/4", "interface": iface_ip, "metric": metric})
        if dest == "224.0.0.251":
            if lan_ip and iface_ip == lan_ip:
                if pin_lan_metric is None or metric < pin_lan_metric:
                    pin_lan_metric = metric
            elif iface_ip not in ("", "127.0.0.1", "0.0.0.0"):
                if pin_other_metric is None or metric < pin_other_metric:
                    pin_other_metric = metric
                    pin_other_ip = iface_ip
        else:
            if lan_ip and iface_ip == lan_ip:
                if lan_metric is None or metric < lan_metric:
                    lan_metric = metric
            elif iface_ip not in ("", "127.0.0.1", "0.0.0.0"):
                if hijacker_metric is None or metric < hijacker_metric:
                    hijacker_metric = metric
                    hijacker_ip = iface_ip

    mdns_pinned = bool(
        lan_ip
        and pin_lan_metric is not None
        and (pin_other_metric is None or pin_lan_metric <= pin_other_metric)
    )
    if mdns_pinned:
        conflict = False
        hijacker_ip = ""
        hijacker_metric = None
    elif lan_ip and pin_other_metric is not None and (pin_lan_metric is None or pin_other_metric < pin_lan_metric):
        conflict = True
        hijacker_ip = pin_other_ip
        hijacker_metric = pin_other_metric
    else:
        conflict = bool(
            lan_metric is not None
            and hijacker_metric is not None
            and hijacker_metric < lan_metric
        )
    return {
        "conflict": conflict,
        "mdns_pinned": mdns_pinned,
        "lan_ip": lan_ip,
        "lan_metric": lan_metric,
        "hijacker_ip": hijacker_ip if conflict else "",
        "hijacker_metric": hijacker_metric if conflict else None,
        "routes": routes,
    }


def check_multicast_conflict(lan_ip: str = "") -> dict:
    """检查当前系统 mDNS 组播路由（224.0.0.0/4 与 224.0.0.251/32）是否被低跃点虚拟网卡抢占。"""
    if not lan_ip:
        try:
            from netutil import local_ip
            lan_ip = local_ip()
        except Exception:  # noqa: BLE001
            lan_ip = ""
    chunks: list[str] = []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for target in ("224.0.0.0", "224.0.0.251"):
        try:
            res = subprocess.run(
                ["route", "print", target],
                capture_output=True, text=True, timeout=5,
                creationflags=flags,
            )
            if res.stdout:
                chunks.append(res.stdout)
        except (OSError, subprocess.SubprocessError):
            pass
    return _parse_multicast_routes("\n".join(chunks), lan_ip=lan_ip)


def run_health_check(
    device_name: str,
    control_port: int,
    uxplay_exe: Path | None,
    uxplay_running: bool,
    uxplay_ready: bool,
    lan_ip: str = "",
    uxplay_pid: int = 0,
    tcp_ports: tuple[int, ...] = (),
) -> dict:
    """端到端自检：AirPlay 引擎端口监听、Bonjour 服务/退出码、广播注册、防火墙与组播冲突。"""
    if not lan_ip:
        try:
            from netutil import local_ip
            lan_ip = local_ip()
        except Exception:  # noqa: BLE001
            lan_ip = ""

    probe_ports = tuple(int(p) for p in tcp_ports if p and int(p) > 0)
    if not probe_ports and control_port > 0:
        probe_ports = (int(control_port),)

    port_ok = False
    listening_port = 0
    if not uxplay_running:
        engine = "error"
    elif not uxplay_ready:
        engine = "starting"
    elif not probe_ports:
        port_ok = True
        engine = "ok"
    else:
        listening_port = find_listening_tcp_port(probe_ports, pid=uxplay_pid)
        port_ok = listening_port > 0
        engine = "ok" if port_ok else "warn"

    b_info = _bonjour_query_info()
    b_state = b_info["state"]
    b_exit = int(b_info["win32_exit_code"])
    if b_state == "RUNNING" and uxplay_ready:
        mdns = check_airplay_mdns_full(device_name, timeout=1.6)
    elif b_state != "RUNNING":
        mdns = {"dnssd_available": False, "airplay_ok": False, "raop_ok": False, "ok": False}
    else:
        mdns = {"dnssd_available": False, "airplay_ok": True, "raop_ok": True, "ok": True}

    firewall_ok = _firewall_rule_ok(uxplay_exe, FIREWALL_RULE) if uxplay_exe is not None else False
    multicast = (
        check_multicast_conflict(lan_ip)
        if lan_ip
        else {"conflict": False, "mdns_pinned": False, "lan_ip": "", "lan_metric": None, "hijacker_ip": "", "hijacker_metric": None}
    )

    if engine == "error" or b_state != "RUNNING" or not lan_ip:
        overall = "error"
    elif engine == "starting":
        overall = "starting"
    elif (not mdns["ok"]) or multicast["conflict"] or (not firewall_ok) or engine == "warn":
        overall = "warn"
    else:
        overall = "ok"

    return {
        "overall": overall,
        "engine": engine,
        "uxplay_running": uxplay_running,
        "uxplay_ready": uxplay_ready,
        "control_port": listening_port or control_port,
        "listening_port": listening_port,
        "port_ok": port_ok,
        "bonjour_state": b_state,
        "bonjour_exit_code": b_exit,
        "mdns": mdns,
        "firewall_ok": firewall_ok,
        "lan_ip": lan_ip,
        "multicast": multicast,
    }


def _parse_fps_plist(xml_text: str) -> dict | None:
    """解析 uxplay -FPSdata 输出的 Apple XML plist 遥测块。"""
    if not xml_text or "<plist" not in xml_text:
        return None
    try:
        data = plistlib.loads(xml_text.encode("utf-8", errors="ignore"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    tx_bps = float(data.get("txUsageAvg", 0) or 0) * 8.0
    cap_bps = float(data.get("txCapacityAvg", 0) or 0) * 8.0
    return {
        "encoder_fps": float(data.get("encoderCurrentFPS", 0) or 0),
        "sent_fps": float(data.get("sentFramesAvg", 0) or 0),
        "submit_fps": float(data.get("submitSurfaceFPS", 0) or 0),
        "rtt_ms": int(round(float(data.get("rttAvg", 0) or 0))),
        "loss": float(data.get("lossAvg", 0) or 0),
        "tx_mbps": tx_bps / 1_000_000.0,
        "cap_mbps": cap_bps / 1_000_000.0,
    }


def _classify_uxplay_event(data: str) -> dict:
    """解析 uxplay 日志输出片段，提取设备信息、连接/断开、mDNS 错误与帧率遥测。"""
    evt: dict = {
        "mac": "",
        "ip": "",
        "model": "",
        "ready": False,
        "ports_line": "",
        "connected": False,
        "disconnected": False,
        "dnssd_failed": False,
        "socket_failed": False,
        "fps": None,
        "is_fps_only": False,
    }
    if not data:
        return evt
    mo_mac = re.search(r"deviceID\s*=\s*([0-9A-Fa-f:]{17})", data)
    if mo_mac:
        evt["mac"] = mo_mac.group(1).upper()
    mo_ip = re.search(r"Remote:\s*([0-9a-fA-F:.]+)", data)
    if mo_ip:
        evt["ip"] = mo_ip.group(1)
    mo_ports = re.search(r"using network ports[^\r\n]*", data)
    if mo_ports:
        evt["ports_line"] = mo_ports.group(0).strip()
    if "Initialized server socket" in data:
        evt["ready"] = True
    if "connection request from" in data:
        evt["connected"] = True
        mo = re.search(r"connection request from .*?\(([^)]+)\)", data)
        if mo:
            evt["model"] = mo.group(1)
    if "Begin streaming" in data:
        evt["connected"] = True
    if ("dnssd_register_raop failed" in data
            or "dnssd_register_airplay failed" in data):
        evt["dnssd_failed"] = True
    if ("raop_rtp_mirror initializing socket failed" in data
            or "raop_rtp initializing socket failed" in data
            or "Error binding" in data
            or "Unable to bind" in data):
        evt["socket_failed"] = True
    if ("Connection closed" in data
            or "raop_rtp_mirror->running is no longer true" in data
            or "Output window was closed" in data
            or "raop_rtp_mirror stopped" in data):
        evt["disconnected"] = True

    fps_pat = re.compile(r"(?:\bfps\b\s*[:=]\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*fps\b)", re.I)
    non_empty = [ln.strip() for ln in data.splitlines() if ln.strip()]
    fps_lines = 0
    for ln in non_empty:
        mo_fps = fps_pat.search(ln)
        if mo_fps:
            val_str = mo_fps.group(1) or mo_fps.group(2)
            try:
                evt["fps"] = float(val_str)
                fps_lines += 1
            except ValueError:
                pass
    if (
        evt["fps"] is not None
        and non_empty
        and fps_lines == len(non_empty)
        and not evt["mac"]
        and not evt["ip"]
        and not evt["model"]
        and not evt["ready"]
        and not evt["connected"]
        and not evt["disconnected"]
        and not evt["dnssd_failed"]
        and not evt["socket_failed"]
    ):
        evt["is_fps_only"] = True
    return evt
