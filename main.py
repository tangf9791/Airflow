# -*- coding: utf-8 -*-
"""Airflow —— Windows AirPlay 镜像接收器 & Mac 原生键鼠伴侣。

核心机制：
  * --onedir 极速启动 + 后台线程初始化网络/Bonjour/防火墙，启动即展示画面；
  * 启动内置开源 uxplay.exe（子进程），接收 iPad / Mac 的系统原生 AirPlay 镜像；
  * 默认内嵌视频窗口（全屏拉伸 / 等比缩放 / 1:1 扩展屏），按 F2 随时切换；
  * 配合 macOS 原生 Airflow Companion（mDNS 自动发现 + 6 位配对码），按 F4 接管/释放 Mac 键鼠与双向剪贴板；
  * 按 F1 打开设置面板，按 F5 重启投屏服务，按 ESC / Q 安全退出。
"""

from __future__ import annotations

import ctypes
import os
import shlex
import sys
import tempfile
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QProcess, QProcessEnvironment, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QMenu,
    QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from airflow_link import AirflowLinkServer
from config import APP_NAME, Settings, load_settings, save_settings, set_autostart
from i18n import set_language, tr
from lanshare import LanShare
from link_protocol import TOGGLE_KEY_VK, is_concealed_clipboard_formats
from netutil import cached_local_ip, is_lan_ipv4, local_ip
from runtime_ops import (
    FIREWALL_LINK_RULE,
    FIREWALL_RULE,
    _classify_uxplay_event,
    _parse_firewall_rule_ok,
    _parse_fps_plist,
    bonjour_installed,
    check_airplay_mdns,
    choose_uxplay_port_base,
    choose_uxplay_ports,
    ensure_bonjour_running,
    ensure_firewall_rule,
    ensure_link_firewall_rule,
    ensure_uxplay_runtime,
    find_bonjour_msi,
    gstreamer_env,
    install_bonjour,
    kill_orphan_uxplay,
    repair_bonjour,
    resolve_uxplay,
    restart_bonjour,
    run_health_check,
    runtime_dir,
)
from settings_dialog import SettingsDialog
from win32_hooks import (
    _ARROW_CURSOR,
    _CURSOR_HIDER,
    GWL_EXSTYLE,
    HWND_NOTOPMOST,
    HWND_TOPMOST,
    PBT_APMRESUMEAUTOMATIC,
    PBT_APMRESUMESUSPEND,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
    SWP_NOZORDER,
    VK_F4,
    WM_CLOSE,
    WM_POWERBROADCAST,
    WS_EX_TOPMOST,
    GlobalHotkeyHook,
    GlobalMouseHook,
    embed_sdl_window,
    find_windows_of_pid,
    get_window_class,
    is_clipboard_concealed,
    is_window_owned_by_us,
    kernel32,
    shell32,
    user32,
)
from win32_hooks import set_prevent_sleep as _win32_set_prevent_sleep

APP_VERSION = "3.1.1"
LOG_FILE = Path(tempfile.gettempdir()) / "Airflow.log"
_MAX_LOG_BYTES = 2 * 1024 * 1024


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


def set_prevent_sleep(enabled: bool) -> bool:
    return _win32_set_prevent_sleep(enabled, log_fn=log)


class _StartupWorker(QThread):
    """后台初始化线程：避免阻塞主窗口首帧渲染。"""

    ready = pyqtSignal(dict)

    def __init__(self, settings: Settings):
        super().__init__(None)
        self._settings = settings

    def run(self) -> None:
        installed = bonjour_installed()
        if not installed:
            self.ready.emit({"bonjour_installed": False, "bonjour_ok": False, "ip": ""})
            return
        kill_orphan_uxplay(log_fn=log)
        exe = ensure_uxplay_runtime(APP_VERSION, log_fn=log)
        if exe is not None:
            ensure_firewall_rule(exe, log_fn=log)
        if getattr(sys, "frozen", False) and self._settings.link_enabled:
            ensure_link_firewall_rule(Path(sys.executable).resolve(), log_fn=log)
        bonjour_ok = ensure_bonjour_running(log_fn=log, process_qt_events=False)
        ip = local_ip(refresh=True)
        self.ready.emit({
            "bonjour_installed": True,
            "bonjour_ok": bonjour_ok,
            "ip": ip,
        })


