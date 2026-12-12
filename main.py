# -*- coding: utf-8 -*-
"""Airflow —— Windows AirPlay 镜像接收器（iPad 投屏接收端）。

核心机制：
  * 启动时在后台拉起开源 uxplay.exe（子进程），接收 iPad 的 AirPlay 镜像；
  * 默认把 uxplay 的视频窗口内嵌进本程序自己的窗口（全屏或窗口模式）；
  * 按 F1 打开设置面板（视频尺寸/画质/帧率、全屏/窗口、设备名、开机自启等）；
  * 按 ESC / Q（全局热键，任何窗口聚焦时都有效）立即安全终止 uxplay 并退出；
  * 捕获窗口关闭事件（Alt+F4），退出时保证 uxplay 进程被清理干净。

设置保存在 %APPDATA%\\Airflow\\config.json；环境变量可临时覆盖。

用法：
  python main.py                 # 内嵌模式（默认）
  python main.py --standalone    # uxplay 自带全屏窗口（等价于 uxplay -fs ...）
  python main.py --no-uxplay     # 不启动 uxplay（仅测试窗口/热键）
  python main.py --smoke 6       # 6 秒后自动退出（自动化测试用）
  python main.py --screenshot a.png  # 启动约 2 秒后保存整屏截图（调试用）
"""

from __future__ import annotations

import atexit
import ctypes
import os
import plistlib
import re
import shlex
import subprocess
import shutil
import sys
import tempfile
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PyQt6.QtGui import QGuiApplication, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QMenu, QPushButton,
    QSystemTrayIcon, QVBoxLayout, QWidget,
)

from airflow_link import AirflowLinkServer
from config import APP_NAME, Settings, load_settings, save_settings, set_autostart
from kvm import extract_portable, portable_dir, resolve_deskflow
from lanshare import LanShare
from link_protocol import normalize_point
from netutil import is_lan_ipv4, local_ip
from settings_dialog import SettingsDialog

APP_VERSION = "2.11.0"
LOG_FILE = Path(tempfile.gettempdir()) / "Airflow.log"
_MAX_LOG_BYTES = 2 * 1024 * 1024

VK_F1 = 0x70
VK_F2 = 0x71
VK_F3 = 0x72
VK_F4 = 0x73
VK_F5 = 0x74
VK_TAB = 0x09
VK_LEFT = 0x25
VK_RIGHT = 0x27
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_RWIN = 0x5C
IDC_ARROW = 32512
SPI_SETCURSORS = 0x0057


def log(msg: str) -> None:
    r"""极简日志，便于排查（%TEMP%\Airflow.log，超过 2MB 自动轮转）。"""
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > _MAX_LOG_BYTES:
            os.replace(LOG_FILE, LOG_FILE.with_suffix(".log.old"))
    except OSError:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")
    except OSError:
        pass


FIREWALL_RULE = "Airflow uxplay"
FIREWALL_LINK_RULE = "Airflow Link"


def runtime_dir() -> Path:
    """固定运行目录（LOCALAPPDATA/Airflow），避免每次运行都换临时路径。"""
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME
    return base


def ensure_uxplay_runtime() -> Path | None:
    """把内置 uxplay 复制到固定目录（每个版本只做一次）。

    这样 uxplay.exe 路径永远不变，防火墙放行规则一次添加后长期有效；
    也避免每次运行新临时目录导致规则越积越多、误点取消生成 Block 规则。
    """
    stable = runtime_dir() / "uxplay"
    exe = stable / "uxplay.exe"
    marker = stable / ".bundle-version"
    meipass = Path(getattr(sys, "_MEIPASS", ""))
    src = meipass / "uxplay" if meipass else None
    if src is not None and src.is_dir():
        try:
            fresh = (exe.is_file() and marker.is_file()
                     and marker.read_text(encoding="utf-8", errors="ignore").strip() == APP_VERSION)
        except OSError:
            fresh = False
        if not fresh:
            log(f"runtime: 复制 uxplay 到固定目录 {stable}")
            try:
                stable.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src, stable, dirs_exist_ok=True)
                marker.write_text(APP_VERSION, encoding="utf-8")
                log("runtime: 复制完成")
            except (OSError, shutil.Error) as exc:
                # 常见原因：旧 uxplay 进程占用了文件；直接沿用现有副本即可
                log(f"runtime: 复制失败（{exc}），继续使用现有文件")
    return exe if exe.is_file() else None


