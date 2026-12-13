# -*- coding: utf-8 -*-
"""网络诊断：检查 AirPlay 接收的关键条件（IP / Bonjour / 防火墙 / 进程）。"""

from __future__ import annotations

import subprocess

from netutil import get_primary_lan_info


def _run(cmd: list[str], timeout: int = 12) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)


def diagnose() -> str:
    lines: list[str] = []
    info = get_primary_lan_info(refresh=True)
    ip = info["ip"]
    adapter = info["adapter"]
    lines.append(
        f"本机局域网 IP：{ip or '未获取到（检查网络）'}"
        + (f"（网卡：{adapter}）" if adapter else "")
    )

    if adapter:
        safe_adapter = adapter.replace("'", "''")
        code, out = _run([
            "powershell", "-NoProfile", "-Command",
            f"(Get-NetAdapterBinding -Name '{safe_adapter}' -ComponentID ms_tcpip6).Enabled",
        ], timeout=15)
        v6 = "true" in out.lower()
        lines.append(f"网卡 IPv6 绑定：{adapter} -> {'开启' if v6 else '已关闭 ✓'}")

        code, nic_out = _run([
            "powershell", "-NoProfile", "-Command",
            f"Get-NetAdapterAdvancedProperty -Name '{safe_adapter}' -ErrorAction SilentlyContinue | "
            "Where-Object { $_.RegistryKeyword -in @('*EEE','*InterruptModeration','*FlowControl','PowerSavingMode','EnableGreenEthernet') } | "
            "ForEach-Object { \"$($_.DisplayName): $($_.DisplayValue)\" }",
        ], timeout=15)
        if code == 0 and nic_out.strip():
            lines.append("网卡低延迟参数：")
            for row in nic_out.strip().splitlines():
                lines.append(f"  · {row.strip()}")

    code, out = _run(["sc", "query", "Bonjour Service"])
    up = out.upper()
    if code != 0:
        lines.append("Bonjour 服务：未安装（启动 Airflow 时会自动安装）")
    elif "RUNNING" in up:
        lines.append("Bonjour 服务：运行中 ✓")
    elif "STOP_PENDING" in up:
        lines.append("Bonjour 服务：正卡在 STOP_PENDING ⚠（需重启 Airflow 强制清理）")
    elif "START_PENDING" in up:
        lines.append("Bonjour 服务：正在启动…")
    else:
        lines.append("Bonjour 服务：已安装但未运行 ⚠（重启 Airflow 会自动拉起）")

    code, out = _run(["netsh", "advfirewall", "firewall", "show", "rule",
                      "name=Airflow uxplay", "verbose"])
    low = out.lower()
    if code == 0 and ("allow" in low or "允许" in low):
        lines.append("uxplay 防火墙放行：已配置 ✓")
    else:
        lines.append("uxplay 防火墙放行：缺失（重启 Airflow 会自动添加，需点一次 UAC）")

    ps_profile = (
        f"(Get-NetConnectionProfile -InterfaceAlias '{adapter.replace(chr(39), chr(39)*2)}').NetworkCategory"
        if adapter
        else "(Get-NetConnectionProfile | Select-Object -First 1).NetworkCategory"
    )
    code, out = _run(["powershell", "-NoProfile", "-Command", ps_profile], timeout=25)
    cat = out.strip().splitlines()[-1].strip() if out.strip() else "未知"
    lines.append(f"网络类型：{cat}" + (" ✓" if cat.lower() == "private" else "（建议改为“专用网络”）"))

    code, out = _run(["tasklist", "/FI", "IMAGENAME eq uxplay.exe"])
    lines.append("uxplay 进程：" + ("运行中 ✓" if "uxplay.exe" in out.lower() else "未运行"))

    from runtime_ops import can_bind_port, choose_uxplay_port_base
    if "uxplay.exe" not in out.lower():
        port_base = choose_uxplay_port_base(prefer_legacy=True)
        if port_base == 0:
            lines.append("AirPlay 标准端口（7000/7001/7100）：全部可用 ✓")
        elif isinstance(port_base, int):
            lines.append(f"AirPlay 标准端口被系统保留（如 Hyper-V/WSL），将自动避让至端口段 {port_base}+ ✓")
        else:
            lines.append("AirPlay 端口探测：默认高端口繁忙（将由系统动态分配）")
    elif not can_bind_port(7100, "tcp"):
        lines.append("AirPlay 端口状态：标准视频端口 7100 已被绑定（正在服务或被系统保留）")

    try:
        from netopt import detect_vpn_conflicts
        conflicts = detect_vpn_conflicts()
    except Exception:  # noqa: BLE001
        conflicts = []
    if conflicts:
        lines.append("VPN/TUN 路由检查：⚠ 发现活跃虚拟网卡")
        for c in conflicts:
            lines.append(f"  · {c}")
        lines.append("  建议在代理 TUN 绕行列表加入：192.168.10.0/24、224.0.0.0/4、*.local")
    else:
        lines.append("VPN/TUN 路由检查：无活跃冲突 ✓")
    return "\n".join(lines)