class _FuncWorker(QThread):
    """通用一次性后台任务线程（用于 mDNS 巡检或异步 Bonjour 重启）。"""

    done = pyqtSignal(object)

    def __init__(self, fn):
        super().__init__(None)
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
        except Exception as exc:  # noqa: BLE001
            res = exc
        self.done.emit(res)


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
        self._title = QLabel(tr("客户端已连接", "Client Connected"))
        self._title.setObjectName("quickTitle")
        root.addWidget(self._title)
        self._hint = QLabel("")
        self._hint.setObjectName("quickHint")
        self._hint.setWordWrap(True)
        root.addWidget(self._hint)
        row = QHBoxLayout()
        b1 = QPushButton(tr("全屏镜像", "Fullscreen Stretch"))
        b2 = QPushButton(tr("等比缩放", "Aspect Fit"))
        b3 = QPushButton(tr("扩展屏 (1:1)", "Extended (1:1)"))
        b1.clicked.connect(lambda: self._choose("fullscreen"))
        b2.clicked.connect(lambda: self._choose("fit"))
        b3.clicked.connect(lambda: self._choose("native"))
        row.addWidget(b1)
        row.addWidget(b2)
        row.addWidget(b3)
        root.addLayout(row)
        self._remember = QCheckBox(tr(
            "记住为该客户端类型的默认（下次不再询问）",
            "Remember as default for this device type",
        ))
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
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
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
        self._settings_requested = False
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
        self._capture_entered_at = 0.0
        self._capture_exited_at = 0.0
        self._capture_anchor = (0, 0)
        self._link_rtt_ms: float | None = None
        self._last_remote_clip = ""
        self._toast_text = ""
        self._toast_until = 0.0
        self._chooser = None
        self._port_retry_offset: int = 0
        self._port_retry_count: int = 0
        self._uxplay_ready: bool = False
        self._uxplay_launched_at: float = 0.0
        self._port_plan: dict = {
            "args": [], "tcp": (), "udp": (), "control_port": 0, "relocated": [], "mode": "legacy",
        }
        self._health: dict = {}
        self._health_checking: bool = False
        self._repairing: bool = False
        self._bonjour_repair_note: str = ""
        self._last_health_sig: str = ""
        self._lan = LanShare()
        self._link = AirflowLinkServer(self, log_fn=log)
        self._link.connected_changed.connect(self._on_link_connected_changed)
        self._link.clipboard_received.connect(self._on_remote_clipboard_received)
        self._link.rtt_updated.connect(self._on_link_rtt_updated)
        self._link.ax_trusted_changed.connect(self._on_link_ax_trusted_changed)
        self._link.mac_airplay_names_changed.connect(self._on_mac_airplay_names_changed)
        self._bonjour_ok = True
        self._mdns_warning = ""
        self._startup_worker: _StartupWorker | None = None
        self._bg_workers: set[_FuncWorker] = set()
        self._tray: QSystemTrayIcon | None = None
        self._cursor_hidden = False
        self._last_cursor: tuple[int, int] | None = None
        self._cursor_idle_since = time.monotonic()

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.setStyleSheet(
            "ReceiverWindow { background-color: #090b10; }"
            "QFrame#idleCard { background:#11151d; border:1px solid #242c3d; border-radius:16px; }"
            "QFrame#healthBox { background:#0c0f16; border:1px solid #1d2433; border-radius:10px; }"
            "QPushButton#primaryBtn { color:#fff; background:#3d5afe; border:none;"
            " border-radius:8px; padding:8px 14px; font-size:13px; font-weight:600; }"
            "QPushButton#primaryBtn:hover { background:#5668ff; }"
            "QPushButton#ghostBtn { color:#cbd5e1; background:#1a2232; border:1px solid #2b354b;"
            " border-radius:8px; padding:8px 14px; font-size:13px; }"
            "QPushButton#ghostBtn:hover { background:#232d42; border-color:#3d4d6b; }"
        )
        self.setWindowIcon(self._load_app_icon())

        self._idle_panel = QFrame(self)
        self._idle_panel.setObjectName("idleCard")
        self._idle_panel.setMaximumWidth(680)
        card = QVBoxLayout(self._idle_panel)
        card.setContentsMargins(26, 22, 26, 22)
        card.setSpacing(14)

        hdr = QHBoxLayout()
        hdr.setSpacing(14)
        self._icon_label = QLabel(self._idle_panel)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_label.setStyleSheet("background:transparent;")
        pm = self._load_app_pixmap(64)
        if not pm.isNull():
            self._icon_label.setPixmap(pm)
        hdr.addWidget(self._icon_label)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        self._brand_title = QLabel(f"{APP_NAME} {APP_VERSION}", self._idle_panel)
        self._brand_title.setStyleSheet(
            "color:#f8fafc; font-size:21px; font-weight:700;"
            " font-family:'Microsoft YaHei'; background:transparent;"
        )
        self._device_sub = QLabel(self._idle_panel)
        self._device_sub.setStyleSheet(
            "color:#94a3b8; font-size:13px; font-family:'Microsoft YaHei'; background:transparent;"
        )
        title_col.addWidget(self._brand_title)
        title_col.addWidget(self._device_sub)
        hdr.addLayout(title_col)
        hdr.addStretch()

        self._overall_pill = QLabel(self._idle_panel)
        self._overall_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr.addWidget(self._overall_pill)
        card.addLayout(hdr)

        self._status = QLabel(self._idle_panel)
        self._status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._status.setWordWrap(True)
        self._status.setStyleSheet(
            "color:#cbd5e1; font-size:14px; font-family:'Microsoft YaHei';"
            " background:transparent; line-height:1.45;"
        )
        card.addWidget(self._status)

        health_box = QFrame(self._idle_panel)
        health_box.setObjectName("healthBox")
        hbox = QVBoxLayout(health_box)
        hbox.setContentsMargins(14, 12, 14, 12)
        hbox.setSpacing(8)
        self._chk_engine_name, self._chk_engine_dot, self._chk_engine_val = self._make_health_row(health_box, hbox)
        self._chk_bonjour_name, self._chk_bonjour_dot, self._chk_bonjour_val = self._make_health_row(health_box, hbox)
        self._chk_network_name, self._chk_network_dot, self._chk_network_val = self._make_health_row(health_box, hbox)
        self._chk_link_name, self._chk_link_dot, self._chk_link_val = self._make_health_row(health_box, hbox)
        card.addWidget(health_box)

        self._lan_label = QLabel(self._idle_panel)
        self._lan_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._lan_label.setWordWrap(True)
        self._lan_label.setStyleSheet(
            "color:#7dd3fc; font-size:13px; font-family:'Microsoft YaHei'; background:transparent;"
        )
        self._lan_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._lan_label.hide()
        card.addWidget(self._lan_label)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self._repair_btn = QPushButton(self._idle_panel)
        self._repair_btn.setObjectName("ghostBtn")
        self._repair_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._repair_btn.clicked.connect(lambda: self._refresh_bonjour_and_restart("dashboard repair"))

        self._check_btn = QPushButton(self._idle_panel)
        self._check_btn.setObjectName("ghostBtn")
        self._check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._check_btn.clicked.connect(lambda: self._run_health_check(force=True))

        self._settings_btn = QPushButton(self._idle_panel)
        self._settings_btn.setObjectName("ghostBtn")
        self._settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_btn.clicked.connect(self.open_settings)

        self._lan_btn = QPushButton(self._idle_panel)
        self._lan_btn.setObjectName("primaryBtn")
        self._lan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lan_btn.hide()
        self._lan_btn.clicked.connect(self._copy_lan_link)

        actions.addWidget(self._repair_btn)
        actions.addWidget(self._check_btn)
        actions.addWidget(self._settings_btn)
        actions.addStretch()
        actions.addWidget(self._lan_btn)
        card.addLayout(actions)

        self._shortcut_hint = QLabel(self._idle_panel)
        self._shortcut_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._shortcut_hint.setWordWrap(True)
        self._shortcut_hint.setStyleSheet(
            "color:#64748b; font-size:12px; font-family:'Microsoft YaHei'; background:transparent;"
        )
        card.addWidget(self._shortcut_hint)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addStretch()
        layout.addWidget(self._idle_panel, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()

        self._apply_dashboard_labels()

        self._embed_timer = QTimer(self)
        self._embed_timer.setInterval(500)
        self._embed_timer.timeout.connect(self._try_embed)

        self._settings_timer = QTimer(self)
        self._settings_timer.setInterval(200)
        self._settings_timer.timeout.connect(self._check_settings_request)

        self._overlay = StatusOverlay()
        self._overlay_timer = QTimer(self)
        self._overlay_timer.setInterval(1000)
        self._overlay_timer.timeout.connect(self._update_overlay)

        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(200)
        self._cursor_timer.timeout.connect(self._tick_cursor)

        self._health_timer = QTimer(self)
        self._health_timer.setInterval(15000)
        self._health_timer.timeout.connect(self._on_health_timer)

    @staticmethod
    def _make_health_row(parent: QWidget, box_layout: QVBoxLayout) -> tuple[QLabel, QLabel, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(10)
        dot = QLabel("●", parent)
        dot.setFixedWidth(14)
        dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dot.setStyleSheet("color:#64748b; font-size:12px; background:transparent;")
        name = QLabel(parent)
        name.setFixedWidth(128)
        name.setStyleSheet(
            "color:#94a3b8; font-size:12.5px; font-weight:600;"
            " font-family:'Microsoft YaHei'; background:transparent;"
        )
        val = QLabel(parent)
        val.setWordWrap(True)
        val.setStyleSheet(
            "color:#cbd5e1; font-size:12.5px; font-family:'Microsoft YaHei'; background:transparent;"
        )
        row.addWidget(dot)
        row.addWidget(name)
        row.addWidget(val, stretch=1)
        box_layout.addLayout(row)
        return name, dot, val

    def _apply_dashboard_labels(self) -> None:
        self._device_sub.setText(tr(
            f"AirPlay 接收名：{self._settings.device_name}",
            f"AirPlay Receiver Name: {self._settings.device_name}",
        ))
        self._chk_engine_name.setText(tr("AirPlay 引擎", "AirPlay Engine"))
        self._chk_bonjour_name.setText(tr("Bonjour 广播", "Discovery"))
        self._chk_network_name.setText(tr("网络与防火墙", "Network"))
        self._chk_link_name.setText(tr("Mac 伴侣", "Mac Companion"))
        self._repair_btn.setText(tr("刷新广播 / 修复", "Refresh & Repair"))
        self._check_btn.setText(tr("立即体检", "Health Check"))
        self._settings_btn.setText(tr("设置 (F1)", "Settings (F1)"))
        self._lan_btn.setText(tr("复制伴侣链接 (F3)", "Copy Companion Link (F3)"))
        self._shortcut_hint.setText(tr(
            f"F1 设置 · F2 画面比例 · {self._settings.link_toggle_key} 控 Mac · F5 重启投屏 · ESC / Q 退出",
            f"F1 Settings · F2 Fit · {self._settings.link_toggle_key} Control Mac · F5 Restart · ESC / Q Quit",
        ))
        self._refresh_health_ui()

    @staticmethod
    def _set_row_state(dot: QLabel, val: QLabel, state: str, text: str) -> None:
        colors = {
            "ok": ("#34d399", "#cbd5e1"),
            "starting": ("#60a5fa", "#93c5fd"),
            "warn": ("#fbbf24", "#fde68a"),
            "error": ("#f87171", "#fca5a5"),
            "idle": ("#64748b", "#94a3b8"),
        }
        dot_c, txt_c = colors.get(state, colors["idle"])
        dot.setStyleSheet(f"color:{dot_c}; font-size:12px; background:transparent;")
        val.setStyleSheet(
            f"color:{txt_c}; font-size:12.5px; font-family:'Microsoft YaHei'; background:transparent;"
        )
        val.setText(text)

    def _set_pill_state(self, state: str) -> None:
        pills = {
            "ok": (tr("已就绪", "Ready"), "#064e3b", "#6ee7b7", "#059669"),
            "starting": (tr("初始化中", "Starting"), "#1e3a8a", "#93c5fd", "#2563eb"),
            "verifying": (tr("体检中", "Verifying"), "#1e3a8a", "#93c5fd", "#2563eb"),
            "warn": (tr("存在告警", "Attention"), "#78350f", "#fcd34d", "#d97706"),
            "error": (tr("需要处理", "Issue"), "#7f1d1d", "#fca5a5", "#dc2626"),
        }
        label, bg, fg, bd = pills.get(state, pills["starting"])
        self._overall_pill.setText(label)
        self._overall_pill.setStyleSheet(
            f"background:{bg}; color:{fg}; border:1px solid {bd};"
            " border-radius:11px; padding:4px 12px; font-size:12px; font-weight:700;"
            " font-family:'Microsoft YaHei';"
        )

    def _refresh_health_ui(self) -> None:
        h = self._health or {}
        relocated = self._port_plan.get("relocated") or []
        ctrl = int(self._port_plan.get("control_port") or 0)
        proc_running = self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

        if self._no_uxplay:
            eng_state = "ok"
            eng_txt = tr("测试模式（已跳过 uxplay 引擎）", "Test mode (uxplay skipped)")
        elif (h and h.get("engine") == "error") or (self._proc is None and not self._restarting and self._uxplay_launched_at > 0):
            eng_state = "error"
            eng_txt = tr("uxplay 未运行（请点「刷新广播 / 修复」或按 F5）", "Engine stopped (click Refresh & Repair or press F5)")
        elif not self._uxplay_ready:
            eng_state = "starting"
            eng_txt = tr("正在加载解码器并初始化端口（首次约 15~30 秒）…", "Loading decoders & binding sockets…")
        elif h and h.get("engine") == "warn":
            eng_state = "warn"
            eng_txt = tr(
                f"TCP {ctrl} 端口探测无响应（建议按 F5 重启）",
                f"TCP {ctrl} unreachable (try pressing F5)",
            )
        elif relocated:
            rel_str = ",".join(str(p) for p in relocated)
            listen_p = int(h.get("listening_port") or ctrl or 7000)
            eng_state = "ok"
            eng_txt = tr(
                f"已就绪 · TCP {listen_p}（已避开保留端口 {rel_str}）",
                f"Ready · TCP {listen_p} (avoided blocked {rel_str})",
            )
        elif proc_running or self._uxplay_ready:
            listen_p = int(h.get("listening_port") or ctrl or 7000)
            eng_state = "ok"
            eng_txt = tr(
                f"已就绪 · 标准端口 TCP {listen_p}",
                f"Ready · Standard port TCP {listen_p}",
            )
        else:
            eng_state = "starting"
            eng_txt = tr("准备启动 AirPlay 引擎…", "Preparing AirPlay engine…")
        self._set_row_state(self._chk_engine_dot, self._chk_engine_val, eng_state, eng_txt)

        mac_names = self._link.peer_airplay_names
        mac_seen: bool | None = None
        if self._link.is_connected and mac_names is not None:
            dev_low = self._settings.device_name.lower()
            mac_seen = any(dev_low in n.lower() for n in mac_names)

        b_state = h.get("bonjour_state", "RUNNING" if self._bonjour_ok else "UNKNOWN")
        b_exit = int(h.get("bonjour_exit_code") or 0)
        mdns = h.get("mdns") or {}
        if not self._bonjour_ok or (h and b_state != "RUNNING"):
            bon_state = "error"
            if self._bonjour_repair_note:
                bon_txt = self._bonjour_repair_note
            elif b_exit == 1067:
                bon_txt = tr(
                    "Bonjour 异常崩溃（错误 1067 / 0xc0000409，多因 FlClash TUN IPv6 冲突）· 点「刷新广播 / 修复」",
                    "Bonjour crashed (1067 / 0xc0000409, often Clash TUN IPv6) · Click Refresh & Repair",
                )
            else:
                bon_txt = tr(
                    f"Bonjour 服务异常（{b_state}）· 点「刷新广播 / 修复」",
                    f"Bonjour service {b_state} · click Refresh & Repair",
                )
        elif not self._no_uxplay and not self._uxplay_ready:
            bon_state = "starting"
            bon_txt = tr("等待引擎端口就绪后发布 mDNS…", "Waiting for engine before advertising…")
        elif h and not mdns.get("ok", True):
            bon_state = "warn"
            bon_txt = tr(
                "本机 dns-sd 未检测到完整 AirPlay 广播 · 建议刷新广播",
                "Incomplete mDNS on dns-sd · try Refresh & Repair",
            )
        elif mac_seen is False:
            bon_state = "warn"
            bon_txt = tr(
                "PC 已注册，但 Mac 暂未发现（多因代理 TUN 抢占组播或不同网段）",
                "Advertised locally, NOT visible from Mac (check TUN/subnet)",
            )
        elif mac_seen is True:
            bon_state = "ok"
            bon_txt = tr(
                "mDNS 广播正常 · Mac 已实时发现 ✓",
                "mDNS active · Visible on Mac ✓",
            )
        elif h:
            bon_state = "ok"
            bon_txt = tr(
                "_airplay._tcp 与 _raop._tcp 已注册 ✓",
                "_airplay._tcp & _raop._tcp registered ✓",
            )
        else:
            bon_state = "starting"
            bon_txt = tr("正在校验 Bonjour mDNS 广播…", "Verifying Bonjour mDNS advertisement…")
        self._set_row_state(self._chk_bonjour_dot, self._chk_bonjour_val, bon_state, bon_txt)

        lan_ip = (h.get("lan_ip") if h else "") or self._settings.last_ip or cached_local_ip()
        mc = (h.get("multicast") or {}) if h else {}
        fw_ok = h.get("firewall_ok", True) if h else True
        if not lan_ip:
            net_state = "error"
            net_txt = tr("未检测到物理局域网 IP（请检查网线或 Wi-Fi）", "No physical LAN IPv4 detected")
        elif mc.get("conflict"):
            net_state = "warn"
            net_txt = tr(
                f"{lan_ip} · ⚠ {mc.get('hijacker_ip')} 抢占组播路由（点「刷新广播 / 修复」自动锁定到局域网）",
                f"{lan_ip} · ⚠ {mc.get('hijacker_ip')} hijacks 224.0.0.0/4 multicast (click Refresh & Repair to pin mDNS to LAN)",
            )
        elif h and not fw_ok:
            net_state = "warn"
            net_txt = tr(
                f"{lan_ip} · ⚠ uxplay 防火墙放行规则未就绪",
                f"{lan_ip} · ⚠ uxplay firewall rule missing",
            )
        elif h:
            net_state = "ok"
            net_txt = tr(f"{lan_ip} · 防火墙与组播路由正常 ✓", f"{lan_ip} · Firewall & multicast OK ✓")
        else:
            net_state = "starting"
            net_txt = tr(f"{lan_ip} · 正在检测防火墙与组播路由…", f"{lan_ip} · Checking firewall & multicast…")
        self._set_row_state(self._chk_network_dot, self._chk_network_val, net_state, net_txt)

        if not self._settings.link_enabled:
            lnk_state = "idle"
            lnk_txt = tr("Mac 伴侣服务已关闭", "Mac Companion service disabled")
        elif self._link.is_connected:
            if not self._link.peer_ax_trusted:
                lnk_state = "warn"
                lnk_txt = tr(
                    f"已连接 {self._link.peer_label}（⚠ Mac 辅助功能未生效）",
                    f"Connected {self._link.peer_label} (⚠ Accessibility inactive)",
                )
            else:
                rtt = f" · {self._link_rtt_ms:.1f}ms" if self._link_rtt_ms is not None else ""
                lnk_state = "ok"
                lnk_txt = tr(
                    f"已连接 {self._link.peer_label}{rtt} · 按 {self._settings.link_toggle_key} 控 Mac",
                    f"Connected {self._link.peer_label}{rtt} · press {self._settings.link_toggle_key} to control",
                )
        else:
            lnk_state = "idle"
            lnk_txt = tr(
                f"等待连接 · 配对码 {self._settings.link_token}",
                f"Waiting · Pairing code {self._settings.link_token}",
            )
        self._set_row_state(self._chk_link_dot, self._chk_link_val, lnk_state, lnk_txt)

        states = [eng_state, bon_state, net_state]
        if "error" in states:
            overall = "error"
        elif "starting" in states:
            overall = "starting"
        elif self._uxplay_ready and not h and not self._no_uxplay:
            overall = "verifying"
        elif "warn" in states:
            overall = "warn"
        else:
            overall = "ok"
        self._set_pill_state(overall)

    def _on_mac_airplay_names_changed(self, names: list) -> None:
        dev_low = self._settings.device_name.lower()
        seen = any(dev_low in str(n).lower() for n in names)
        log(f"health: mac airplay visibility seen={seen} candidates={names}")
        self._refresh_health_ui()

    def _on_health_timer(self) -> None:
        if (self._shutting_down or self._connected or self._no_uxplay
                or self._dialog_open or not self._uxplay_ready):
            return
        self._run_health_check(force=False)

    def _check_startup_timeout(self) -> None:
        if self._shutting_down or self._connected or self._uxplay_ready or self._no_uxplay:
            return
        proc_running = self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning
        if proc_running:
            log("health: uxplay still initializing after 45s")
            self._status.setText(tr(
                "uxplay 引擎初始化超时（仍在等待就绪）· 请检查网络诊断或点击「刷新广播 / 修复」",
                "uxplay engine initialization taking too long · Click Refresh & Repair or F1",
            ))
            self._run_health_check(force=True)

    def _run_health_check(self, force: bool = False) -> None:
        if self._shutting_down or self._no_uxplay or self._health_checking:
            return
        if not force and self._connected:
            return
        self._health_checking = True
        self._check_btn.setEnabled(False)
        name = self._settings.device_name
        ctrl = int(self._port_plan.get("control_port") or 0)
        ux_exe = resolve_uxplay()
        ux_running = self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning
        ux_ready = self._uxplay_ready
        ux_pid = self._uxplay_pid()
        tcp_ports = tuple(self._port_plan.get("tcp") or ())

        worker = _FuncWorker(
            lambda: run_health_check(
                name, ctrl, ux_exe, ux_running, ux_ready,
                lan_ip="", uxplay_pid=ux_pid, tcp_ports=tcp_ports,
            )
        )
        self._bg_workers.add(worker)

        def _on_done(res) -> None:
            self._bg_workers.discard(worker)
            worker.wait(1000)
            worker.deleteLater()
            self._health_checking = False
            self._check_btn.setEnabled(True)
            if self._shutting_down or not isinstance(res, dict):
                return
            self._health = res
            self._bonjour_ok = res.get("bonjour_state") == "RUNNING"
            if self._bonjour_ok and int(res.get("bonjour_exit_code") or 0) == 0:
                self._bonjour_repair_note = ""
            mdns_ok = bool((res.get("mdns") or {}).get("ok", True))
            if self._uxplay_ready and self._bonjour_ok and not mdns_ok:
                self._mdns_warning = tr(
                    "\n⚠ 未检测到 AirPlay 广播（可点「刷新广播 / 修复」或按 F5）",
                    "\n⚠ AirPlay mDNS incomplete (click Refresh & Repair or press F5)",
                )
            elif mdns_ok:
                self._mdns_warning = ""
            mc = res.get("multicast") or {}
            sig = (
                f"{res.get('overall')}|{res.get('engine')}|{res.get('listening_port', 0)}|"
                f"{res.get('bonjour_state')}|{res.get('bonjour_exit_code', 0)}|"
                f"{mdns_ok}|{mc.get('conflict')}|{res.get('firewall_ok')}"
            )
            if sig != self._last_health_sig:
                self._last_health_sig = sig
                log(
                    f"health: overall={res.get('overall')} engine={res.get('engine')} "
                    f"port_ok={res.get('port_ok')} listening_port={res.get('listening_port', 0)} "
                    f"bonjour={res.get('bonjour_state')} bonjour_exit={res.get('bonjour_exit_code', 0)} "
                    f"mdns_ok={mdns_ok} fw_ok={res.get('firewall_ok')} "
                    f"mcast_conflict={mc.get('conflict')} ({mc.get('hijacker_ip', '')})"
                )
            if not self._connected:
                self._restore_idle_status()
            self._refresh_health_ui()

        worker.done.connect(_on_done)
        worker.start()

    def _uxplay_pid(self) -> int:
        if self._proc and self._proc.state() != QProcess.ProcessState.NotRunning:
            return int(self._proc.processId())
        return 0

    # ---------- 启动 ----------
    def start(self) -> None:
        _ = self.winId()
        self._status.setText(tr(
            f"Airflow {APP_VERSION} 正在启动…\n正在初始化投屏服务与网络环境…",
            f"Airflow {APP_VERSION} starting…\nInitializing AirPlay receiver & network…",
        ))
        self._apply_display_mode()
        QApplication.processEvents()

        if self._screenshot:
            QTimer.singleShot(2000, lambda: self._save_screenshot(self._screenshot))
        if self._smoke_seconds:
            QTimer.singleShot(self._smoke_seconds * 1000,
                              lambda: self.shutdown("smoke test timeout"))

        self._settings_timer.start()
        self._setup_tray()
        self._overlay_timer.start()
        self._cursor_timer.start()
        self._health_timer.start()
        clip = QApplication.clipboard()
        if clip is not None:
            clip.dataChanged.connect(self._on_local_clipboard_changed)

        if self._no_uxplay:
            self._ensure_link_server()
            self._ensure_lan_share()
            self._update_lan_ui()
            self._status.setText(tr(
                "测试模式：已跳过 uxplay 启动\n\n按 ESC 或 Q 退出",
                "Test mode: uxplay launch skipped\n\nPress ESC or Q to quit",
            ))
            self._refresh_health_ui()
            return

        # 后台执行耗时系统检查与 Bonjour 拉起，确保窗口首帧无卡顿反馈
        self._startup_worker = _StartupWorker(self._settings)
        self._startup_worker.ready.connect(self._on_startup_ready)
        self._startup_worker.start()

    def _on_startup_ready(self, info: dict) -> None:
        if self._startup_worker is not None:
            self._startup_worker.wait(1000)
            self._startup_worker.deleteLater()
            self._startup_worker = None
        if self._shutting_down:
            return

        if not info.get("bonjour_installed"):
            self._ensure_bonjour()
            self._prepare_runtime()
        else:
            self._bonjour_ok = bool(info.get("bonjour_ok", True))
            ip = str(info.get("ip") or "")
            if ip:
                old = self._settings.last_ip
                if old and is_lan_ipv4(old) and old != ip:
                    log(f"network: IP 变化 {old} -> {ip}")
                    self._bonjour_ok = restart_bonjour(log_fn=log)
                self._settings.last_ip = ip
                save_settings(self._settings)

        self._ensure_link_server()
        self._ensure_lan_share()
        self._update_lan_ui()
        self._launch_uxplay()

    def _schedule_mdns_check(self) -> None:
        self._run_health_check(force=True)

    def _refresh_bonjour_and_restart(self, reason: str = "tray bonjour refresh") -> None:
        """异步诊断并修复 Bonjour 服务（含 1067 秒崩处理），成功后再重启 uxplay 与 mDNS 广播。"""
        if self._shutting_down or self._repairing:
            return
        self._repairing = True
        self._sync_mouse_hook()
        self._repair_btn.setEnabled(False)
        self._repair_btn.setText(tr("修复中…", "Repairing…"))
        self._bonjour_repair_note = ""
        self._idle_panel.show()
        self._icon_label.show()
        self._status.show()
        self._status.setText(tr(
            "正在诊断并修复 Bonjour 广播服务（若出现 UAC 请点「是」）…",
            "Diagnosing & repairing Bonjour mDNS service (click Yes on UAC)…",
        ))
        self._set_pill_state("starting")
        worker = _FuncWorker(lambda: repair_bonjour(log_fn=log, process_qt_events=False))
        self._bg_workers.add(worker)

        def _done(res) -> None:
            self._bg_workers.discard(worker)
            worker.wait(1000)
            worker.deleteLater()
            self._repairing = False
            self._sync_mouse_hook()
            self._repair_btn.setEnabled(True)
            self._repair_btn.setText(tr("刷新广播 / 修复", "Refresh & Repair"))
            if self._shutting_down:
                return
            info = res if isinstance(res, dict) else {"ok": bool(res), "state": "UNKNOWN", "exit_code": 0}
            self._bonjour_ok = bool(info.get("ok"))
            self._mdns_warning = ""
            disabled = info.get("disabled_tun_ipv6") or []
            pinned = bool(info.get("pinned_mdns_route"))
            if self._bonjour_ok:
                if disabled or pinned:
                    parts_zh: list[str] = []
                    parts_en: list[str] = []
                    if disabled:
                        names_str = ", ".join(str(x) for x in disabled)
                        parts_zh.append(f"已关闭 {names_str} IPv6")
                        parts_en.append(f"disabled IPv6 on {names_str}")
                    if pinned:
                        parts_zh.append("已将 mDNS 组播锁定到物理网卡")
                        parts_en.append("pinned mDNS multicast route to LAN")
                    self._show_overlay_toast(
                        tr(
                            f"✓ 修复完成（{'；'.join(parts_zh)}，IPv4 代理正常）",
                            f"✓ Repair OK ({'; '.join(parts_en)}; IPv4 proxy unaffected)",
                        ),
                        6.0,
                    )
                self.restart_uxplay(reason)
                return

            if info.get("uac_cancelled"):
                self._bonjour_repair_note = tr(
                    "未授予管理员权限 · 请再次点「刷新广播 / 修复」并在弹窗点「是」",
                    "Administrator permission declined · Click Refresh & Repair and click Yes",
                )
            elif info.get("crashed_1067"):
                self._bonjour_repair_note = tr(
                    "Bonjour 启动即崩（1067/0xc0000409）· 请在 FlClash 设置关闭 TUN IPv6 后再点修复",
                    "Bonjour crashed on start (1067/0xc0000409) · Disable TUN IPv6 in FlClash then retry",
                )
            else:
                self._bonjour_repair_note = tr(
                    f"Bonjour 仍未启动（{info.get('state', '?')} / 代码 {info.get('exit_code', 0)}）",
                    f"Bonjour still stopped ({info.get('state', '?')} / code {info.get('exit_code', 0)})",
                )
            self._show_overlay_toast("⚠ " + self._bonjour_repair_note, 6.0)
            self._restore_idle_status()
            self._refresh_health_ui()
            self._run_health_check(force=True)

        worker.done.connect(_done)
        worker.start()

    def nativeEvent(self, eventType, message):
        """监听系统休眠唤醒事件，醒来后自动校验/刷新 AirPlay 与 Mac 伴侣广播。"""
        try:
            if message is not None and bytes(eventType) == b"windows_generic_MSG":
                addr = int(message)
                if addr:
                    msg = wintypes.MSG.from_address(addr)
                    if msg.message == WM_POWERBROADCAST and msg.wParam in (
                        PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC
                    ):
                        log("power: system resumed from sleep, scheduling mDNS check")
                        QTimer.singleShot(3000, self._on_system_resume)
        except Exception:  # noqa: BLE001
            pass
        return False, 0

    def _on_system_resume(self) -> None:
        if self._shutting_down or self._no_uxplay:
            return
        self._link.restart_mdns_advertiser(self._settings.device_name)
        if not self._connected:
            self._schedule_mdns_check()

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
            return shlex.split(raw)
        args = list(self._settings.uxplay_args())
        if self._settings.legacy_ports or self._port_retry_offset > 0:
            args = [a for a in args if a != "-p"]
            plan = choose_uxplay_ports(
                prefer_legacy=(self._settings.legacy_ports and self._port_retry_offset == 0),
                start_base=17100 + self._port_retry_offset,
            )
            self._port_plan = plan
            args.extend(plan["args"])
            if plan["relocated"]:
                log(f"ports: relocated blocked standard ports {plan['relocated']} -> tcp={plan['tcp']} udp={plan['udp']}")
        else:
            self._port_plan = {
                "args": [], "tcp": (), "udp": (), "control_port": 0, "relocated": [], "mode": "dynamic",
            }
        return args

    @staticmethod
    def _boost_priority(proc: QProcess) -> None:
        """把 uxplay 提到高优先级，减少系统繁忙时的掉帧。"""
        try:
            pid = int(proc.processId())
            if not pid:
                return
            handle = kernel32.OpenProcess(0x0200, False, pid)
            if not handle:
                return
            try:
                kernel32.SetPriorityClass(handle, 0x00000080)
            finally:
                kernel32.CloseHandle(handle)
            log("uxplay: 已提升进程优先级")
        except OSError:
            pass

    def _prepare_runtime(self) -> None:
        """启动前加固：固定运行目录、防火墙放行、Bonjour 守护、IP 变化检测。"""
        kill_orphan_uxplay(log_fn=log)
        exe = ensure_uxplay_runtime(APP_VERSION, log_fn=log)
        if exe is not None:
            ensure_firewall_rule(exe, log_fn=log)
        if getattr(sys, "frozen", False) and self._settings.link_enabled:
            ensure_link_firewall_rule(Path(sys.executable).resolve(), log_fn=log)
        self._bonjour_ok = ensure_bonjour_running(log_fn=log)
        ip = local_ip(refresh=True)
        if ip:
            old = self._settings.last_ip
            if old and is_lan_ipv4(old) and old != ip:
                log(f"network: IP 变化 {old} -> {ip}")
                self._bonjour_ok = restart_bonjour(log_fn=log)
            self._settings.last_ip = ip
            save_settings(self._settings)

    def _ensure_bonjour(self) -> None:
        """确保 Apple Bonjour 可用（缺失时自动安装）。"""
        self._bonjour_ok = bonjour_installed()
        if self._bonjour_ok:
            log("bonjour: installed")
            return
        log("bonjour: not installed, auto-installing")
        self._status.setText(tr(
            "首次运行：正在自动安装 Apple Bonjour…\n"
            "如弹出「用户账户控制」，请点击「是」。\n"
            "安装完成后会自动继续，无需操作。",
            "First run: installing Apple Bonjour…\n"
            "Click Yes if User Account Control prompts.\n"
            "Airflow will continue automatically once finished.",
        ))
        QApplication.processEvents()
        self._bonjour_ok = install_bonjour(log_fn=log)
        log(f"bonjour: auto-install ok={self._bonjour_ok}")

    def _ensure_lan_share(self) -> None:
        """局域网分享在「Mac 伴侣 + 局域网分享」开启时提供。"""
        want = self._settings.link_enabled and self._settings.lan_share
        if not want:
            if self._lan.running:
                self._lan.stop()
                log("lan share stopped (link/lan disabled)")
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
            ok, msg = self._link.start(
                self._settings.link_port,
                self._settings.link_token,
                device_name=self._settings.device_name,
                advertise_mdns=True,
            )
            log(f"airflow link: {msg if ok else 'failed: ' + msg}")
            if ok and getattr(sys, "frozen", False):
                ensure_link_firewall_rule(Path(sys.executable).resolve(), log_fn=log)

    def _link_status_text(self) -> str:
        key = self._settings.link_toggle_key
        if not self._settings.link_enabled:
            return tr("Mac 伴侣服务已关闭", "Mac Companion service is disabled")
        if self._link.is_connected:
            if not self._link.peer_ax_trusted:
                return tr(
                    f"已连接 {self._link.peer_label}（⚠ Mac 端辅助功能未生效，请先移除再重新勾选）",
                    f"Connected to {self._link.peer_label} (⚠ Accessibility not active — remove & re-add)",
                )
            rtt = f" · {self._link_rtt_ms:.1f}ms" if self._link_rtt_ms is not None else ""
            return tr(
                f"已连接 {self._link.peer_label}{rtt}（按 {key} 接管/释放键鼠）",
                f"Connected to {self._link.peer_label}{rtt} (press {key} to toggle control)",
            )
        return tr(
            f"伴侣端口：{self._settings.link_port} · 配对口令 {self._settings.link_token} · 等待 Mac 伴侣连接",
            f"Port: {self._settings.link_port} · Code: {self._settings.link_token} · Waiting for Mac Companion",
        )

    def _on_link_connected_changed(self, connected: bool, peer: str) -> None:
        log(f"airflow link: connected={connected} peer={peer}")
        if not connected:
            self._link_rtt_ms = None
            self._set_mac_capture(False, "link disconnected")
        elif not self._link.peer_ax_trusted:
            self._show_overlay_toast(
                tr(
                    "⚠ Mac 端辅助功能权限未生效 · 请在 Mac 辅助功能中先「-」移除再重新添加",
                    "⚠ Mac Accessibility inactive · Remove (-) and re-add Airflow Companion on Mac",
                ),
                6.0,
            )
        self._refresh_health_ui()
        self._sync_mouse_hook()
        self._update_overlay()

    def _on_link_ax_trusted_changed(self, trusted: bool) -> None:
        log(f"airflow link: mac ax_trusted={trusted}")
        if not trusted and self._mac_input_active:
            self._set_mac_capture(False, "mac accessibility revoked")
        if not trusted and self._link.is_connected:
            self._show_overlay_toast(
                tr(
                    "⚠ Mac 端辅助功能权限未生效 · 请在 Mac 辅助功能中先「-」移除 Airflow Companion 再重新添加",
                    "⚠ Mac Accessibility inactive · Remove (-) and re-add Airflow Companion on Mac",
                ),
                6.0,
            )
        self._refresh_health_ui()
        self._sync_mouse_hook()
        self._update_overlay()

    def _on_link_rtt_updated(self, rtt_ms: float) -> None:
        self._link_rtt_ms = rtt_ms
        if not self._connected:
            self._refresh_health_ui()

    def _on_local_clipboard_changed(self) -> None:
        if not (self._settings.link_enabled and self._settings.link_clipboard and self._link.is_connected):
            return
        clip = QApplication.clipboard()
        if clip is None:
            return
        if is_clipboard_concealed():
            return
        md = clip.mimeData()
        if md is not None and is_concealed_clipboard_formats(md.formats()):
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

    def _sync_mouse_hook(self) -> None:
        """按需挂载/卸载全局低层鼠标钩子：空闲或阻塞弹窗/修复期间彻底卸载，防止系统光标卡顿。"""
        if self._mouse_hook is None:
            return
        need = (
            not self._shutting_down
            and not self._dialog_open
            and not self._repairing
            and (
                self._mac_input_active
                or (
                    self._connected
                    and self._settings.link_enabled
                    and self._settings.link_capture_trigger == "click_and_hotkey"
                    and self._link.is_connected
                    and self._link.peer_ax_trusted
                )
            )
        )
        if need:
            self._mouse_hook.install()
        else:
            self._mouse_hook.uninstall()

    def _set_mac_capture(self, active: bool, reason: str = "") -> None:
        if active and not self._link.is_connected:
            active = False
        if active and not self._link.peer_ax_trusted:
            log("mac capture blocked: mac accessibility not trusted")
            self._show_overlay_toast(
                tr(
                    "⚠ Mac 端辅助功能权限未生效 · 请在 Mac 辅助功能中先「-」移除再重新添加 Airflow Companion",
                    "⚠ Mac Accessibility inactive · Remove (-) and re-add Airflow Companion on Mac",
                ),
                6.0,
            )
            return
        if active and self._settings.link_require_stream and not self._connected:
            log("mac capture blocked: stream not connected")
            self._show_overlay_toast(
                tr(
                    f"当前未在投屏 · 请先隔空播放连接画面后再按 {self._settings.link_toggle_key} 接管",
                    f"Not streaming · Connect AirPlay first before pressing {self._settings.link_toggle_key}",
                ),
                4.0,
            )
            return
        if self._mac_input_active == active:
            return
        self._mac_input_active = active
        self._sync_mouse_hook()
        log(f"mac capture: {active} ({reason or 'toggle'})")
        if active:
            self._capture_entered_at = time.monotonic()
            hwnd = int(self.winId())
            if hwnd:
                user32.SetForegroundWindow(hwnd)
            rect = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            pt = wintypes.POINT(max(1, rect.right // 2), max(1, rect.bottom // 2))
            user32.ClientToScreen(hwnd, ctypes.byref(pt))
            self._capture_anchor = (pt.x, pt.y)
            user32.SetCursorPos(pt.x, pt.y)
            actual = wintypes.POINT()
            if user32.GetCursorPos(ctypes.byref(actual)):
                self._capture_anchor = (actual.x, actual.y)
            _CURSOR_HIDER.hide()
        else:
            self._capture_exited_at = time.monotonic()
            if self._hook is not None:
                self._hook.release_all_held()
            if self._mouse_hook is not None:
                self._mouse_hook.release_all_buttons()
            self._link.send_release_all(sync=(reason == "shutdown"))
            _CURSOR_HIDER.restore()

        if reason in ("F4", "click", "toggle"):
            if active:
                self._show_overlay_toast(
                    tr(
                        f"Mac 控制已开启（按 {self._settings.link_toggle_key} 切回本机）",
                        f"Controlling Mac (press {self._settings.link_toggle_key} to return)",
                    ),
                    2.5,
                )
            else:
                self._show_overlay_toast(tr("已切回本机控制", "Returned to Windows"), 2.0)
        else:
            self._update_overlay()

    def _toggle_mac_capture(self) -> None:
        log(f"toggle capture ({self._settings.link_toggle_key}): "
            f"connected={self._link.is_connected} ax={self._link.peer_ax_trusted} "
            f"stream={self._connected} active={self._mac_input_active}")
        if not self._link.is_connected:
            self._show_overlay_toast(
                tr(
                    "Mac 伴侣未连接 · 请检查 Mac 顶部 Airflow 图标及「本地网络」权限",
                    "Mac Companion disconnected · Check Mac menu bar icon & Local Network permission",
                ),
                5.0,
            )
            if not self._connected:
                self._status.setText(tr(
                    f"Mac 伴侣尚未连接\n"
                    f"配对口令：{self._settings.link_token}（在 设置 → Mac 控制 打开伴侣配对或下载 .dmg）",
                    f"Mac Companion not connected\n"
                    f"Pairing Code: {self._settings.link_token} (open Settings -> Mac Control for .dmg & pairing)",
                ))
                QTimer.singleShot(4000, self._restore_idle_status)
            return
        if not self._mac_input_active and not self._link.peer_ax_trusted:
            log("mac capture blocked: mac accessibility not trusted")
            self._show_overlay_toast(
                tr(
                    "⚠ Mac 端辅助功能权限未生效 · 请在 Mac 辅助功能中先「-」移除再重新添加 Airflow Companion",
                    "⚠ Mac Accessibility inactive · Remove (-) and re-add Airflow Companion on Mac",
                ),
                6.0,
            )
            return
        if not self._mac_input_active and self._settings.link_require_stream and not self._connected:
            log("mac capture blocked: stream not connected")
            self._show_overlay_toast(
                tr(
                    f"当前未在投屏 · 请先在 Mac 隔空播放连接画面后再按 {self._settings.link_toggle_key} 接管",
                    f"Not streaming · Start AirPlay mirroring first, then press {self._settings.link_toggle_key}",
                ),
                4.0,
            )
            return
        self._set_mac_capture(not self._mac_input_active, "toggle")

    def _video_rect_in_window(self) -> tuple[int, int, int, int]:
        rect = wintypes.RECT()
        user32.GetClientRect(int(self.winId()), ctypes.byref(rect))
        return self._compute_video_rect(
            rect.right, rect.bottom, self._active_present, self._stream_size
        )

    def _launch_uxplay(self) -> None:
        exe = resolve_uxplay()
        if exe is None:
            self._status.setText(tr(
                "未找到 uxplay.exe\n请把它放到本程序同目录、uxplay\\ 子目录或 PATH 中",
                "uxplay.exe not found\nPlace it next to Airflow.exe, in uxplay\\, or in PATH",
            ))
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
        self._uxplay_ready = False
        self._uxplay_launched_at = time.monotonic()
        self._health = {}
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

        self._idle_panel.show()
        self._restore_idle_status()
        self._update_lan_ui()
        self._refresh_health_ui()
        QTimer.singleShot(45000, self._check_startup_timeout)
        if self._settings.standalone:
            QTimer.singleShot(1200, self.hide)
        else:
            self._embed_timer.start()

    def _stop_uxplay(self) -> None:
        """终止 uxplay：有可见窗口时先发 WM_CLOSE，无窗控制台进程直接终止避免主线程卡顿。"""
        proc = self._proc
        if proc and proc.state() != QProcess.ProcessState.NotRunning:
            pid = int(proc.processId())
            hwnds = find_windows_of_pid(pid) if pid else []
            has_gui = bool(hwnds) or bool(self._child_hwnd and user32.IsWindow(self._child_hwnd))
            if has_gui:
                for hwnd in hwnds:
                    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                if self._child_hwnd and user32.IsWindow(self._child_hwnd):
                    user32.PostMessageW(self._child_hwnd, WM_CLOSE, 0, 0)
                proc.terminate()
                if not proc.waitForFinished(600):
                    log("uxplay did not exit gracefully, force killing")
                    proc.kill()
                    proc.waitForFinished(300)
            else:
                proc.kill()
                proc.waitForFinished(300)
        self._proc = None
        self._child_hwnd = 0

    def restart_uxplay(self, reason: str = "") -> None:
        """设置变更后重启投屏服务。"""
        log(f"restart uxplay: {reason}")
        self._restarting = True
        try:
            self._uxplay_ready = False
            self._connected = False
            self._set_mac_capture(False, "restart")
            self._sync_mouse_hook()
            self._idle_panel.show()
            self._icon_label.show()
            self._status.show()
            self._status.setText(tr(
                "正在应用设置…\n正在重启投屏服务…",
                "Applying settings…\nRestarting AirPlay receiver…",
            ))
            self._set_pill_state("starting")
            self._stop_uxplay()
            self._link.restart_mdns_advertiser(self._settings.device_name)
            self._launch_uxplay()
        finally:
            self._restarting = False

    # ---------- 设置 ----------
    def open_settings(self) -> None:
        if self._dialog_open:
            return
        self._set_mac_capture(False, "settings")
        self._dialog_open = True
        self._sync_mouse_hook()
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
                lang_changed = old.language != new.language
                self._settings = new
                save_settings(new)
                if lang_changed:
                    set_language(new.language)
                    self._chooser = None
                    self._rebuild_tray_menu()
                self._apply_dashboard_labels()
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
                if old.force_ipv4 != new.force_ipv4:
                    import netopt
                    msg = netopt.set_ipv6_enabled(not new.force_ipv4)
                    log(f"ipv6 setting: {msg}")
                if (old.link_enabled != new.link_enabled
                        or old.link_port != new.link_port
                        or old.device_name != new.device_name):
                    self._link.stop()
                    self._ensure_link_server()
                if old.lan_share != new.lan_share or old.link_enabled != new.link_enabled:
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
            self._sync_mouse_hook()

    # ---------- 客户端类型 / 画面呈现 ----------
    def _present_mode_for(self, client_type: str) -> str:
        s = self._settings
        if client_type == "mac":
            return s.mac_mode
        if client_type == "ipad":
            return s.ipad_mode
        return "fullscreen"

    def _on_client_connected(self, model: str) -> None:
        m = model.lower()
        if m.startswith("mac"):
            self._client_type = "mac"
        elif m.startswith("ipad"):
            self._client_type = "ipad"
        else:
            self._client_type = "other"
        self._active_present = self._present_mode_for(self._client_type)
        log(f"client type: {self._client_type} ({model}) present={self._active_present}")
        self._apply_video_layout()
        if self._settings.ask_on_connect:
            self._show_chooser(model)

    def _show_chooser(self, model: str) -> None:
        if self._chooser is None:
            self._chooser = QuickChooser(self._apply_chooser_choice)
        kind = {"mac": "Mac", "ipad": "iPad"}.get(self._client_type, model)
        self._chooser.ask(
            tr(
                f"检测到 {kind} 已连接 · 本次如何在 PC 上显示？",
                f"{kind} connected · Choose PC presentation mode",
            ),
            tr(
                "镜像/扩展由 Mac 端决定，这里只决定 PC 端怎么呈现画面。\n"
                "点击按钮，或按 1 = 全屏镜像，2 = 等比缩放，3 = 扩展屏 (1:1)，回车 = 保持默认",
                "Mirror vs Extended Display is controlled on macOS; this sets how it fills the PC window.\n"
                "Click or press 1 = Fullscreen Stretch, 2 = Aspect Fit, 3 = Extended 1:1, Enter = Default",
            ),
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
            self._settings.ask_on_connect = False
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
        if mode in ("fit", "native") and stream and stream[0] > 1 and stream[1] > 1:
            sw, sh = stream
            scale = min(cw / sw, ch / sh) if mode == "fit" else min(cw / sw, ch / sh, 1.0)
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
        for h in hwnds:
            if get_window_class(h) == "SDL_app":
                return h
        for h in hwnds:
            if get_window_class(h).lower().startswith(("qt", "uxplay-windows", "gdk")):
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
            return
        if target != self._child_hwnd:
            rect = wintypes.RECT()
            if user32.GetClientRect(target, ctypes.byref(rect)):
                w, h = rect.right, rect.bottom
                if w > 1 and h > 1:
                    self._stream_size = (w, h)
            embed_sdl_window(target, int(self.winId()))
            self._child_hwnd = target
            self._port_retry_count = 0
            log(f"uxplay video window embedded: hwnd={target:#x} "
                f"class={get_window_class(target)} "
                f"stream={self._stream_size} present={self._active_present}")
            self._icon_label.hide()
            self._status.hide()
            self._lan_label.hide()
            self._lan_btn.hide()
            self._idle_panel.hide()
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
        self._sync_mouse_hook()
        if self._chooser is not None:
            self._chooser.hide()
        self._restore_idle_status()
        self._icon_label.show()
        self._status.show()
        self._idle_panel.show()
        self._update_lan_ui()
        self._refresh_health_ui()
        self._update_overlay()

    def _consume_plist_telemetry(self, data: str) -> str:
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
        if (evt["ip"]
                and not evt["ip"].startswith("127.")
                and evt["ip"] != "::1"
                and evt["ip"] != self._settings.last_client_ip):
            self._settings.last_client_ip = evt["ip"]
            save_settings(self._settings)
            log(f"client address: {evt['ip']}")
        if evt.get("ready"):
            self._uxplay_ready = True
            elapsed = max(0.0, time.monotonic() - self._uxplay_launched_at) if self._uxplay_launched_at else 0.0
            log(f"uxplay: engine ready in {elapsed:.2f}s (control_port={self._port_plan.get('control_port')})")
            self._refresh_health_ui()
            QTimer.singleShot(1200, lambda: self._run_health_check(force=True))
        if evt["dnssd_failed"]:
            self._bonjour_ok = False
            log("bonjour: dnssd register failed")
            if not self._connected:
                self._status.setText(tr(
                    "⚠ AirPlay 广播注册失败（Bonjour 服务未运行）\n"
                    "请确认 Bonjour Service 已启动，然后按 F5 重启投屏",
                    "⚠ AirPlay mDNS registration failed (Bonjour Service stopped)\n"
                    "Ensure Bonjour Service is running, then press F5 to restart",
                ))
                self._idle_panel.show()
                self._icon_label.show()
                self._status.show()
                self._refresh_health_ui()
        if evt.get("socket_failed"):
            log("uxplay: socket init failed (possible Hyper-V/WSL excluded port conflict)")
            self._uxplay_ready = False
            self._connected = False
            self._connected_at = None
            self._set_mac_capture(False, "socket failed")
            self._refresh_health_ui()
            if not self._shutting_down and not self._restarting and self._port_retry_count < 3:
                self._port_retry_count += 1
                self._port_retry_offset += 100
                self._show_overlay_toast(
                    tr(
                        "⚠ 检测到端口被系统保留（Hyper-V/WSL），正在自动切换空闲端口重启…",
                        "⚠ Port conflict detected (Hyper-V/WSL), switching to a free port range...",
                    ),
                    5.0,
                )
                QTimer.singleShot(500, lambda: self.restart_uxplay("port conflict auto-recovery"))
        if evt["model"]:
            self._on_client_connected(evt["model"])
        if not self._connected and evt["connected"]:
            self._connected = True
            self._connected_at = datetime.now()
            self._mdns_warning = ""
            log("client connected")
            self._sync_mouse_hook()
            if self._settings.connect_sound:
                self._play_connect_sound()
        if evt["disconnected"] and self._connected:
            self._on_client_disconnected()

    def _on_uxplay_error(self, error, proc) -> None:
        log(f"uxplay error: {error}")
        if self._shutting_down or proc is not self._proc:
            return
        self._uxplay_ready = False
        self._idle_panel.show()
        self._refresh_health_ui()
        if error == QProcess.ProcessError.FailedToStart:
            self._status.setText(tr(
                "uxplay 启动失败\n请确认 uxplay.exe 及其依赖（如 Bonjour）已就绪\n\n"
                "按 F1 修改设置后重试，或按 ESC / Q 退出",
                "uxplay failed to start\nEnsure uxplay.exe and Apple Bonjour are ready\n\n"
                "Press F1 for Settings, or ESC / Q to quit",
            ))

    def _on_uxplay_finished(self, exit_code: int, exit_status, proc) -> None:
        log(f"uxplay exited: code={exit_code} status={exit_status}")
        if self._shutting_down or self._restarting or proc is not self._proc:
            return
        self._proc = None
        self._uxplay_ready = False
        self._child_hwnd = 0
        self._idle_panel.show()
        self._icon_label.show()
        self._status.show()
        self._refresh_health_ui()
        hint = tr(
            "\n可检查设置面板中的参数，或查看日志定位原因",
            "\nCheck Settings or inspect Airflow.log for details",
        ) if exit_code != 0 else ""
        self._status.setText(tr(
            f"uxplay 已退出（代码 {exit_code}）{hint}\n\n"
            f"按 F1 修改设置后重新应用，或按 ESC / Q 退出",
            f"uxplay exited (code {exit_code}){hint}\n\n"
            f"Press F1 to open Settings, or ESC / Q to quit",
        ))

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
    def _load_app_pixmap(size: int = 72) -> QPixmap:
        candidates = []
        if getattr(sys, "frozen", False):
            for fname in ("app_icon.png", "app_icon.ico"):
                candidates.append(Path(sys.executable).parent / fname)
                candidates.append(Path(getattr(sys, "_MEIPASS", "")) / fname)
        for fname in ("app_icon.png", "app_icon.ico"):
            candidates.append(Path(__file__).resolve().parent / fname)
        for p in candidates:
            if p.is_file():
                pm = QPixmap(str(p))
                if not pm.isNull():
                    return pm.scaled(
                        size, size,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
        return QPixmap()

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

    def _rebuild_tray_menu(self) -> None:
        if self._tray is None:
            return
        menu = QMenu()
        menu.addAction(tr("显示主窗口", "Show Window"), self._show_from_tray)
        menu.addAction(tr("设置 (F1)", "Settings (F1)"), self.open_settings)
        menu.addAction(tr("重启投屏服务 (F5)", "Restart Receiver (F5)"), lambda: self.restart_uxplay("tray"))
        menu.addAction(
            tr("刷新 AirPlay 广播（重启 Bonjour）", "Refresh AirPlay (Restart Bonjour)"),
            lambda: self._refresh_bonjour_and_restart("tray bonjour refresh"),
        )
        menu.addSeparator()
        menu.addAction(tr("显示方式：全屏拉伸", "Presentation: Fullscreen Stretch"), lambda: self.set_present("fullscreen"))
        menu.addAction(tr("显示方式：等比缩放", "Presentation: Aspect Fit"), lambda: self.set_present("fit"))
        menu.addAction(tr("显示方式：1:1 扩展", "Presentation: Extended 1:1"), lambda: self.set_present("native"))
        menu.addAction(tr("复制 Mac 客户端下载链接", "Copy Mac Companion Link (F3)"), self._copy_lan_link)
        menu.addSeparator()
        menu.addAction(tr("退出", "Quit"), lambda: self.shutdown("tray quit"))
        self._tray.setContextMenu(menu)
        self._tray.setToolTip(tr(f"{APP_NAME} · 按 F1 设置", f"{APP_NAME} · Press F1 for Settings"))

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log("tray icon: system tray unavailable")
            return
        if self._tray is None:
            self._tray = QSystemTrayIcon(self._load_app_icon(), self)
            self._tray.activated.connect(self._on_tray_activated)
        self._rebuild_tray_menu()
        self._tray.show()
        log("tray icon shown")

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_from_tray()

    def _update_lan_ui(self) -> None:
        enabled = self._settings.link_enabled and self._settings.lan_share
        if enabled and self._lan.running and not self._shutting_down:
            url = self._lan.url()
            self._lan_label.setText(tr(
                f"Mac 伴侣下载页：{url} · 6 位配对码：{self._settings.link_token}",
                f"Mac Companion Download: {url} · Pairing Code: {self._settings.link_token}",
            ))
            self._lan_label.show()
            self._lan_btn.show()
        else:
            self._lan_label.hide()
            self._lan_btn.hide()

    def _restore_idle_status(self) -> None:
        if self._shutting_down:
            return
        if not self._uxplay_ready and not self._no_uxplay:
            self._status.setText(tr(
                "正在初始化 AirPlay 引擎与端口，完成后请从 Mac / iPad 控制中心 → 屏幕镜像连接…",
                "Initializing AirPlay engine & sockets; once ready, connect from Control Center -> Screen Mirroring…",
            ))
            return
        warn = "" if self._bonjour_ok else tr(
            "\n⚠ Apple Bonjour 未就绪", "\n⚠ Apple Bonjour is not ready"
        )
        if self._mdns_warning:
            warn += self._mdns_warning
        self._status.setText(tr(
            f"等待 iPad 投屏连接…（可在 Mac / iPad 控制中心 → 屏幕镜像选择本机）{warn}",
            f"Ready for AirPlay Screen Mirroring… (select this PC from Mac / iPad Control Center){warn}",
        ))

    def _copy_lan_link(self) -> None:
        if not self._lan.running:
            self._status.setText(tr(
                "局域网分享未开启\n请在 设置 → Mac 控制 中勾选「局域网分享」并保存",
                "LAN sharing is disabled\nEnable it under Settings -> Mac Control and save",
            ))
            QTimer.singleShot(5000, self._restore_idle_status)
            return
        url = self._lan.url()
        QApplication.clipboard().setText(url)
        log(f"lan share: copied {url}")
        self._status.setText(tr(
            f"已复制下载链接\n\n{url}\n\n"
            f"在 Mac 的浏览器地址栏输入这个网址即可一键下载 .dmg",
            f"Download Link Copied\n\n{url}\n\n"
            f"Open this URL in Safari/Chrome on your Mac to download the .dmg",
        ))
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
            self._overlay.set_text(tr(
                f"Mac 控制中{rtt}（按 {self._settings.link_toggle_key} 切回本机）",
                f"Controlling Mac{rtt} (press {self._settings.link_toggle_key} to return)",
            ))
            self._overlay.place(self._target_screen())
            if not self._overlay.isVisible():
                self._overlay.show()
            return
        s = self._settings
        state = tr("投屏中", "Streaming") if self._connected else tr("等待连接", "Waiting")
        if self._connected and self._connected_at is not None:
            secs = max(0, int((datetime.now() - self._connected_at).total_seconds()))
            state += f" {secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
        size = tr("原机", "Auto") if s.video_size == "auto" else s.video_size
        fps = tr("默认", "Default") if s.fps == 30 else str(s.fps)
        live = ""
        if self._connected and self._live_fps is not None:
            live = tr(f" · 实测 {self._live_fps:.0f}fps", f" · Live {self._live_fps:.0f}fps")
            if self._live_rtt_ms is not None:
                live += f"/{self._live_rtt_ms}ms"
        ctrl = tr(
            f" · Mac控制中({self._settings.link_toggle_key})",
            f" · Mac Control({self._settings.link_toggle_key})",
        ) if self._mac_input_active else ""
        self._overlay.set_text(
            f"{s.device_name} · {size} @ {fps}fps{live} · {state}{ctrl}")
        self._overlay.place(self._target_screen())
        if not self._overlay.isVisible():
            self._overlay.show()

    def _sync_topmost(self) -> None:
        """前台是本程序（含内嵌 uxplay 窗）时保持置顶；切到别的应用时释放置顶与 Mac 接管。"""
        if not self.isVisible():
            return
        hwnd = int(self.winId())
        if not hwnd:
            return
        fg = user32.GetForegroundWindow()
        ours = is_window_owned_by_us(fg, hwnd, self._uxplay_pid())
        if not ours and self._mac_input_active:
            if time.monotonic() - self._capture_entered_at >= 0.35:
                self._set_mac_capture(False, "window unfocused")
        if not self._settings.always_on_top:
            return
        if not ours and self._dialog_open:
            return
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
        hwnd = int(self.winId())
        ours = is_window_owned_by_us(user32.GetForegroundWindow(), hwnd, self._uxplay_pid())
        active = (self._settings.hide_cursor
                  and not self._mac_input_active
                  and self._settings.display_mode == "fullscreen"
                  and self.isVisible()
                  and ours)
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
        if self._shutting_down:
            return
        self._shutting_down = True
        log(f"shutdown: {reason or 'requested'}")
        self._embed_timer.stop()
        self._settings_timer.stop()
        self._overlay_timer.stop()
        self._cursor_timer.stop()
        self._health_timer.stop()
        if self._startup_worker is not None and self._startup_worker.isRunning():
            self._startup_worker.wait(1500)
        for w in list(self._bg_workers):
            if w.isRunning():
                w.wait(1000)
        self._bg_workers.clear()
        self._set_mac_capture(False, "shutdown")
        self._link.send_release_all(sync=True)
        if self._cursor_hidden:
            user32.SetCursor(_ARROW_CURSOR)
            self._cursor_hidden = False
        _CURSOR_HIDER.force_restore()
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
        self._link.stop()
        self._lan.stop()
        self._stop_uxplay()
        set_prevent_sleep(False)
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
    set_language(settings.language)
    if "--standalone" in sys.argv:
        settings.standalone = True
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
    if smoke_seconds is None and not no_uxplay:
        mutex = kernel32.CreateMutexW(None, False, "Global\\AirflowReceiverMutex")
        if mutex and kernel32.GetLastError() == 183:
            log("another Airflow instance is running, exit")
            return 0

    _CURSOR_HIDER.force_restore()
    set_prevent_sleep(settings.prevent_sleep)
    log(f"mode: standalone={settings.standalone} no_uxplay={no_uxplay} "
        f"smoke={smoke_seconds} display={settings.display_mode} "
        f"size={settings.video_size} quality={settings.video_quality} fps={settings.fps}")

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)

    window = ReceiverWindow(settings, no_uxplay, smoke_seconds, screenshot)
    ux_pid_fn = window._uxplay_pid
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
            vk, down, mods, keymap_preset=window._settings.link_keymap_preset
        ),
        toggle_vk_fn=lambda: TOGGLE_KEY_VK.get(window._settings.link_toggle_key, VK_F4),
        uxplay_pid_fn=ux_pid_fn,
        log_fn=log,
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
            and window._link.peer_ax_trusted
            and window._connected
            and (time.monotonic() - window._capture_exited_at >= 0.8)
        ),
        enter_capture_callback=lambda: setattr(window, "_enter_capture_requested", True),
        mouse_speed_fn=lambda: window._settings.link_mouse_speed,
        natural_scroll_fn=lambda: window._settings.link_natural_scroll,
        log_fn=log,
    )

    window.start()
    rc = app.exec()
    window.shutdown("app quit")
    return rc


if __name__ == "__main__":
    sys.exit(main())