def kill_orphan_uxplay() -> None:
    """清理没有 Airflow 托管的残留 uxplay（上次异常退出留下的）。"""
    try:
        res = subprocess.run(["taskkill", "/IM", "uxplay.exe", "/F"],
                             capture_output=True, text=True, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
            k = key.strip()
            v = val.strip()
            if k in ("enabled", "已启用") and v in ("no", "否"):
                return False
    return True


def _firewall_rule_ok(exe: Path) -> bool:
    """检查放行规则是否已存在且指向当前 exe。"""
    try:
        res = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             f"name={FIREWALL_RULE}", "verbose"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if res.returncode != 0:
        return False
    return _parse_firewall_rule_ok(res.stdout or "", str(exe))


def ensure_firewall_rule(exe: Path) -> None:
    """确保 uxplay 的入站放行规则存在（只需一次管理员确认）。"""
    if _firewall_rule_ok(exe):
        return
    log("firewall: 添加 uxplay 放行规则（如弹出 UAC 请点“是”）")
    args = (f'/c netsh advfirewall firewall delete rule name="{FIREWALL_RULE}" >nul 2>&1 & '
            f'netsh advfirewall firewall add rule name="{FIREWALL_RULE}" dir=in action=allow '
            f'program="{exe}" enable=yes profile=any')
    try:
        shell32.ShellExecuteW(None, "runas", "cmd.exe", args, None, 0)
    except OSError as exc:
        log(f"firewall: 调用失败 {exc}")


def ensure_link_firewall_rule(exe: Path) -> None:
    """确保 Airflow.exe 的伴侣/局域网分享入站规则存在（仅打包版，只需一次 UAC）。"""
    try:
        res = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             f"name={FIREWALL_LINK_RULE}", "verbose"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and _parse_firewall_rule_ok(res.stdout or "", str(exe)):
            return
    except (OSError, subprocess.SubprocessError):
        return
    log("firewall: 添加 Airflow Link 放行规则（如弹出 UAC 请点“是”）")
    args = (f'/c netsh advfirewall firewall delete rule name="{FIREWALL_LINK_RULE}" >nul 2>&1 & '
            f'netsh advfirewall firewall add rule name="{FIREWALL_LINK_RULE}" dir=in action=allow '
            f'program="{exe}" enable=yes profile=any')
    try:
        shell32.ShellExecuteW(None, "runas", "cmd.exe", args, None, 0)
    except OSError as exc:
        log(f"firewall: Airflow Link 调用失败 {exc}")


def _bonjour_state() -> str:
    """查询 Bonjour Service 状态：MISSING | RUNNING | STOP_PENDING | START_PENDING | STOPPED | UNKNOWN。"""
    try:
        res = subprocess.run(
            ["sc", "query", "Bonjour Service"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN"
    if res.returncode != 0:
        return "MISSING"
    out = (res.stdout or "").upper()
    for state in ("STOP_PENDING", "START_PENDING", "RUNNING", "STOPPED"):
        if state in out:
            return state
    return "UNKNOWN"


def _wait_bonjour_running(timeout: float = 12.0) -> bool:
    """轮询等待 Bonjour Service 进入 RUNNING 状态。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _bonjour_state() == "RUNNING":
            return True
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
        time.sleep(0.4)
    return _bonjour_state() == "RUNNING"


def restart_bonjour() -> bool:
    """重启 Bonjour 服务（需管理员），清除 IP 变化后残留的 mDNS 注册并等待就绪。"""
    log("bonjour: 重启服务以刷新 mDNS 注册")
    try:
        rc = shell32.ShellExecuteW(
            None, "runas", "cmd.exe",
            '/c net stop "Bonjour Service" /y & taskkill /IM mDNSResponder.exe /F >nul 2>&1 & net start "Bonjour Service"',
            None, 0,
        )
        if not rc or int(rc) <= 32:
            log(f"bonjour: 重启授权失败 rc={rc}")
            return False
    except OSError as exc:
        log(f"bonjour: 重启失败 {exc}")
        return False
    ok = _wait_bonjour_running(15.0)
    log(f"bonjour: 重启后状态={_bonjour_state()} (ok={ok})")
    return ok


def ensure_bonjour_running() -> bool:
    """Bonjour 服务若存在但未运行，尝试启动并等待其进入 RUNNING。"""
    state = _bonjour_state()
    if state == "RUNNING":
        return True
    if state == "MISSING":
        return False  # 未安装，交给 Bonjour 自动安装流程
    if state in ("START_PENDING", "STOP_PENDING"):
        log(f"bonjour: 当前状态 {state}，等待过渡完成")
        if _wait_bonjour_running(6.0):
            return True
        state = _bonjour_state()
    log(f"bonjour: 服务未运行（{state}），尝试启动")
    if state == "STOP_PENDING":
        try:
            rc = shell32.ShellExecuteW(
                None, "runas", "cmd.exe",
                '/c taskkill /IM mDNSResponder.exe /F >nul 2>&1 & sc start "Bonjour Service"',
                None, 0,
            )
            if rc and int(rc) > 32:
                return _wait_bonjour_running(10.0)
        except OSError as exc:
            log(f"bonjour: 强启失败 {exc}")
        return False
    try:
        subprocess.run(
            ["sc", "start", "Bonjour Service"], capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        pass
    if _wait_bonjour_running(4.0):
        return True
    try:
        rc = shell32.ShellExecuteW(
            None, "runas", "cmd.exe", '/c sc start "Bonjour Service"', None, 0,
        )
        if rc and int(rc) > 32:
            return _wait_bonjour_running(10.0)
    except OSError as exc:
        log(f"bonjour: 提权启动失败 {exc}")
    return _bonjour_state() == "RUNNING"


def resolve_uxplay() -> Path | None:
    """按优先级查找 uxplay.exe（打包版：外部 uxplay\\ 子目录优先于内置副本）。"""
    env = os.environ.get("UXPLAY_EXE")
    if env and Path(env).is_file():
        return Path(env)
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        meipass = Path(getattr(sys, "_MEIPASS", app_dir))
        candidates = [app_dir, app_dir / "uxplay", runtime_dir() / "uxplay",
                      meipass / "uxplay", Path.cwd()]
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
    """Windows 的 GStreamer 版 uxplay 需要指定插件/扫描器路径。

    若 uxplay.exe 旁边带有 bin/、lib/gstreamer-1.0/ 等目录（常见的
    预编译包布局），就自动补全这些环境变量，否则原样继承系统环境。
    """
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
    return env


# ================= 禁止自动熄屏 / 休眠 =================
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def set_prevent_sleep(enabled: bool) -> bool:
    """开启/关闭“禁止自动熄屏与系统休眠”。

    必须在程序的存活线程（Qt 主线程）上调用：请求随该线程结束自动释放。
    """
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if enabled else 0)
    ok = bool(kernel32.SetThreadExecutionState(flags))
    log(f"prevent sleep: {enabled} (ok={ok})")
    return ok


# ================= Apple Bonjour 自动安装 =================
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


def install_bonjour() -> bool:
    """自动安装 Apple Bonjour（申请管理员权限，静默安装并等待完成）。"""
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
        QApplication.processEvents()
        time.sleep(0.5)
    log("bonjour: install timeout")
    return bonjour_installed()


# ================= Win32 辅助 =================
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

# 熄屏/休眠抑制（见 set_prevent_sleep）
kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint]
kernel32.SetThreadExecutionState.restype = ctypes.c_uint

GWL_STYLE = -16
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
WM_CLOSE = 0x0010

_EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_enum_callbacks: list = []  # 保持回调引用，防止被 GC

# ---- Win32 函数签名声明：防止 64 位句柄/指针被 ctypes 截断为 32 位 ----
user32.EnumWindows.argtypes = [_EnumWindowsProc, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
user32.SetParent.restype = wintypes.HWND
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
shell32.ShellExecuteW.restype = ctypes.c_void_p
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SetCursor.argtypes = [ctypes.c_void_p]
user32.SetCursor.restype = ctypes.c_void_p
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = ctypes.c_void_p
user32.CreateCursor.argtypes = [
    wintypes.HINSTANCE, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_void_p, ctypes.c_void_p,
]
user32.CreateCursor.restype = ctypes.c_void_p
user32.CopyIcon.argtypes = [ctypes.c_void_p]
user32.CopyIcon.restype = ctypes.c_void_p
user32.DestroyCursor.argtypes = [ctypes.c_void_p]
user32.DestroyCursor.restype = wintypes.BOOL
user32.SetSystemCursor.argtypes = [ctypes.c_void_p, wintypes.DWORD]
user32.SetSystemCursor.restype = wintypes.BOOL
user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT,
]
user32.SystemParametersInfoW.restype = wintypes.BOOL
if hasattr(user32, "GetWindowLongPtrW"):
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
else:
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetWindowLongW.restype = ctypes.c_long


_ARROW_CURSOR = user32.LoadCursorW(None, IDC_ARROW)

_SYSTEM_CURSOR_IDS = (
    32512,  # OCR_NORMAL
    32513,  # OCR_IBEAM
    32514,  # OCR_WAIT
    32515,  # OCR_CROSS
    32516,  # OCR_UP
    32642,  # OCR_SIZENWSE
    32643,  # OCR_SIZENESW
    32644,  # OCR_SIZEWE
    32645,  # OCR_SIZENS
    32646,  # OCR_SIZEALL
    32648,  # OCR_NO
    32649,  # OCR_HAND
    32650,  # OCR_APPSTARTING
)


class _SystemCursorHider:
    """接管 Mac 期间用 1x1 透明光标替换系统光标，彻底避免双光标冲突；退出/失焦立即恢复。"""

    def __init__(self) -> None:
        self._hidden = False

    def hide(self) -> None:
        if self._hidden:
            return
        and_mask = (ctypes.c_ubyte * 1)(0xFF)
        xor_mask = (ctypes.c_ubyte * 1)(0x00)
        blank = user32.CreateCursor(None, 0, 0, 1, 1, and_mask, xor_mask)
        if not blank:
            return
        try:
            for cid in _SYSTEM_CURSOR_IDS:
                copy = user32.CopyIcon(blank)
                if copy:
                    user32.SetSystemCursor(copy, cid)
            self._hidden = True
        finally:
            user32.DestroyCursor(blank)

    def restore(self) -> None:
        if not self._hidden:
            return
        user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0)
        self._hidden = False


_CURSOR_HIDER = _SystemCursorHider()
atexit.register(_CURSOR_HIDER.restore)


def find_windows_of_pid(pid: int) -> list[int]:
    """返回指定进程拥有的可见顶层窗口 HWND 列表。"""
    if not pid:
        return []
    found: list[int] = []

    @_EnumWindowsProc
    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid:
            found.append(hwnd)
        return True

    _enum_callbacks.append(cb)
    try:
        user32.EnumWindows(cb, 0)
    finally:
        _enum_callbacks.remove(cb)
    return found


def get_window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    n = user32.GetClassNameW(hwnd, buf, 256)
    return buf.value if n else ""


def _get_style(hwnd: int) -> int:
    if hasattr(user32, "GetWindowLongPtrW"):
        return user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
    return user32.GetWindowLongW(hwnd, GWL_STYLE)


def _set_style(hwnd: int, style: int) -> None:
    if hasattr(user32, "SetWindowLongPtrW"):
        user32.SetWindowLongPtrW(hwnd, GWL_STYLE, style)
    else:
        user32.SetWindowLongW(hwnd, GWL_STYLE, style)


def embed_sdl_window(child_hwnd: int, parent_hwnd: int) -> None:
    """把 uxplay（SDL/GStreamer）的视频窗口重新挂到本程序窗口下并铺满。"""
    style = _get_style(child_hwnd)
    style = (style & ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME)) | WS_CHILD | WS_VISIBLE
    _set_style(child_hwnd, style)
    user32.SetParent(child_hwnd, parent_hwnd)
    rect = wintypes.RECT()
    user32.GetClientRect(parent_hwnd, ctypes.byref(rect))
    user32.SetWindowPos(child_hwnd, 0, 0, 0, rect.right, rect.bottom,
                        SWP_NOZORDER | SWP_NOACTIVATE)
    user32.ShowWindow(child_hwnd, 5)  # SW_SHOW


# ================= 全局键盘 / 鼠标钩子 =================
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E
VK_ESCAPE = 0x1B
VK_Q = 0x51


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),  # ULONG_PTR
    ]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_LowLevelHookProc = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t
)

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _LowLevelHookProc,
                                     wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, wintypes.DWORD]
kernel32.SetPriorityClass.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.GetLastError.argtypes = []
kernel32.GetLastError.restype = wintypes.DWORD


class GlobalHotkeyHook:
    """低层键盘钩子：Airflow 热键与 Mac 控制模式分层快捷键路由。"""

    def __init__(self, target_hwnd: int, dialog_check=None, settings_callback=None,
                 uxplay_pid_fn=None, restart_callback=None, present_callback=None,
                 lan_callback=None, toggle_capture_callback=None,
                 release_capture_callback=None, capture_active_fn=None,
                 key_forward_callback=None, alt_tab_mode_fn=None):
        self._target_hwnd = target_hwnd
        self._dialog_check = dialog_check or (lambda: False)
        self._settings_callback = settings_callback
        self._uxplay_pid_fn = uxplay_pid_fn or (lambda: 0)
        self._restart_callback = restart_callback
        self._present_callback = present_callback
        self._lan_callback = lan_callback
        self._toggle_capture_callback = toggle_capture_callback
        self._release_capture_callback = release_capture_callback
        self._capture_active_fn = capture_active_fn or (lambda: False)
        self._key_forward_callback = key_forward_callback
        self._alt_tab_mode_fn = alt_tab_mode_fn or (lambda: "windows")
        self._mac_alt_tab_active = False
        self._handle = None
        self._proc = _LowLevelHookProc(self._callback)

    def _is_foreground_ours(self) -> bool:
        """仅当前台窗口是本程序或其 uxplay 子进程时才处理热键，
        避免劫持其它应用里的 ESC / Q / F1 按键。"""
        fg = user32.GetForegroundWindow()
        if not fg:
            return False
        if fg == self._target_hwnd:
            return True
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(wpid))
        return wpid.value == self._uxplay_pid_fn()

    @staticmethod
    def _current_mods() -> list[str]:
        mods: list[str] = []
        if user32.GetAsyncKeyState(VK_SHIFT) & 0x8000:
            mods.append("shift")
        if user32.GetAsyncKeyState(VK_CONTROL) & 0x8000:
            mods.append("ctrl")
        if user32.GetAsyncKeyState(VK_MENU) & 0x8000:
            mods.append("alt")
        if (user32.GetAsyncKeyState(VK_LWIN) & 0x8000) or (user32.GetAsyncKeyState(VK_RWIN) & 0x8000):
            mods.append("cmd")
        return mods

    @staticmethod
    def _has_modifier() -> bool:
        """忽略带有 Ctrl / Alt / Win 修饰键的组合键（如 Ctrl+Q、Alt+F4）。"""
        return any(
            user32.GetAsyncKeyState(vk) & 0x8000
            for vk in (VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)
        )

    def _callback(self, n_code, w_param, l_param):
        if n_code == 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP):
            if self._dialog_check():
                return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)
            if self._is_foreground_ours():
                info = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                is_down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
                has_mod = self._has_modifier()

                # Mac 控制模式下：系统级切屏快捷键放行给 Windows，其余按设置路由给 Mac
                if self._capture_active_fn():
                    ctrl_down = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                    alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                    win_down = bool(
                        (user32.GetAsyncKeyState(VK_LWIN) & 0x8000)
                        or (user32.GetAsyncKeyState(VK_RWIN) & 0x8000)
                    )

                    # Ctrl+Win+Left/Right (虚拟桌面) & Win+Tab (任务视图) 永远归 Windows 并释放控制
                    if is_down and win_down and (
                        (ctrl_down and info.vkCode in (VK_LEFT, VK_RIGHT))
                        or info.vkCode == VK_TAB
                    ):
                        self._mac_alt_tab_active = False
                        if self._release_capture_callback:
                            self._release_capture_callback()
                        return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)

                    # Alt+Tab 按用户配置分流：切 Windows 窗口 或 Mac Cmd+Tab
                    if info.vkCode == VK_TAB and (alt_down or self._mac_alt_tab_active):
                        if self._alt_tab_mode_fn() == "mac":
                            if self._key_forward_callback:
                                if is_down and not self._mac_alt_tab_active:
                                    self._mac_alt_tab_active = True
                                    self._key_forward_callback(VK_LMENU, False, [])
                                    self._key_forward_callback(VK_LWIN, True, ["cmd"])
                                mods = ["cmd"]
                                if user32.GetAsyncKeyState(VK_SHIFT) & 0x8000:
                                    mods.append("shift")
                                self._key_forward_callback(VK_TAB, is_down, mods)
                            return 1
                        if is_down:
                            self._mac_alt_tab_active = False
                            if self._release_capture_callback:
                                self._release_capture_callback()
                            return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)

                    if not is_down and info.vkCode in (VK_MENU, VK_LMENU, VK_RMENU) and self._mac_alt_tab_active:
                        self._mac_alt_tab_active = False
                        if self._key_forward_callback:
                            self._key_forward_callback(VK_LWIN, False, [])
                        return 1

                    if is_down and not has_mod and info.vkCode == VK_F4 and self._toggle_capture_callback:
                        self._mac_alt_tab_active = False
                        self._toggle_capture_callback()
                        return 1
                    if is_down and not has_mod and info.vkCode == VK_F1 and self._settings_callback:
                        self._mac_alt_tab_active = False
                        if self._release_capture_callback:
                            self._release_capture_callback()
                        self._settings_callback()
                        return 1
                    if self._key_forward_callback:
                        self._key_forward_callback(int(info.vkCode), is_down, self._current_mods())
                        return 1

                if is_down and not has_mod:
                    if info.vkCode == VK_F1 and self._settings_callback:
                        self._settings_callback()
                        return 1
                    if info.vkCode == VK_F4 and self._toggle_capture_callback:
                        self._toggle_capture_callback()
                        return 1
                    if info.vkCode == VK_F5 and self._restart_callback:
                        self._restart_callback()
                        return 1
                    if info.vkCode == VK_F2 and self._present_callback:
                        self._present_callback()
                        return 1
                    if info.vkCode == VK_F3 and self._lan_callback:
                        self._lan_callback()
                        return 1
                    if info.vkCode in (VK_ESCAPE, VK_Q):
                        user32.PostMessageW(self._target_hwnd, WM_CLOSE, 0, 0)
                        return 1
        return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)

    def install(self) -> bool:
        if self._handle:
            return True
        self._handle = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        ok = bool(self._handle)
        log(f"global hotkey hook installed: {ok}")
        return ok

    def uninstall(self) -> None:
        if self._handle:
            user32.UnhookWindowsHookEx(self._handle)
            self._handle = None


class GlobalMouseHook:
    """低层鼠标钩子：方案 A 相对位移锁定转发 + 点击画面自动接管。"""

    def __init__(self, target_hwnd: int, dialog_check, capture_active_fn,
                 uxplay_pid_fn, video_rect_fn, link_server: AirflowLinkServer,
                 anchor_fn, click_capture_fn, enter_capture_callback):
        self._target_hwnd = target_hwnd
        self._dialog_check = dialog_check
        self._capture_active_fn = capture_active_fn
        self._uxplay_pid_fn = uxplay_pid_fn
        self._video_rect_fn = video_rect_fn
        self._link = link_server
        self._anchor_fn = anchor_fn
        self._click_capture_fn = click_capture_fn
        self._enter_capture_callback = enter_capture_callback
        self._handle = None
        self._proc = _LowLevelHookProc(self._callback)

    def _is_foreground_ours(self) -> bool:
        fg = user32.GetForegroundWindow()
        if not fg:
            return False
        if fg == self._target_hwnd:
            return True
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(wpid))
        return wpid.value == self._uxplay_pid_fn()

    def _callback(self, n_code, w_param, l_param):
        if n_code == 0 and not self._dialog_check() and self._is_foreground_ours():
            info = ctypes.cast(l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
            if (info.flags & 0x01) == 0:  # 忽略注入事件
                if self._capture_active_fn():
                    if w_param == WM_MOUSEMOVE:
                        ax, ay = self._anchor_fn()
                        dx = info.pt.x - ax
                        dy = info.pt.y - ay
                        if dx or dy:
                            self._link.send_mouse_delta(dx, dy)
                        return 1  # 锁定 PC 光标在锚点，绝不撞屏幕边缘
                    if w_param in (WM_LBUTTONDOWN, WM_LBUTTONUP):
                        self._link.send_mouse_button_rel("left", w_param == WM_LBUTTONDOWN)
                        return 1
                    if w_param in (WM_RBUTTONDOWN, WM_RBUTTONUP):
                        self._link.send_mouse_button_rel("right", w_param == WM_RBUTTONDOWN)
                        return 1
                    if w_param in (WM_MBUTTONDOWN, WM_MBUTTONUP):
                        self._link.send_mouse_button_rel("middle", w_param == WM_MBUTTONDOWN)
                        return 1
                    if w_param == WM_MOUSEWHEEL:
                        delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                        self._link.send_mouse_scroll(0, int(delta / 3))
                        return 1
                    if w_param == WM_MOUSEHWHEEL:
                        delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                        self._link.send_mouse_scroll(int(delta / 3), 0)
                        return 1
                elif w_param == WM_LBUTTONDOWN and self._click_capture_fn():
                    origin = wintypes.POINT(0, 0)
                    user32.ClientToScreen(self._target_hwnd, ctypes.byref(origin))
                    cx = info.pt.x - origin.x
                    cy = info.pt.y - origin.y
                    vx, vy, vw, vh = self._video_rect_fn()
                    if normalize_point(cx, cy, vx, vy, vw, vh) is not None:
                        self._enter_capture_callback()
                        return 1
        return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)

    def install(self) -> bool:
        if self._handle:
            return True
        self._handle = user32.SetWindowsHookExW(
            WH_MOUSE_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        ok = bool(self._handle)
        log(f"global mouse hook installed: {ok}")
        return ok

    def uninstall(self) -> None:
        if self._handle:
            user32.UnhookWindowsHookEx(self._handle)
            self._handle = None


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
        "connected": False,
        "disconnected": False,
        "dnssd_failed": False,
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
        and not evt["connected"]
        and not evt["disconnected"]
        and not evt["dnssd_failed"]
    ):
        evt["is_fps_only"] = True
    return evt


# ================= 快速选择窗口 =================
class QuickChooser(QDialog):
    """客户端连接时的快速呈现方式选择窗口（可点击、可键盘操作、自动消失）。"""

    def __init__(self, on_choose):
        super().__init__(
            None,
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setObjectName("quickChooser")
        self.setModal(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._on_choose = on_choose
        self.setStyleSheet(
            "QDialog#quickChooser { background:#26262a; border:1px solid #3d3d44; }"
            "QPushButton { background:#3d5afe; border:none; border-radius:6px;"
            " padding:8px 18px; color:white; font-size:13px; min-width:100px; }"
            "QPushButton:hover { background:#5668ff; }"
            "QPushButton:pressed { background:#2f47d6; }"
            "QLabel#quickTitle { color:#e8e8e8; font-size:13px; }"
            "QLabel#quickHint { color:#9a9a9a; font-size:12px; }"
            "QCheckBox { color:#bbb; font-size:12px; }"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        self._title = QLabel("客户端已连接")
        self._title.setObjectName("quickTitle")
        root.addWidget(self._title)
        self._hint = QLabel("")
        self._hint.setObjectName("quickHint")
        self._hint.setWordWrap(True)
        root.addWidget(self._hint)
        row = QHBoxLayout()
        b1 = QPushButton("全屏镜像")
        b2 = QPushButton("等比缩放")
        b3 = QPushButton("扩展屏 (1:1)")
        b1.clicked.connect(lambda: self._choose("fullscreen"))
        b2.clicked.connect(lambda: self._choose("fit"))
        b3.clicked.connect(lambda: self._choose("native"))
        row.addWidget(b1)
        row.addWidget(b2)
        row.addWidget(b3)
        root.addLayout(row)
        self._remember = QCheckBox("记住为该客户端类型的默认")
        root.addWidget(self._remember)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(30000)
        self._hide_timer.timeout.connect(self.hide)

    def ask(self, text: str, hint: str, screen) -> None:
        self._title.setText(text)
        self._hint.setText(hint)
        self.adjustSize()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.left() + 16, geo.top() + 16)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._hide_timer.start()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_1:
            self._choose("fullscreen")
            event.accept()
            return
        if key == Qt.Key.Key_2:
            self._choose("fit")
            event.accept()
            return
        if key == Qt.Key.Key_3:
            self._choose("native")
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # 回车 = 保持当前预设（不改变画面）
            self.hide()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def _choose(self, mode: str) -> None:
        self.hide()
        self._on_choose(mode, self._remember.isChecked())


# ================= 状态角标 =================
class StatusOverlay(QWidget):
    """投屏状态角标：独立置顶小窗，浮在视频上方，不抢焦点、鼠标可穿透。"""

    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._label = QLabel(self)
        self._label.setStyleSheet(
            "background:rgba(0,0,0,170); color:#e8e8e8; border-radius:8px;"
            " padding:6px 12px; font-family:'Microsoft YaHei'; font-size:13px;"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._label)

    def set_text(self, text: str) -> None:
        if text != self._label.text():
            self._label.setText(text)
            self.adjustSize()

    def place(self, screen) -> None:
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        self.move(geo.right() - self.width() - 16, geo.top() + 16)


# ================= 主窗口 =================
class ReceiverWindow(QWidget):
    def __init__(self, settings: Settings, no_uxplay: bool = False,
                 smoke_seconds: int | None = None, screenshot: str | None = None):
        super().__init__()
        self._settings = settings
        self._no_uxplay = no_uxplay
        self._smoke_seconds = smoke_seconds
        self._screenshot = screenshot
        self._shutting_down = False
        self._restarting = False
        self._dialog_open = False
        self._child_hwnd: int = 0
        self._proc: QProcess | None = None
        self._hook: GlobalHotkeyHook | None = None
        self._mouse_hook: GlobalMouseHook | None = None
        self._restart_requested = False
        self._connected = False
        self._connected_at: datetime | None = None
        self._client_type = "other"
        self._stream_size: tuple[int, int] | None = None
        self._live_fps: float | None = None
        self._live_rtt_ms: int | None = None
        self._plist_buf: str = ""
        self._last_fps_log = 0.0
        self._active_present = "fullscreen"
        self._present_requested = False
        self._lan_requested = False
        self._toggle_capture_requested = False
        self._enter_capture_requested = False
        self._release_capture_requested = False
        self._mac_input_active = False
        self._capture_anchor = (0, 0)
        self._link_rtt_ms: float | None = None
        self._last_remote_clip = ""
        self._toast_text = ""
        self._toast_until = 0.0
        self._chooser = None
        self._kvm_proc: QProcess | None = None
        self._lan = LanShare()
        self._link = AirflowLinkServer(self, log_fn=log)
        self._link.connected_changed.connect(self._on_link_connected_changed)
        self._link.clipboard_received.connect(self._on_remote_clipboard_received)
        self._link.rtt_updated.connect(self._on_link_rtt_updated)
        self._bonjour_ok = True
        self._tray: QSystemTrayIcon | None = None
        self._cursor_hidden = False
        self._last_cursor: tuple[int, int] | None = None
        self._cursor_idle_since = time.monotonic()

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.setStyleSheet("background-color: #000000;")
        self.setWindowIcon(self._load_app_icon())

        self._status = QLabel(self)
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.setStyleSheet(
            "color:#c9c9c9; font-size:22px; font-family:'Microsoft YaHei';"
            " background:transparent;"
        )
        self._lan_label = QLabel(self)
        self._lan_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lan_label.setStyleSheet(
            "color:#7dd3fc; font-size:18px; font-family:'Microsoft YaHei';")
        self._lan_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self._lan_label.hide()

        self._lan_btn = QPushButton("复制下载链接（F3）", self)
        self._lan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lan_btn.setFixedWidth(240)
        self._lan_btn.setStyleSheet(
            "QPushButton{color:#fff;background:#3d5afe;border:none;"
            "border-radius:8px;padding:8px 18px;font-size:15px;}"
            "QPushButton:hover{background:#5668ff;}")
        self._lan_btn.hide()
        self._lan_btn.clicked.connect(self._copy_lan_link)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addWidget(self._status)
        layout.addSpacing(14)
        layout.addWidget(self._lan_label)
        layout.addWidget(self._lan_btn, alignment=Qt.AlignmentFlag.AlignHCenter)

        # 轮询查找并内嵌 uxplay 的视频窗口（SDL 版启动即建窗；
        # GStreamer 版要等客户端连接后才建窗，所以持续轮询）
        self._embed_timer = QTimer(self)
        self._embed_timer.setInterval(500)
        self._embed_timer.timeout.connect(self._try_embed)

        # 轮询“请求打开设置 / 重启”标志（全局钩子只置标志，不直接操作 Qt）
        self._settings_requested = False
        self._settings_timer = QTimer(self)
        self._settings_timer.setInterval(200)
        self._settings_timer.timeout.connect(self._check_settings_request)

        # 投屏状态角标
        self._overlay = StatusOverlay()
        self._overlay_timer = QTimer(self)
        self._overlay_timer.setInterval(1000)
        self._overlay_timer.timeout.connect(self._update_overlay)

        # 闲置隐藏鼠标指针
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(200)
        self._cursor_timer.timeout.connect(self._tick_cursor)

    # ---------- 启动 ----------
    def start(self) -> None:
        _ = self.winId()  # 先确保原生窗口句柄存在（热键、内嵌都要用）
        self._apply_display_mode()
        if self._screenshot:
            QTimer.singleShot(2000, lambda: self._save_screenshot(self._screenshot))
        if self._smoke_seconds:
            QTimer.singleShot(self._smoke_seconds * 1000,
                              lambda: self.shutdown("smoke test timeout"))

        self._settings_timer.start()
        self._setup_tray()
        self._overlay_timer.start()
        self._cursor_timer.start()
        if not self._no_uxplay:
            self._ensure_bonjour()
            self._prepare_runtime()
        self._ensure_link_server()
        self._ensure_lan_share()
        self._update_lan_ui()
        clip = QApplication.clipboard()
        if clip is not None:
            clip.dataChanged.connect(self._on_local_clipboard_changed)
        if self._no_uxplay:
            self._status.setText("测试模式：已跳过 uxplay 启动\n\n按 ESC 或 Q 退出")
            return
        self._launch_uxplay()
        self._start_kvm()

    def _target_screen(self):
        """按设置返回全屏使用的显示器（越界时回退主显示器）。"""
        screens = QGuiApplication.screens()
        if not screens:
            return None
        idx = self._settings.monitor_index
        return screens[idx] if 0 <= idx < len(screens) else screens[0]

    def _apply_display_mode(self) -> None:
        """按设置应用全屏/窗口、置顶与显示器（首次启动与设置变更时调用）。"""
        s = self._settings
        fullscreen = s.display_mode == "fullscreen"
        flags = (Qt.WindowType.WindowStaysOnTopHint
                 if (fullscreen or s.always_on_top) else Qt.WindowType(0))
        if fullscreen:
            flags |= Qt.WindowType.FramelessWindowHint
        self.setWindowFlags(flags)
        screen = self._target_screen()
        if fullscreen:
            if screen is not None:
                self.setGeometry(screen.geometry())
            self.showFullScreen()
        else:
            self.showNormal()
            if s.remember_window:
                self.setGeometry(*s.window_rect)
            else:
                self.resize(1280, 720)
        log(f"display mode: {s.display_mode} always_on_top={s.always_on_top} "
            f"monitor={s.monitor_index}")

    # ---------- uxplay 生命周期 ----------
    def _current_args(self) -> list[str]:
        raw = os.environ.get("UXPLAY_ARGS")
        if raw:
            return shlex.split(raw)  # 完全自定义（调试用）
        return self._settings.uxplay_args()

    @staticmethod
    def _boost_priority(proc: QProcess) -> None:
        """把 uxplay 提到高优先级，减少系统繁忙时的掉帧。"""
        try:
            pid = int(proc.processId())
            if not pid:
                return
            handle = kernel32.OpenProcess(0x0200, False, pid)  # PROCESS_SET_INFORMATION
            if not handle:
                return
            try:
                kernel32.SetPriorityClass(handle, 0x00000080)  # HIGH_PRIORITY_CLASS
            finally:
                kernel32.CloseHandle(handle)
            log("uxplay: 已提升进程优先级")
        except OSError:
            pass

    # ---------- Bonjour / 键盘共享 ----------
    def _prepare_runtime(self) -> None:
        """启动前加固：固定运行目录、防火墙放行、Bonjour 守护、IP 变化检测。"""
        kill_orphan_uxplay()  # 先清掉上次崩溃残留的 uxplay，避免文件被占用/窗口乱弹
        exe = ensure_uxplay_runtime()
        if exe is not None:
            ensure_firewall_rule(exe)
        self._bonjour_ok = ensure_bonjour_running()
        ip = local_ip(refresh=True)
        if ip:
            old = self._settings.last_ip
            if old and is_lan_ipv4(old) and old != ip:
                log(f"network: IP 变化 {old} -> {ip}")
                self._bonjour_ok = restart_bonjour()
                self._status.setText(
                    f"本机 IP 已变化：{old} → {ip}\n\n"
                    f"Mac 如果搜不到本机，请按 F5 重启投屏服务")
            self._settings.last_ip = ip
            save_settings(self._settings)

    def _ensure_bonjour(self) -> None:
        """确保 Apple Bonjour 可用（缺失时自动安装）。"""
        self._bonjour_ok = bonjour_installed()
        if self._bonjour_ok:
            log("bonjour: installed")
            return
        log("bonjour: not installed, auto-installing")
        self._status.setText(
            "首次运行：正在自动安装 Apple Bonjour…\n"
            "如弹出「用户账户控制」，请点击「是」。\n"
            "安装完成后会自动继续，无需操作。")
        QApplication.processEvents()
        self._bonjour_ok = install_bonjour()
        log(f"bonjour: auto-install ok={self._bonjour_ok}")

    def _ensure_lan_share(self) -> None:
        """局域网分享在「Mac 伴侣/键盘共享 + 局域网分享」开启时提供。"""
        want = (self._settings.link_enabled or self._settings.kvm_enabled) and self._settings.lan_share
        if not want:
            if self._lan.running:
                self._lan.stop()
                log("lan share stopped (link/kvm/lan disabled)")
            return
        ok, msg = self._lan.start(
            link_port=self._settings.link_port,
            link_token=self._settings.link_token,
        )
        log(f"lan share: {msg if ok else 'failed: ' + msg}")

    def _ensure_link_server(self) -> None:
        if self._no_uxplay or not self._settings.link_enabled:
            if self._link.running:
                self._set_mac_capture(False, "link disabled")
                self._link.stop()
                log("airflow link stopped")
            return
        if not self._link.running:
            ok, msg = self._link.start(self._settings.link_port, self._settings.link_token)
            log(f"airflow link: {msg if ok else 'failed: ' + msg}")
            if ok and getattr(sys, "frozen", False):
                ensure_link_firewall_rule(Path(sys.executable).resolve())

    def _link_status_text(self) -> str:
        if not self._settings.link_enabled:
            return "Mac 伴侣服务已关闭"
        if self._link.is_connected:
            rtt = f" · {self._link_rtt_ms:.1f}ms" if self._link_rtt_ms is not None else ""
            return f"已连接 {self._link.peer_label}{rtt}（按 F4 接管/释放键鼠）"
        return f"伴侣端口：{self._settings.link_port} · 等待 Mac 伴侣连接（连接后按 F4 接管键鼠）"

    def _on_link_connected_changed(self, connected: bool, peer: str) -> None:
        log(f"airflow link: connected={connected} peer={peer}")
        if not connected:
            self._link_rtt_ms = None
            self._set_mac_capture(False, "link disconnected")
        self._update_overlay()

    def _on_link_rtt_updated(self, rtt_ms: float) -> None:
        self._link_rtt_ms = rtt_ms

    def _on_local_clipboard_changed(self) -> None:
        if not (self._settings.link_enabled and self._settings.link_clipboard and self._link.is_connected):
            return
        clip = QApplication.clipboard()
        if clip is None:
            return
        text = clip.text()
        if not text or text == self._last_remote_clip:
            return
        self._link.send_clipboard(text)

    def _on_remote_clipboard_received(self, text: str) -> None:
        if not (self._settings.link_enabled and self._settings.link_clipboard):
            return
        self._last_remote_clip = text
        clip = QApplication.clipboard()
        if clip is not None and clip.text() != text:
            clip.setText(text)
            log(f"clipboard synced from Mac ({len(text)} chars)")

    def _show_overlay_toast(self, text: str, duration: float = 4.0) -> None:
        self._toast_text = text
        self._toast_until = time.monotonic() + duration
        self._update_overlay()

    def _set_mac_capture(self, active: bool, reason: str = "") -> None:
        if active and not self._link.is_connected:
            active = False
        if self._mac_input_active == active:
            return
        self._mac_input_active = active
        log(f"mac capture: {active} ({reason or 'toggle'})")
        if active:
            rect = wintypes.RECT()
            user32.GetClientRect(int(self.winId()), ctypes.byref(rect))
            pt = wintypes.POINT(max(1, rect.right // 2), max(1, rect.bottom // 2))
            user32.ClientToScreen(int(self.winId()), ctypes.byref(pt))
            self._capture_anchor = (pt.x, pt.y)
            user32.SetCursorPos(pt.x, pt.y)
            _CURSOR_HIDER.hide()
        else:
            _CURSOR_HIDER.restore()

        if reason in ("F4", "click"):
            if active:
                hint = ("F4 / Ctrl+Win+←→"
                        if self._settings.link_alt_tab_mode == "mac"
                        else "F4 / Alt+Tab")
                self._show_overlay_toast(f"Mac 控制已开启（按 {hint} 释放）", 2.5)
            else:
                self._show_overlay_toast("已释放 Mac 控制", 2.0)
        else:
            self._update_overlay()

    def _toggle_mac_capture(self) -> None:
        log(f"F4 toggle capture: connected={self._link.is_connected} active={self._mac_input_active}")
        if not self._link.is_connected:
            self._show_overlay_toast(
                "Mac 伴侣未连接 · 请检查 Mac 顶部 Airflow 图标及「本地网络」权限",
                5.0,
            )
            if not self._connected:
                self._status.setText(
                    "Mac 伴侣尚未连接\n"
                    "请在 Mac 上运行 Airflow Companion（设置 → Mac 控制 可复制安装命令）")
                QTimer.singleShot(4000, self._restore_idle_status)
            return
        self._set_mac_capture(not self._mac_input_active, "F4")

    def _video_rect_in_window(self) -> tuple[int, int, int, int]:
        rect = wintypes.RECT()
        user32.GetClientRect(int(self.winId()), ctypes.byref(rect))
        return self._compute_video_rect(
            rect.right, rect.bottom, self._active_present, self._stream_size
        )

    def _lan_hint(self) -> str:
        if self._lan.running:
            return f"\nMac 客户端下载：{self._lan.url()}"
        return ""

    def _start_kvm(self) -> None:
        """按设置启动 Deskflow（键盘共享）。"""
        if not self._settings.kvm_enabled:
            return
        if (self._kvm_proc is not None
                and self._kvm_proc.state() != QProcess.ProcessState.NotRunning):
            return
        exe, source = resolve_deskflow(self._settings.deskflow_path)
        if exe is None:
            log("kvm: deskflow not found")
            return
        log(f"kvm: starting deskflow ({source}) {exe}")
        self._kvm_proc = QProcess(self)
        self._kvm_proc.setProgram(str(exe))
        self._kvm_proc.setWorkingDirectory(str(exe.parent))
        self._kvm_proc.start()

    def _stop_kvm(self) -> None:
        proc = self._kvm_proc
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            log("kvm: stopping deskflow")
            proc.terminate()
            if not proc.waitForFinished(3000):
                proc.kill()
                proc.waitForFinished(1500)
        self._kvm_proc = None

    def _launch_uxplay(self) -> None:
        exe = resolve_uxplay()
        if exe is None:
            self._status.setText(
                "未找到 uxplay.exe\n请把它放到本程序同目录、uxplay\\ 子目录或 PATH 中"
            )
            QTimer.singleShot(5000, self.shutdown)
            return

        args = self._current_args()
        log(f"launch: {exe} {' '.join(args)}")
        proc = QProcess(self)
        proc.setProgram(str(exe))
        proc.setArguments(args)
        proc.setWorkingDirectory(str(exe.parent))
        gst_env = gstreamer_env(exe)
        if gst_env:
            penv = QProcessEnvironment.systemEnvironment()
            for k, v in gst_env.items():
                penv.insert(k, v)
            proc.setProcessEnvironment(penv)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda p=proc: self._on_uxplay_output(p))
        proc.finished.connect(lambda code, st, p=proc: self._on_uxplay_finished(code, st, p))
        proc.errorOccurred.connect(lambda err, p=proc: self._on_uxplay_error(err, p))
        proc.start()
        QTimer.singleShot(500, lambda p=proc: self._boost_priority(p))
        self._proc = proc
        self._connected = False
        self._connected_at = None
        self._client_type = "other"
        self._stream_size = None
        self._live_fps = None
        self._live_rtt_ms = None
        self._plist_buf = ""
        self._active_present = "fullscreen"
        if self._chooser is not None:
            self._chooser.hide()

        warn = "" if self._bonjour_ok else "\n⚠ Apple Bonjour 未就绪，iPad 可能搜不到本机"
        self._status.setText(
            f"等待 iPad 投屏连接…{warn}\n设备名：{self._settings.device_name}\n"
            f"版本：{APP_VERSION}\n\n"
            f"按 F1 设置 · F4 控 Mac · F5 重启投屏 · 按 ESC 或 Q 退出"
        )
        self._update_lan_ui()
        if self._settings.standalone:
            # uxplay 使用自带全屏窗口，本窗口隐藏，只负责生命周期与全局热键
            QTimer.singleShot(1200, self.hide)
        else:
            self._embed_timer.start()

    def _stop_uxplay(self) -> None:
        """终止 uxplay：先发 WM_CLOSE 优雅退出，超时再强杀。"""
        proc = self._proc
        if proc and proc.state() != QProcess.ProcessState.NotRunning:
            pid = int(proc.processId())
            if pid:
                for hwnd in find_windows_of_pid(pid):
                    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                # 内嵌后视频窗不再是顶层窗口，EnumWindows 找不到，需单独发
                if self._child_hwnd and user32.IsWindow(self._child_hwnd):
                    user32.PostMessageW(self._child_hwnd, WM_CLOSE, 0, 0)
            if not proc.waitForFinished(1200):
                log("uxplay did not exit gracefully, force killing")
                proc.kill()
                proc.waitForFinished(800)
        self._proc = None
        self._child_hwnd = 0

    def restart_uxplay(self, reason: str = "") -> None:
        """设置变更后重启投屏服务。"""
        log(f"restart uxplay: {reason}")
        self._restarting = True
        try:
            self._status.show()
            self._status.setText("正在应用设置…\n正在重启投屏服务…")
            self._stop_uxplay()
            self._launch_uxplay()
        finally:
            self._restarting = False

    # ---------- 设置 ----------
    def open_settings(self) -> None:
        if self._dialog_open:
            return
        self._set_mac_capture(False, "settings")
        self._dialog_open = True
        try:
            dlg = SettingsDialog(
                self._settings, self,
                version=APP_VERSION,
                uxplay_path=str(resolve_uxplay() or ""),
                log_file=str(LOG_FILE),
                lan_url=self._lan.url() if self._lan.running else "",
                is_streaming=self._connected,
                link_status=self._link_status_text(),
            )
            if dlg.exec():
                new = dlg.result_settings()
                old = self._settings
                log(f"settings applied: name={new.device_name} "
                    f"size={new.video_size} quality={new.video_quality} "
                    f"fps={new.fps} display={new.display_mode} "
                    f"top={new.always_on_top} standalone={new.standalone} "
                    f"monitor={new.monitor_index} audio={new.audio_enabled} "
                    f"flip={new.flip_mode} rotate={new.rotate_mode}")
                args_changed = old.uxplay_args() != new.uxplay_args()
                display_changed = (old.display_mode != new.display_mode
                                   or old.always_on_top != new.always_on_top
                                   or old.standalone != new.standalone
                                   or old.monitor_index != new.monitor_index)
                autostart_changed = old.auto_start != new.auto_start
                sleep_changed = old.prevent_sleep != new.prevent_sleep
                tray_changed = old.tray_enabled != new.tray_enabled
                self._settings = new
                save_settings(new)
                if autostart_changed:
                    set_autostart(new.auto_start)
                    log(f"auto start set to {new.auto_start}")
                if sleep_changed:
                    set_prevent_sleep(new.prevent_sleep)
                if tray_changed:
                    if new.tray_enabled:
                        self._setup_tray()
                    elif self._tray is not None:
                        self._tray.hide()
                        self._tray = None
                        log("tray icon removed")
                if old.kvm_enabled != new.kvm_enabled:
                    if new.kvm_enabled:
                        self._start_kvm()
                    else:
                        self._stop_kvm()
                if old.force_ipv4 != new.force_ipv4:
                    import netopt
                    msg = netopt.set_ipv6_enabled(not new.force_ipv4)
                    log(f"ipv6 setting: {msg}")
                if old.link_enabled != new.link_enabled or old.link_port != new.link_port:
                    self._link.stop()
                    self._ensure_link_server()
                if (old.lan_share != new.lan_share or old.kvm_enabled != new.kvm_enabled
                        or old.link_enabled != new.link_enabled):
                    self._ensure_lan_share()
                self._update_lan_ui()
                if not self._connected:
                    self._restore_idle_status()
                self._apply_display_mode()
                self._update_overlay()
                if old.ipad_mode != new.ipad_mode or old.mac_mode != new.mac_mode:
                    self._active_present = self._present_mode_for(self._client_type)
                    self._apply_video_layout()
                if args_changed or display_changed:
                    self.restart_uxplay("settings applied")
        finally:
            self._dialog_open = False

    # ---------- 客户端类型 / 画面呈现 ----------
    def _present_mode_for(self, client_type: str) -> str:
        s = self._settings
        if client_type == "mac":
            return s.mac_mode
        if client_type == "ipad":
            return s.ipad_mode
        return "fullscreen"

    def _on_client_connected(self, model: str) -> None:
        """根据 uxplay 输出的客户端型号（如 iPad15,4 / MacBookPro18,1）判定类型。"""
        m = model.lower()
        if m.startswith("mac"):
            self._client_type = "mac"
        elif m.startswith("ipad"):
            self._client_type = "ipad"
        else:
            self._client_type = "other"
        self._active_present = self._present_mode_for(self._client_type)
        log(f"client type: {self._client_type} ({model}) "
            f"present={self._active_present}")
        self._apply_video_layout()
        if self._settings.ask_on_connect:
            self._show_chooser(model)

    def _show_chooser(self, model: str) -> None:
        if self._chooser is None:
            self._chooser = QuickChooser(self._apply_chooser_choice)
        kind = {"mac": "Mac", "ipad": "iPad"}.get(self._client_type, model)
        self._chooser.ask(
            f"检测到 {kind} 已连接 · 本次如何在 PC 上显示？",
            "镜像/扩展由 Mac 端决定，这里只决定 PC 端怎么呈现画面。\n"
            "点击按钮，或按 1 = 全屏镜像，2 = 等比缩放，3 = 扩展屏 (1:1)，回车 = 保持默认",
            self._target_screen(),
        )

    def _apply_chooser_choice(self, mode: str, remember: bool) -> None:
        self._active_present = mode
        self._apply_video_layout()
        if remember:
            if self._client_type == "mac":
                self._settings.mac_mode = mode
            elif self._client_type == "ipad":
                self._settings.ipad_mode = mode
            save_settings(self._settings)
        log(f"chooser: mode={mode} remember={remember}")

    def set_present(self, mode: str) -> None:
        self._active_present = (mode if mode in ("fullscreen", "fit", "native")
                                else "fullscreen")
        log(f"present -> {self._active_present}")
        self._apply_video_layout()

    def toggle_present(self) -> None:
        order = ("fullscreen", "fit", "native")
        try:
            idx = order.index(self._active_present)
        except ValueError:
            idx = 0
        self.set_present(order[(idx + 1) % len(order)])

    @staticmethod
    def _compute_video_rect(cw: int, ch: int, mode: str,
                            stream: tuple[int, int] | None) -> tuple[int, int, int, int]:
        """计算内嵌视频窗口的 (x, y, w, h)。

        fullscreen：铺满客户区（拉伸）；
        fit：保持来流宽高比，缩放到刚好铺满（可放大，完整显示，可能留黑边）；
        native：按来流分辨率 1:1 居中，超出时等比缩小，不放大。
        """
        if mode in ("fit", "native") and stream and stream[0] > 1 and stream[1] > 1:
            sw, sh = stream
            if mode == "fit":
                scale = min(cw / sw, ch / sh)  # 允许放大，始终完整显示
            else:
                scale = min(cw / sw, ch / sh, 1.0)  # 1:1，不放大
            w = max(1, int(sw * scale))
            h = max(1, int(sh * scale))
            return (cw - w) // 2, (ch - h) // 2, w, h
        return 0, 0, cw, ch

    def _apply_video_layout(self) -> None:
        if not self._child_hwnd:
            return
        rect = wintypes.RECT()
        user32.GetClientRect(int(self.winId()), ctypes.byref(rect))
        x, y, w, h = self._compute_video_rect(
            rect.right, rect.bottom, self._active_present, self._stream_size)
        user32.SetWindowPos(self._child_hwnd, 0, x, y, w, h,
                            SWP_NOZORDER | SWP_NOACTIVATE)

    # ---------- 窗口内嵌 ----------
    def _pick_embed_target(self, hwnds: list[int]) -> int | None:
        """优先选 SDL 视频窗；其次排除 Qt/托盘相关窗口后取第一个。"""
        for h in hwnds:
            cls = get_window_class(h)
            if cls == "SDL_app":
                return h
        for h in hwnds:
            cls = get_window_class(h)
            if cls.lower().startswith(("qt", "uxplay-windows", "gdk")):
                continue
            return h
        return None

    def _try_embed(self) -> None:
        if self._child_hwnd and not user32.IsWindow(self._child_hwnd):
            self._on_client_disconnected()
            return
        proc = self._proc
        if not proc or proc.state() == QProcess.ProcessState.NotRunning:
            return
        pid = int(proc.processId())
        if not pid:
            return
        target = self._pick_embed_target(find_windows_of_pid(pid))
        if not target:
            return  # 窗口还没出现，继续轮询
        if target != self._child_hwnd:
            # 重挂载前记录来流分辨率（使用客户区尺寸，避免把窗口边框算进去）
            rect = wintypes.RECT()
            if user32.GetClientRect(target, ctypes.byref(rect)):
                w, h = rect.right, rect.bottom
                if w > 1 and h > 1:
                    self._stream_size = (w, h)
            embed_sdl_window(target, int(self.winId()))
            self._child_hwnd = target
            log(f"uxplay video window embedded: hwnd={target:#x} "
                f"class={get_window_class(target)} "
                f"stream={self._stream_size} present={self._active_present}")
            self._status.hide()
            self._lan_label.hide()
            self._lan_btn.hide()
            self._apply_video_layout()
        else:
            self._apply_video_layout()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_video_layout()

    # ---------- 按键 / 消息 ----------
    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_F1:
            self.open_settings()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F5:
            self.restart_uxplay("F5 key")
            event.accept()
            return
        if event.key() == Qt.Key.Key_F2:
            self.toggle_present()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F3:
            self._copy_lan_link()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Q):
            self.shutdown("pressed ESC/Q")
            event.accept()
            return
        super().keyPressEvent(event)

    def _check_settings_request(self) -> None:
        if self._release_capture_requested:
            self._release_capture_requested = False
            self._set_mac_capture(False, "release")
        if self._enter_capture_requested:
            self._enter_capture_requested = False
            self._set_mac_capture(True, "click")
            return
        if self._toggle_capture_requested:
            self._toggle_capture_requested = False
            self._toggle_mac_capture()
            return
        if self._lan_requested:
            self._lan_requested = False
            self._copy_lan_link()
            return
        if self._present_requested:
            self._present_requested = False
            self.toggle_present()
            return
        if self._restart_requested:
            self._restart_requested = False
            self.restart_uxplay("F5")
            return
        if self._settings_requested:
            self._settings_requested = False
            self.open_settings()

    def closeEvent(self, event) -> None:
        if self._settings.minimize_to_tray and self._tray is not None:
            self.hide()
            event.ignore()
            log("window hidden to tray")
            return
        self.shutdown("window closed (Alt+F4)")
        event.accept()

    # ---------- uxplay 进程回调 ----------
    def _on_client_disconnected(self) -> None:
        """客户端停止投屏或视频窗口关闭时，回收状态并回到等待页。"""
        if not self._connected and not self._child_hwnd:
            return
        log("client disconnected")
        self._connected = False
        self._connected_at = None
        self._client_type = "other"
        self._stream_size = None
        self._live_fps = None
        self._live_rtt_ms = None
        self._plist_buf = ""
        self._child_hwnd = 0
        self._set_mac_capture(False, "stream disconnected")
        if self._chooser is not None:
            self._chooser.hide()
        self._restore_idle_status()
        self._status.show()
        self._update_lan_ui()
        self._update_overlay()

    def _consume_plist_telemetry(self, data: str) -> str:
        """从 uxplay 输出中剥离并解析 Apple XML plist 遥测块，返回剩余普通日志文本。"""
        remaining: list[str] = []
        for raw_line in data.splitlines():
            stripped = raw_line.strip()
            if not self._plist_buf:
                if "<?xml" in stripped or "<plist" in stripped:
                    idx = stripped.find("<?xml")
                    if idx < 0:
                        idx = stripped.find("<plist")
                    head = stripped[:idx].strip()
                    if head:
                        remaining.append(head)
                    self._plist_buf = stripped[idx:]
                else:
                    remaining.append(raw_line)
                    continue
            else:
                self._plist_buf += "\n" + raw_line

            if "</plist>" in self._plist_buf:
                end_idx = self._plist_buf.find("</plist>") + len("</plist>")
                xml_block = self._plist_buf[:end_idx]
                tail = self._plist_buf[end_idx:].strip()
                self._plist_buf = ""
                if tail:
                    remaining.append(tail)
                info = _parse_fps_plist(xml_block)
                if info:
                    fps = info["sent_fps"] or info["encoder_fps"]
                    if fps > 0:
                        self._live_fps = fps
                    self._live_rtt_ms = info["rtt_ms"]
                    now = time.monotonic()
                    if now - self._last_fps_log >= 30.0:
                        self._last_fps_log = now
                        log(
                            f"telemetry: sent={info['sent_fps']:.0f}/{info['encoder_fps']:.0f}fps "
                            f"rtt={info['rtt_ms']}ms loss={info['loss']:.3f}% "
                            f"tx={info['tx_mbps']:.1f}/{info['cap_mbps']:.0f}Mbps"
                        )
            elif len(self._plist_buf) > 16384:
                self._plist_buf = ""
        return "\n".join(remaining).strip()

    def _on_uxplay_output(self, proc) -> None:
        raw = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace").strip()
        if not raw:
            return
        data = self._consume_plist_telemetry(raw)
        if not data:
            return
        evt = _classify_uxplay_event(data)
        if evt["fps"] is not None:
            self._live_fps = evt["fps"]
        if evt["is_fps_only"]:
            now = time.monotonic()
            if now - self._last_fps_log >= 30.0:
                self._last_fps_log = now
                log(f"uxplay fps: {self._live_fps:.1f}")
        else:
            log("uxplay: " + data)
        if evt["mac"] and evt["mac"] != self._settings.last_client_mac:
            self._settings.last_client_mac = evt["mac"]
            save_settings(self._settings)
            log(f"client mac: {evt['mac']}")
        if evt["ip"] and evt["ip"] != self._settings.last_client_ip:
            self._settings.last_client_ip = evt["ip"]
            save_settings(self._settings)
            log(f"client address: {evt['ip']}")
        if evt["dnssd_failed"]:
            self._bonjour_ok = False
            log("bonjour: dnssd register failed")
            if not self._connected:
                self._status.setText(
                    "⚠ AirPlay 广播注册失败（Bonjour 服务未运行）\n"
                    "请确认 Bonjour Service 已启动，然后按 F5 重启投屏")
                self._status.show()
        if evt["model"]:
            self._on_client_connected(evt["model"])
        if not self._connected and evt["connected"]:
            self._connected = True
            self._connected_at = datetime.now()
            log("client connected")
            if self._settings.connect_sound:
                self._play_connect_sound()
        if evt["disconnected"] and self._connected:
            self._on_client_disconnected()

    def _on_uxplay_error(self, error, proc) -> None:
        log(f"uxplay error: {error}")
        if self._shutting_down or proc is not self._proc:
            return  # 退出/重启期间的旧进程事件，忽略
        if error == QProcess.ProcessError.FailedToStart:
            self._status.setText(
                "uxplay 启动失败\n请确认 uxplay.exe 及其依赖（如 Bonjour）已就绪\n\n"
                "按 F1 修改设置后重试，或按 ESC / Q 退出"
            )

    def _on_uxplay_finished(self, exit_code: int, exit_status, proc) -> None:
        log(f"uxplay exited: code={exit_code} status={exit_status}")
        if self._shutting_down or self._restarting:
            return  # 退出中 / 重启期间旧进程退出，忽略
        if proc is not self._proc:
            return  # 非当前进程的退出事件（旧进程），忽略
        self._proc = None
        self._child_hwnd = 0
        self._status.show()
        hint = ""
        if exit_code != 0:
            hint = "\n可检查设置面板中的参数，或查看日志定位原因"
        self._status.setText(
            f"uxplay 已退出（代码 {exit_code}）{hint}\n\n"
            f"按 F1 修改设置后重新应用，或按 ESC / Q 退出"
        )
        # 不自动退出：保留程序供用户调整设置后重启服务

    # ---------- 截图（调试） ----------
    def _save_screenshot(self, path: str) -> None:
        try:
            screen = QGuiApplication.primaryScreen()
            if screen:
                screen.grabWindow(0).save(path)
                log(f"screenshot saved: {path}")
        except Exception as exc:  # noqa: BLE001
            log(f"screenshot failed: {exc}")

    # ---------- 图标 / 托盘 ----------
    @staticmethod
    def _load_app_icon() -> QIcon:
        candidates = []
        if getattr(sys, "frozen", False):
            candidates.append(Path(sys.executable).parent / "app_icon.ico")
            candidates.append(Path(getattr(sys, "_MEIPASS", "")) / "app_icon.ico")
        candidates.append(Path(__file__).resolve().parent / "app_icon.ico")
        for p in candidates:
            if p.is_file():
                return QIcon(str(p))
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        return QIcon(pm)

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log("tray icon: system tray unavailable")
            return
        if self._tray is None:
            self._tray = QSystemTrayIcon(self._load_app_icon(), self)
            menu = QMenu()
            menu.addAction("显示主窗口", self._show_from_tray)
            menu.addAction("设置 (F1)", self.open_settings)
            menu.addAction("重启投屏服务 (F5)", lambda: self.restart_uxplay("tray"))
            menu.addAction("显示方式：全屏拉伸", lambda: self.set_present("fullscreen"))
            menu.addAction("显示方式：等比缩放", lambda: self.set_present("fit"))
            menu.addAction("显示方式：1:1 扩展", lambda: self.set_present("native"))
            menu.addAction("复制 Mac 客户端下载链接", self._copy_lan_link)
            menu.addSeparator()
            menu.addAction("退出", lambda: self.shutdown("tray quit"))
            self._tray.setContextMenu(menu)
            self._tray.setToolTip(f"{APP_NAME} · 按 F1 设置")
            self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()
        log("tray icon shown")

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_from_tray()

    def _update_lan_ui(self) -> None:
        enabled = (self._settings.link_enabled or self._settings.kvm_enabled) and self._settings.lan_share
        if enabled and self._lan.running and not self._shutting_down:
            url = self._lan.url()
            self._lan_label.setText(
                f"Mac 伴侣 / 客户端：{url}\n"
                f"在 Mac 终端运行：curl -fsSL {url.rstrip('/')}/companion.sh | bash")
            self._lan_label.show()
            self._lan_btn.show()
        else:
            self._lan_label.hide()
            self._lan_btn.hide()

    def _restore_idle_status(self) -> None:
        if self._shutting_down:
            return
        warn = "" if self._bonjour_ok else "\n⚠ Apple Bonjour 未就绪"
        self._status.setText(
            f"等待 iPad 投屏连接…{warn}\n设备名：{self._settings.device_name}\n"
            f"版本：{APP_VERSION}\n\n"
            f"按 F1 设置 · F4 控 Mac · F5 重启投屏 · 按 ESC 或 Q 退出")

    def _copy_lan_link(self) -> None:
        if not self._lan.running:
            self._status.setText(
                "局域网分享未开启\n请在 设置 → Mac 控制 中勾选「局域网分享」并保存")
            QTimer.singleShot(5000, self._restore_idle_status)
            return
        url = self._lan.url()
        QApplication.clipboard().setText(url)
        log(f"lan share: copied {url}")
        self._status.setText(
            f"已复制下载链接\n\n{url}\n\n"
            f"在 Mac 的浏览器地址栏输入这个网址即可下载")
        QTimer.singleShot(6000, self._restore_idle_status)

    def _show_from_tray(self) -> None:
        self._apply_display_mode()
        self.raise_()
        self.activateWindow()

    def _play_connect_sound(self) -> None:
        try:
            import winsound
            winsound.PlaySound("SystemNotification",
                               winsound.SND_ALIAS | winsound.SND_ASYNC)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 状态角标 / 鼠标指针 ----------
    def _update_overlay(self) -> None:
        toast_active = bool(self._toast_text and time.monotonic() < self._toast_until)
        if self._toast_text and not toast_active:
            self._toast_text = ""
        if (not self.isVisible() or self._dialog_open
                or (not self._settings.status_overlay and not self._mac_input_active and not toast_active)):
            self._overlay.hide()
            return
        if toast_active:
            self._overlay.set_text(self._toast_text)
            self._overlay.place(self._target_screen())
            if not self._overlay.isVisible():
                self._overlay.show()
            return
        if self._mac_input_active and not self._settings.status_overlay:
            rtt = f" · {self._link_rtt_ms:.0f}ms" if self._link_rtt_ms is not None else ""
            self._overlay.set_text(f"Mac 控制中{rtt}（按 F4 释放）")
            self._overlay.place(self._target_screen())
            if not self._overlay.isVisible():
                self._overlay.show()
            return
        s = self._settings
        state = "投屏中" if self._connected else "等待连接"
        if self._connected and self._connected_at is not None:
            secs = max(0, int((datetime.now() - self._connected_at).total_seconds()))
            state += f" {secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
        size = "原机" if s.video_size == "auto" else s.video_size
        fps = "默认" if s.fps == 30 else str(s.fps)
        live = ""
        if self._connected and self._live_fps is not None:
            live = f" · 实测 {self._live_fps:.0f}fps"
            if self._live_rtt_ms is not None:
                live += f"/{self._live_rtt_ms}ms"
        ctrl = " · Mac控制中(F4)" if self._mac_input_active else ""
        self._overlay.set_text(
            f"{s.device_name} · {size} @ {fps}fps{live} · {state}{ctrl}")
        self._overlay.place(self._target_screen())
        if not self._overlay.isVisible():
            self._overlay.show()

    def _sync_topmost(self) -> None:
        """前台是本程序时保持置顶；切到别的应用时主动取消置顶并释放 Mac 键鼠接管。"""
        if not self.isVisible():
            return
        hwnd = int(self.winId())
        if not hwnd:
            return
        fg = user32.GetForegroundWindow()
        ours = (fg == hwnd)
        if not ours and self._mac_input_active:
            self._set_mac_capture(False, "window unfocused")
        if not self._settings.always_on_top:
            return
        if not ours and self._dialog_open:
            return  # 设置窗口打开时不要动
        try:
            if hasattr(user32, "GetWindowLongPtrW"):
                ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            else:
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        except OSError:
            return
        topmost = bool(ex & WS_EX_TOPMOST)
        if ours and not topmost:
            user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(HWND_TOPMOST),
                                0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        elif not ours and topmost:
            user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(HWND_NOTOPMOST),
                                0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def _tick_cursor(self) -> None:
        """全屏 + 前台是本程序时，闲置 2 秒自动隐藏鼠标指针。"""
        self._sync_topmost()
        active = (self._settings.hide_cursor
                  and not self._mac_input_active
                  and self._settings.display_mode == "fullscreen"
                  and self.isVisible()
                  and user32.GetForegroundWindow() == int(self.winId()))
        if not active:
            if self._cursor_hidden:
                user32.SetCursor(_ARROW_CURSOR)
                self._cursor_hidden = False
            return
        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return
        pos = (pt.x, pt.y)
        now = time.monotonic()
        if self._last_cursor != pos:
            self._last_cursor = pos
            self._cursor_idle_since = now
            if self._cursor_hidden:
                user32.SetCursor(_ARROW_CURSOR)
                self._cursor_hidden = False
        elif not self._cursor_hidden and now - self._cursor_idle_since > 2.0:
            user32.SetCursor(None)
            self._cursor_hidden = True
            log("cursor hidden")

    def _save_window_rect(self) -> None:
        if (self._settings.display_mode == "windowed"
                and self._settings.remember_window):
            g = self.geometry()
            self._settings.window_rect = [g.x(), g.y(), g.width(), g.height()]
            save_settings(self._settings)

    # ---------- 安全退出 ----------
    def shutdown(self, reason: str = "") -> None:
        """终止 uxplay 并退出程序（幂等，可被多次调用）。"""
        if self._shutting_down:
            return
        self._shutting_down = True
        log(f"shutdown: {reason or 'requested'}")
        self._embed_timer.stop()
        self._settings_timer.stop()
        self._overlay_timer.stop()
        self._cursor_timer.stop()
        if self._cursor_hidden:
            user32.SetCursor(_ARROW_CURSOR)
            self._cursor_hidden = False
        _CURSOR_HIDER.restore()
        self._overlay.hide()
        if self._chooser is not None:
            self._chooser.hide()
        if self._tray is not None:
            self._tray.hide()
        self._save_window_rect()
        if self._mouse_hook:
            self._mouse_hook.uninstall()
        if self._hook:
            self._hook.uninstall()
        self._stop_kvm()
        self._link.stop()
        self._lan.stop()
        self._stop_uxplay()
        set_prevent_sleep(False)  # 释放熄屏/休眠抑制
        log("shutdown complete")
        app = QApplication.instance()
        if app:
            app.quit()


# ================= 入口 =================
def main() -> int:
    if "--version" in sys.argv:
        print(f"Airflow {APP_VERSION}")
        log(f"version: {APP_VERSION}")
        return 0
    settings = load_settings()
    if "--standalone" in sys.argv:
        settings.standalone = True  # 仅本次运行生效
    no_uxplay = "--no-uxplay" in sys.argv
    smoke_seconds: int | None = None
    if "--smoke" in sys.argv:
        try:
            smoke_seconds = int(sys.argv[sys.argv.index("--smoke") + 1])
        except (ValueError, IndexError):
            smoke_seconds = 6
    screenshot = None
    if "--screenshot" in sys.argv:
        try:
            screenshot = sys.argv[sys.argv.index("--screenshot") + 1]
        except IndexError:
            screenshot = None
    # 单实例保护：避免同时启动两个 Airflow（重复占屏、重复占用资源）
    if smoke_seconds is None and not no_uxplay:
        mutex = kernel32.CreateMutexW(None, False, "Global\\AirflowReceiverMutex")
        if mutex and kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            log("another Airflow instance is running, exit")
            return 0

    set_prevent_sleep(settings.prevent_sleep)  # 主线程上申请，随进程存活
    log(f"mode: standalone={settings.standalone} no_uxplay={no_uxplay} "
        f"smoke={smoke_seconds} display={settings.display_mode} "
        f"size={settings.video_size} quality={settings.video_quality} fps={settings.fps}")

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)

    window = ReceiverWindow(settings, no_uxplay, smoke_seconds, screenshot)
    ux_pid_fn = lambda: (  # noqa: E731
        int(window._proc.processId())
        if window._proc and window._proc.state() != QProcess.ProcessState.NotRunning
        else 0
    )
    window._hook = GlobalHotkeyHook(
        int(window.winId()),
        dialog_check=lambda: window._dialog_open,
        settings_callback=lambda: setattr(window, "_settings_requested", True),
        restart_callback=lambda: setattr(window, "_restart_requested", True),
        present_callback=lambda: setattr(window, "_present_requested", True),
        lan_callback=lambda: setattr(window, "_lan_requested", True),
        toggle_capture_callback=lambda: setattr(window, "_toggle_capture_requested", True),
        release_capture_callback=lambda: setattr(window, "_release_capture_requested", True),
        capture_active_fn=lambda: window._mac_input_active,
        key_forward_callback=lambda vk, down, mods: window._link.send_key(
            vk, down, mods, swap_ctrl_cmd=window._settings.link_swap_ctrl_cmd
        ),
        alt_tab_mode_fn=lambda: window._settings.link_alt_tab_mode,
        uxplay_pid_fn=ux_pid_fn,
    )
    window._hook.install()
    window._mouse_hook = GlobalMouseHook(
        int(window.winId()),
        dialog_check=lambda: window._dialog_open,
        capture_active_fn=lambda: window._mac_input_active,
        uxplay_pid_fn=ux_pid_fn,
        video_rect_fn=window._video_rect_in_window,
        link_server=window._link,
        anchor_fn=lambda: window._capture_anchor,
        click_capture_fn=lambda: (
            window._settings.link_capture_trigger == "click_and_hotkey"
            and window._link.is_connected
            and window._connected
        ),
        enter_capture_callback=lambda: setattr(window, "_enter_capture_requested", True),
    )
    window._mouse_hook.install()

    window.start()
    rc = app.exec()
    window.shutdown("app quit")
    return rc


if __name__ == "__main__":
    sys.exit(main())