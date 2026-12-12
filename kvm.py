# -*- coding: utf-8 -*-
"""Deskflow（键盘共享 / KVM）集成辅助：查找、解压、检测可执行文件。"""

from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

from config import APP_NAME
from netutil import local_ip

BUNDLE_ZIP_NAME = "deskflow-portable.zip"


def portable_dir() -> Path:
    """解压后的 Deskflow 便携目录。"""
    return Path(os.environ.get("APPDATA", str(Path.home()))) / APP_NAME / "deskflow"


def find_bundle_zip() -> Path | None:
    app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    meipass = Path(getattr(sys, "_MEIPASS", app_dir))
    for base in (app_dir, meipass, Path.cwd()):
        p = base / BUNDLE_ZIP_NAME
        if p.is_file():
            return p
    return None


def portable_exe() -> Path | None:
    """已解压的 deskflow.exe（兼容压缩包内多一层目录）。"""
    d = portable_dir()
    if not d.is_dir():
        return None
    candidates = [d / "deskflow.exe"]
    try:
        candidates += [p / "deskflow.exe" for p in d.iterdir() if p.is_dir()]
    except OSError:
        pass
    for p in candidates:
        if p.is_file():
            return p
    return None


def installed_exe() -> Path | None:
    """系统已安装的 Deskflow。"""
    candidates = [
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Deskflow" / "deskflow.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Deskflow" / "deskflow.exe",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def extract_portable() -> Path | None:
    """把内置便携包解压到 %APPDATA%\\Airflow\\deskflow（已存在则直接返回）。"""
    exe = portable_exe()
    if exe is not None:
        return exe
    zip_path = find_bundle_zip()
    if zip_path is None:
        return None
    target = portable_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(target)
    except (OSError, zipfile.BadZipFile):
        return None
    return portable_exe()


def resolve_deskflow(configured: str = "") -> tuple[Path | None, str]:
    """返回 (可执行文件, 来源说明)。优先级：设置路径 > 系统安装 > 内置便携包。"""
    if configured:
        p = Path(configured)
        if p.is_file():
            return p, "设置指定"
    p = installed_exe()
    if p is not None:
        return p, "系统已安装"
    p = extract_portable()
    if p is not None:
        return p, "内置便携版"
    return None, "未找到"

# ================= Mac 客户端一键脚本 =================
MAC_TEMPLATE_NAME = "airflow-mac-client.command"
PC_IP_PLACEHOLDER = "__AIRFLOW_PC_IP__"
# 只替换赋值行，保留脚本里的占位符判断（否则判断行也会被替换，导致永远提示输入）
PC_IP_ASSIGN = 'PC_IP="' + PC_IP_PLACEHOLDER + '"'
PC_HOST_PLACEHOLDER = "__AIRFLOW_PC_HOST__"
PC_HOST_ASSIGN = 'PC_HOST="' + PC_HOST_PLACEHOLDER + '"'


def _fill_pc_ip(text: str, ip: str | None = None) -> str:
    """填入 IP 和 mDNS 主机名（换 IP 后仍可解析）。"""
    ip = local_ip() if ip is None else ip
    if not ip:
        return text
    out = text.replace(PC_IP_ASSIGN, 'PC_IP="' + ip + '"')
    try:
        import socket
        host = socket.gethostname().split(".")[0] + ".local"
    except OSError:
        host = ""
    if host:
        out = out.replace(PC_HOST_ASSIGN, 'PC_HOST="' + host + '"')
    return out


def mac_asset_text(filename: str) -> str | None:
    """读取 mac/ 目录下的模板文件。"""
    app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    meipass = Path(getattr(sys, "_MEIPASS", app_dir))
    for base in (app_dir, meipass, Path.cwd()):
        p = base / "mac" / filename
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8")
            except OSError:
                return None
    return None


def mac_template_path() -> Path | None:
    app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    meipass = Path(getattr(sys, "_MEIPASS", app_dir))
    for base in (app_dir, meipass, Path.cwd()):
        p = base / "mac" / MAC_TEMPLATE_NAME
        if p.is_file():
            return p
    return None


def mac_client_text() -> str | None:
    """返回已填入本机 IP 的 Mac 客户端脚本内容。"""
    tpl = mac_template_path()
    if tpl is None:
        return None
    ip = local_ip()
    if not ip:
        return None
    try:
        text = tpl.read_text(encoding="utf-8")
    except OSError:
        return None
    return _fill_pc_ip(text, ip)


MAC_INSTALL_NAME = "install.sh"


def mac_install_text() -> str | None:
    """返回已填入本机 IP 的终端安装脚本（mac/install.sh）。"""
    app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    meipass = Path(getattr(sys, "_MEIPASS", app_dir))
    tpl = None
    for base in (app_dir, meipass, Path.cwd()):
        p = base / "mac" / MAC_INSTALL_NAME
        if p.is_file():
            tpl = p
            break
    if tpl is None:
        return None
    try:
        text = tpl.read_text(encoding="utf-8")
    except OSError:
        return None
    ip = local_ip()
    if not ip:
        return None
    return _fill_pc_ip(text, ip)


def generate_mac_client(target: Path) -> tuple[bool, str]:
    """把模板里的 PC IP 替换成本机当前 IP，写到 target。"""
    tpl = mac_template_path()
    if tpl is None:
        return False, "未找到 Mac 客户端模板（安装包不完整）"
    ip = local_ip()
    if not ip:
        return False, "无法获取本机局域网 IP，请检查网络连接"
    try:
        text = tpl.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"读取模板失败：{exc}"
    text = _fill_pc_ip(text)
    try:
        target.write_text(text, encoding="utf-8", newline="\n")
    except OSError as exc:
        return False, f"写入失败：{exc}"
    return True, str(target)