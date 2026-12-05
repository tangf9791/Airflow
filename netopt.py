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
Get-NetAdapter | Where-Object { $_.Status -eq "Up" } | ForEach-Object {
    $name = $_.Name
    foreach ($p in @("Energy Efficient Ethernet", "Green Ethernet", "Power Saving Mode",
                     "Ultra Low Power Mode", "Gigabit Lite", "Interrupt Moderation")) {
        if ($p -eq "Interrupt Moderation") { continue }
        Set-NetAdapterAdvancedProperty -Name $name -DisplayName $p -DisplayValue "Disabled" -ErrorAction SilentlyContinue
    }
}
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
