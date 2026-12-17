# -*- coding: utf-8 -*-
"""设置对话框：视频、显示、Mac 控制、常规与系统语言（支持简中 / English）。"""

from __future__ import annotations

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QTabWidget,
    QVBoxLayout, QWidget,
)

from config import (
    APP_NAME,
    LANGUAGE_OPTIONS,
    Settings,
    localized_options,
)
from i18n import tr

_DARK_QSS = """
QDialog { background-color: #202020; color: #e0e0e0; }
QLabel { color: #e0e0e0; }
QLineEdit, QComboBox {
    background-color: #2d2d2d; color: #e0e0e0; border: 1px solid #444;
    border-radius: 4px; padding: 4px 6px; min-height: 20px;
}
QComboBox QAbstractItemView {
    background-color: #2d2d2d; color: #e0e0e0; selection-background-color: #3d5afe;
}
QCheckBox { color: #e0e0e0; spacing: 6px; }
QTabWidget::pane { border: 1px solid #3a3a3a; }
QTabBar::tab { background: #2a2a2a; color: #c0c0c0; padding: 6px 16px; border: 1px solid #3a3a3a; }
QTabBar::tab:selected { background: #3d5afe; color: white; }
QPushButton {
    background-color: #3a3a3a; color: #e0e0e0; border: 1px solid #555;
    border-radius: 4px; padding: 5px 14px;
}
QPushButton:hover { background-color: #4a4a4a; }
QPushButton:default { background-color: #3d5afe; border: none; }
QToolTip { background-color: #2d2d2d; color: #e0e0e0; border: 1px solid #555; }
"""

_ACTIVE_TASKS: set["_BgTask"] = set()


class _BgTask(QThread):
    """后台任务线程（避免网络测速/诊断阻塞设置界面）。"""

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


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None, *, version: str = "",
                 uxplay_path: str = "", log_file: str = "", lan_url: str = "",
                 is_streaming: bool = False, link_status: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr(f"{APP_NAME} · 设置", f"{APP_NAME} · Settings"))
        self.setModal(True)
        self.setMinimumWidth(540)
        self.setStyleSheet(_DARK_QSS)
        self._settings = settings
        self._is_streaming = is_streaming
        self._lan_url = lan_url
        self._closed = False

        tabs = QTabWidget(self)

        # ---------------- 视频 / Video ----------------
        video_tab = QWidget()
        vform = QFormLayout(video_tab)
        vform.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.size_combo = QComboBox()
        for label, val in localized_options("video_size"):
            self.size_combo.addItem(label, val)
        idx = self.size_combo.findData(settings.video_size)
        self.size_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.size_combo.setToolTip(tr(
            "向 iPad / Mac 请求的 AirPlay 分辨率（实际输出仍由发送端协商）；4K 需配合高画质 (H.265)。",
            "Preferred AirPlay resolution (4K requires High / H.265)."))
        self.size_combo.currentIndexChanged.connect(self._on_size_changed)

        self.quality_combo = QComboBox()
        for label, val in localized_options("video_quality"):
            self.quality_combo.addItem(label, val)
        idx = self.quality_combo.findData(settings.video_quality)
        self.quality_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.quality_combo.setToolTip(tr(
            "高画质会启用 H.265 编码支持，适用于 2K/4K 画面。",
            "High enables H.265 support for 2K/4K mirroring."))

        self.fps_combo = QComboBox()
        for label, val in localized_options("fps"):
            self.fps_combo.addItem(label, val)
        idx = self.fps_combo.findData(settings.fps)
        self.fps_combo.setCurrentIndex(idx if idx >= 0 else 1)
        self.fps_combo.setToolTip(tr("目标帧率上限（由发送端与网络实时协商）。", "Target max FPS."))

        self.audio_check = QCheckBox(tr("传输音频（声音同步到本机）", "Stream AirPlay audio to PC"))
        self.audio_check.setChecked(settings.audio_enabled)

        self.legacy_check = QCheckBox(tr(
            "使用固定端口模式（系统 Hyper-V/WSL 占用时自动切换空闲端口）",
            "Use fixed AirPlay ports (auto-avoids Hyper-V/WSL reserved ranges)"))
        self.legacy_check.setChecked(settings.legacy_ports)

        self.telemetry_check = QCheckBox(tr(
            "在状态角标显示实时帧率与延迟",
            "Show live FPS & RTT telemetry in overlay"))
        self.telemetry_check.setChecked(settings.fps_telemetry)

        self.flip_combo = QComboBox()
        for label, val in localized_options("flip_mode"):
            self.flip_combo.addItem(label, val)
        idx = self.flip_combo.findData(settings.flip_mode)
        self.flip_combo.setCurrentIndex(idx if idx >= 0 else 0)

        self.rotate_combo = QComboBox()
        for label, val in localized_options("rotate_mode"):
            self.rotate_combo.addItem(label, val)
        idx = self.rotate_combo.findData(settings.rotate_mode)
        self.rotate_combo.setCurrentIndex(idx if idx >= 0 else 0)

        self.sink_combo = QComboBox()
        for label, val in localized_options("video_sink"):
            self.sink_combo.addItem(label, val)
        idx_sink = self.sink_combo.findData(settings.video_sink)
        self.sink_combo.setCurrentIndex(idx_sink if idx_sink >= 0 else 1)
        self.sink_combo.setToolTip(tr(
            "D3D11 交换链队列更短、延迟更低；如遇画面异常可切为自动或 D3D12。",
            "D3D11 offers lower frame queueing latency than D3D12."))

        vform.addRow(tr("视频尺寸：", "Resolution:"), self.size_combo)
        vform.addRow(tr("视频画质：", "Quality:"), self.quality_combo)
        vform.addRow(tr("帧率：", "FPS:"), self.fps_combo)
        vform.addRow(tr("渲染器：", "Renderer:"), self.sink_combo)
        vform.addRow("", self.audio_check)
        vform.addRow("", self.legacy_check)
        vform.addRow("", self.telemetry_check)
        vform.addRow(tr("翻转：", "Flip:"), self.flip_combo)
        vform.addRow(tr("旋转：", "Rotate:"), self.rotate_combo)
        hint = QLabel(tr("修改视频设置后会自动重启投屏服务", "Video changes restart the AirPlay receiver"))
        hint.setStyleSheet("color:#888; font-size:12px;")
        vform.addRow("", hint)

        # ---------------- 显示 / Display ----------------
        display_tab = QWidget()
        dform = QFormLayout(display_tab)
        dform.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.mode_combo = QComboBox()
        for label, val in localized_options("display_mode"):
            self.mode_combo.addItem(label, val)
        idx = self.mode_combo.findData(settings.display_mode)
        self.mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)

        self.monitor_combo = QComboBox()
        self._screens = QGuiApplication.screens()
        for i, scr in enumerate(self._screens):
            g = scr.geometry()
            label = tr(
                f"显示器 {i + 1}（{g.width()} × {g.height()}）" + (" · 主显示器" if i == 0 else ""),
                f"Display {i + 1} ({g.width()} × {g.height()})" + (" · Primary" if i == 0 else ""),
            )
            self.monitor_combo.addItem(label, i)
        idx = self.monitor_combo.findData(settings.monitor_index)
        self.monitor_combo.setCurrentIndex(idx if idx >= 0 else 0)

        self.top_check = QCheckBox(tr("窗口总在最前", "Always on top (windowed mode)"))
        self.top_check.setChecked(settings.always_on_top)
        self.top_check.setEnabled(settings.display_mode == "windowed")

        self.remember_check = QCheckBox(tr("记住窗口模式的位置和大小", "Remember window size and position"))
        self.remember_check.setChecked(settings.remember_window)

        self.standalone_check = QCheckBox(tr("使用独立全屏视频窗（不内嵌）", "Standalone video window (unembedded)"))
        self.standalone_check.setChecked(settings.standalone)

        self.ipad_mode_combo = QComboBox()
        for label, val in localized_options("present_mode"):
            self.ipad_mode_combo.addItem(label, val)
        idx = self.ipad_mode_combo.findData(settings.ipad_mode)
        self.ipad_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)

        self.mac_mode_combo = QComboBox()
        for label, val in localized_options("present_mode"):
            self.mac_mode_combo.addItem(label, val)
        idx = self.mac_mode_combo.findData(settings.mac_mode)
        self.mac_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)

        self.ask_check = QCheckBox(tr("客户端连接时弹出快速选择窗口", "Ask layout mode when device connects"))
        self.ask_check.setChecked(settings.ask_on_connect)

        self.cursor_check = QCheckBox(tr("全屏时闲置自动隐藏鼠标指针", "Auto-hide idle cursor in fullscreen"))
        self.cursor_check.setChecked(settings.hide_cursor)

        self.overlay_check = QCheckBox(tr("显示投屏状态角标", "Show status overlay badge"))
        self.overlay_check.setChecked(settings.status_overlay)

        dform.addRow(tr("显示模式：", "Display mode:"), self.mode_combo)
        dform.addRow(tr("显示器：", "Monitor:"), self.monitor_combo)
        dform.addRow("", self.top_check)
        dform.addRow("", self.remember_check)
        dform.addRow("", self.standalone_check)
        dform.addRow(tr("iPad 画面呈现：", "iPad layout:"), self.ipad_mode_combo)
        dform.addRow(tr("Mac 画面呈现：", "Mac layout:"), self.mac_mode_combo)
        dform.addRow("", self.ask_check)
        dform.addRow("", self.cursor_check)
        dform.addRow("", self.overlay_check)

        # ---------------- Mac 控制 / Mac Control ----------------
        mac_tab = QWidget()
        kform = QFormLayout(mac_tab)
        kform.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.link_check = QCheckBox(tr(
            "启用 Airseam Mac 伴侣（窗口级键鼠操控 + 双向剪贴板）",
            "Enable Airseam Mac Companion (keyboard, mouse & clipboard)"))
        self.link_check.setChecked(settings.link_enabled)

        self.link_clip_check = QCheckBox(tr(
            "开启 Windows ↔ Mac 双向剪贴板同步",
            "Two-way clipboard sync (Windows ↔ Mac)"))
        self.link_clip_check.setChecked(settings.link_clipboard)

        self.natural_scroll_check = QCheckBox(tr(
            "滚轮自然滚动（与 Mac 触控板方向一致）",
            "Natural scrolling (matches macOS trackpad)"))
        self.natural_scroll_check.setChecked(settings.link_natural_scroll)

        self.require_stream_check = QCheckBox(tr(
            "仅在投屏画面连接后允许接管键鼠（防误触盲控）",
            "Only allow Mac control while AirPlay stream is active"))
        self.require_stream_check.setChecked(settings.link_require_stream)

        self.keymap_combo = QComboBox()
        for label, val in localized_options("link_keymap_preset"):
            self.keymap_combo.addItem(label, val)
        self.keymap_combo.setCurrentIndex(
            max(0, self.keymap_combo.findData(settings.link_keymap_preset))
        )

        self.toggle_key_combo = QComboBox()
        for label, val in localized_options("link_toggle_key"):
            self.toggle_key_combo.addItem(label, val)
        self.toggle_key_combo.setCurrentIndex(
            max(0, self.toggle_key_combo.findData(settings.link_toggle_key))
        )

        self.trigger_combo = QComboBox()
        for label, val in localized_options("link_trigger"):
            self.trigger_combo.addItem(label, val)
        self.trigger_combo.setCurrentIndex(
            max(0, self.trigger_combo.findData(settings.link_capture_trigger))
        )

        self.speed_combo = QComboBox()
        for label, val in localized_options("link_mouse_speed"):
            self.speed_combo.addItem(label, val)
        idx_spd = self.speed_combo.findData(settings.link_mouse_speed)
        self.speed_combo.setCurrentIndex(idx_spd if idx_spd >= 0 else 2)

        self.link_status_label = QLabel(
            link_status or tr(
                f"伴侣端口：{settings.link_port} · 等待 Mac 伴侣连接",
                f"Companion port: {settings.link_port} · Waiting for Mac Companion",
            )
        )
        self.link_status_label.setStyleSheet("color:#7dd3fc; font-size:12px;")
        self.link_status_label.setWordWrap(True)

        self.link_token_label = QLabel(tr(
            f"6 位配对口令：{settings.link_token}（Mac 伴侣首次配对用，鼠标可选中复制）",
            f"6-digit Pairing Code: {settings.link_token} (for first-time Mac Companion pairing)",
        ))
        self.link_token_label.setStyleSheet("color:#a5f3fc; font-size:12px; font-weight:600;")
        self.link_token_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.lan_check = QCheckBox(tr(
            "局域网下载页（允许 Mac 浏览器打开下载 .dmg 并查看配对码）",
            "LAN download portal (serve Mac .dmg & pairing code over Wi-Fi)"))
        self.lan_check.setChecked(settings.lan_share)
        self.lan_check.setEnabled(settings.link_enabled)
        self.link_check.toggled.connect(lambda checked: self.lan_check.setEnabled(checked))

        self.lan_url = QLabel(lan_url or tr(
            "勾选「局域网下载页」并保存后，主界面会显示网址（按 F3 可复制）",
            "Enable LAN download portal and save to view URL here (or press F3)",
        ))
        self.lan_url.setStyleSheet("color:#7dd3fc; font-size:12px;")
        self.lan_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lan_url.setWordWrap(True)

        lan_row = QHBoxLayout()
        copy_btn = QPushButton(tr("复制网址", "Copy URL"))
        copy_btn.clicked.connect(self._copy_lan_url)
        lan_row.addWidget(self.lan_url, 1)
        lan_row.addWidget(copy_btn)

        kform.addRow("", self.link_check)
        kform.addRow("", self.link_clip_check)
        kform.addRow("", self.natural_scroll_check)
        kform.addRow("", self.require_stream_check)
        kform.addRow(tr("修饰键映射：", "Keymap preset:"), self.keymap_combo)
        kform.addRow(tr("本机/Mac 切换键：", "Toggle key:"), self.toggle_key_combo)
        kform.addRow(tr("接管触发方式：", "Capture trigger:"), self.trigger_combo)
        kform.addRow(tr("鼠标灵敏度：", "Pointer speed:"), self.speed_combo)
        kform.addRow("", self.link_status_label)
        kform.addRow("", self.link_token_label)
        kform.addRow("", self.lan_check)
        kform.addRow("", lan_row)

        # ---------------- 常规 / General ----------------
        general_tab = QWidget()
        gform = QFormLayout(general_tab)
        gform.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.name_edit = QLineEdit(settings.device_name)
        self.name_edit.setMaxLength(63)

        self.lang_combo = QComboBox()
        for label, val in LANGUAGE_OPTIONS:
            self.lang_combo.addItem(label, val)
        idx_lang = self.lang_combo.findData(settings.language)
        self.lang_combo.setCurrentIndex(idx_lang if idx_lang >= 0 else 0)

        self.autostart_check = QCheckBox(tr("登录 Windows 时自动启动", "Launch at Windows sign-in"))
        self.autostart_check.setChecked(settings.auto_start)

        self.sleep_check = QCheckBox(tr("投屏期间禁止自动熄屏与休眠（推荐）", "Prevent display sleep while running"))
        self.sleep_check.setChecked(settings.prevent_sleep)

        self.tray_check = QCheckBox(tr("显示系统托盘图标", "Show system tray icon"))
        self.tray_check.setChecked(settings.tray_enabled)

        self.minimize_check = QCheckBox(tr("关闭窗口时最小化到托盘", "Minimize to tray on close"))
        self.minimize_check.setChecked(settings.minimize_to_tray)

        self.sound_check = QCheckBox(tr("客户端连上时播放提示音", "Play chime on AirPlay connect"))
        self.sound_check.setChecked(settings.connect_sound)

        self.ipv4_check = QCheckBox(tr("强制 IPv4（关闭以太网 IPv6，避免前缀变化断连）", "Force IPv4 (disable Ethernet IPv6)"))
        self.ipv4_check.setChecked(settings.force_ipv4)

        about = QLabel(tr(
            f"版本：{version or 'dev'}\n日志：{log_file}\n配置：%APPDATA%\\{APP_NAME}\\config.json",
            f"Version: {version or 'dev'}\nLog: {log_file}\nConfig: %APPDATA%\\{APP_NAME}\\config.json",
        ))
        about.setStyleSheet("color:#999; font-size:12px;")
        about.setWordWrap(True)

        self._net_btn = QPushButton(tr("测网络质量", "Ping Mac"))
        self._net_btn.clicked.connect(self._test_network)
        self._tune_btn = QPushButton(tr("网络优化（需管理员）", "Tune NIC (Admin)"))
        self._tune_btn.clicked.connect(self._apply_net_tuning)
        self._diag_btn = QPushButton(tr("网络诊断", "Diagnostics"))
        self._diag_btn.clicked.connect(self._diagnose)

        net_row = QHBoxLayout()
        net_row.addWidget(self._net_btn)
        net_row.addWidget(self._tune_btn)
        net_row.addWidget(self._diag_btn)
        net_row.addStretch(1)

        gform.addRow(tr("设备名称：", "Device name:"), self.name_edit)
        gform.addRow(tr("界面语言：", "Language:"), self.lang_combo)
        gform.addRow("", self.autostart_check)
        gform.addRow("", self.sleep_check)
        gform.addRow("", self.tray_check)
        gform.addRow("", self.minimize_check)
        gform.addRow("", self.sound_check)
        gform.addRow("", self.ipv4_check)
        gform.addRow("", net_row)
        gform.addRow("", about)

        tabs.addTab(video_tab, tr("视频", "Video"))
        tabs.addTab(display_tab, tr("显示", "Display"))
        tabs.addTab(mac_tab, tr("Mac 控制", "Mac Control"))
        tabs.addTab(general_tab, tr("常规", "General"))

        # ---------------- 按钮 / Buttons ----------------
        btn_row = QHBoxLayout()
        reset_btn = QPushButton(tr("恢复默认", "Reset Defaults"))
        reset_btn.clicked.connect(self._reset_defaults)
        btn_box = QDialogButtonBox()
        btn_box.addButton(tr("保存并应用", "Save & Apply"), QDialogButtonBox.ButtonRole.AcceptRole)
        btn_box.addButton(tr("取消", "Cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        btn_box.accepted.connect(self.accept)
        btn_box.rejected.connect(self.reject)
        btn_row.addWidget(reset_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_box)

        root = QVBoxLayout(self)
        root.addWidget(tabs)
        root.addLayout(btn_row)

    # ---------------- 交互逻辑 ----------------
    def done(self, result: int) -> None:
        self._closed = True
        super().done(result)

    def _run_bg(self, btn: QPushButton, busy_text: str, fn, on_done) -> None:
        idle_text = btn.text()
        btn.setEnabled(False)
        btn.setText(busy_text)
        task = _BgTask(fn)
        _ACTIVE_TASKS.add(task)

        def _finish(res) -> None:
            _ACTIVE_TASKS.discard(task)
            task.wait(1000)
            task.deleteLater()
            if self._closed:
                return
            btn.setEnabled(True)
            btn.setText(idle_text)
            on_done(res)

        task.done.connect(_finish)
        task.start()

    def _on_size_changed(self, _idx: int) -> None:
        if self.size_combo.currentData() == "3840x2160":
            self.quality_combo.setCurrentIndex(self.quality_combo.findData("high"))

    def _on_mode_changed(self, _idx: int) -> None:
        self.top_check.setEnabled(self.mode_combo.currentData() == "windowed")

    def _test_network(self) -> None:
        import netopt
        ip = self._settings.last_client_ip
        if not ip:
            QMessageBox.information(
                self, tr("网络质量", "Network Quality"),
                tr("尚未记录到 Mac 地址，请先连接一次投屏后再测。",
                   "No Mac client IP recorded yet. Mirror once first."))
            return
        mac = self._settings.last_client_mac
        streaming = self._is_streaming

        def _work():
            return netopt.format_link(netopt.diagnose_link(ip, mac, streaming=streaming))

        self._run_bg(
            self._net_btn,
            tr("测量中…", "Testing…"),
            _work,
            lambda res: QMessageBox.information(
                self, tr("网络质量", "Network Quality"),
                tr(f"测量失败：{res}", f"Test failed: {res}") if isinstance(res, Exception) else str(res),
            ),
        )

    def _apply_net_tuning(self) -> None:
        import netopt
        if QMessageBox.question(
            self, tr("网络优化", "Network Tuning"),
            tr("将关闭物理网卡节能 / 中断节流 / 流控，并优化 Windows UDP 网络栈（需要管理员权限）。\n\n继续吗？",
               "Disable NIC Energy-Efficient Ethernet, Interrupt Moderation & Flow Control and tune Windows UDP?\n(Requires Administrator prompt)"),
        ) != QMessageBox.StandardButton.Yes:
            return

        self._run_bg(
            self._tune_btn,
            tr("优化中…", "Tuning…"),
            netopt.apply_tuning,
            lambda res: QMessageBox.information(
                self, tr("网络优化", "Network Tuning"),
                tr(f"优化失败：{res}", f"Tuning failed: {res}") if isinstance(res, Exception) else str(res),
            ),
        )

    def _diagnose(self) -> None:
        import netdiag
        self._run_bg(
            self._diag_btn,
            tr("诊断中…", "Checking…"),
            netdiag.diagnose,
            lambda res: QMessageBox.information(
                self, tr("网络诊断", "Network Diagnostics"),
                tr(f"诊断失败：{res}", f"Diagnostics failed: {res}") if isinstance(res, Exception) else str(res),
            ),
        )

    def _copy_lan_url(self) -> None:
        text = self.lan_url.text().strip()
        if text.startswith("http"):
            QApplication.clipboard().setText(text)
            QMessageBox.information(self, tr("已复制", "Copied"), text)
        else:
            QMessageBox.information(
                self, tr("局域网下载页", "LAN Portal"),
                tr("请先勾选「局域网下载页」并点「保存并应用」。",
                   "Enable 'LAN download portal' and click 'Save & Apply' first."))

    def _reset_defaults(self) -> None:
        d = Settings()
        self.size_combo.setCurrentIndex(self.size_combo.findData(d.video_size))
        self.quality_combo.setCurrentIndex(self.quality_combo.findData(d.video_quality))
        self.fps_combo.setCurrentIndex(self.fps_combo.findData(d.fps))
        self.sink_combo.setCurrentIndex(max(0, self.sink_combo.findData(d.video_sink)))
        self.audio_check.setChecked(d.audio_enabled)
        self.legacy_check.setChecked(d.legacy_ports)
        self.telemetry_check.setChecked(d.fps_telemetry)
        self.flip_combo.setCurrentIndex(self.flip_combo.findData(d.flip_mode))
        self.rotate_combo.setCurrentIndex(self.rotate_combo.findData(d.rotate_mode))
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(d.display_mode))
        self.monitor_combo.setCurrentIndex(self.monitor_combo.findData(0))
        self.top_check.setChecked(d.always_on_top)
        self.remember_check.setChecked(d.remember_window)
        self.standalone_check.setChecked(d.standalone)
        self.cursor_check.setChecked(d.hide_cursor)
        self.overlay_check.setChecked(d.status_overlay)
        self.ipad_mode_combo.setCurrentIndex(self.ipad_mode_combo.findData(d.ipad_mode))
        self.mac_mode_combo.setCurrentIndex(self.mac_mode_combo.findData(d.mac_mode))
        self.ask_check.setChecked(d.ask_on_connect)
        self.name_edit.setText(d.device_name)
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(d.language)))
        self.autostart_check.setChecked(d.auto_start)
        self.sleep_check.setChecked(d.prevent_sleep)
        self.tray_check.setChecked(d.tray_enabled)
        self.minimize_check.setChecked(d.minimize_to_tray)
        self.sound_check.setChecked(d.connect_sound)
        self.link_check.setChecked(d.link_enabled)
        self.link_clip_check.setChecked(d.link_clipboard)
        self.natural_scroll_check.setChecked(d.link_natural_scroll)
        self.require_stream_check.setChecked(d.link_require_stream)
        self.keymap_combo.setCurrentIndex(max(0, self.keymap_combo.findData(d.link_keymap_preset)))
        self.toggle_key_combo.setCurrentIndex(max(0, self.toggle_key_combo.findData(d.link_toggle_key)))
        self.trigger_combo.setCurrentIndex(max(0, self.trigger_combo.findData(d.link_capture_trigger)))
        self.speed_combo.setCurrentIndex(max(0, self.speed_combo.findData(d.link_mouse_speed)))
        self.ipv4_check.setChecked(d.force_ipv4)
        self.lan_check.setChecked(d.lan_share)

    def result_settings(self) -> Settings:
        """读取对话框当前值（保留运行期记录字段）。"""
        s = Settings()
        s.language = self.lang_combo.currentData() or "auto"
        s.device_name = self.name_edit.text().strip() or "iPad-Screen"
        s.video_size = self.size_combo.currentData()
        s.video_quality = self.quality_combo.currentData()
        s.fps = self.fps_combo.currentData()
        s.video_sink = self.sink_combo.currentData() or "d3d11videosink"
        s.force_ipv4 = self.ipv4_check.isChecked()
        s.last_client_ip = self._settings.last_client_ip
        s.last_client_mac = self._settings.last_client_mac
        s.last_ip = self._settings.last_ip
        s.window_rect = list(self._settings.window_rect)
        s.audio_enabled = self.audio_check.isChecked()
        s.legacy_ports = self.legacy_check.isChecked()
        s.fps_telemetry = self.telemetry_check.isChecked()
        s.flip_mode = self.flip_combo.currentData()
        s.rotate_mode = self.rotate_combo.currentData()
        s.display_mode = self.mode_combo.currentData()
        s.monitor_index = self.monitor_combo.currentData() or 0
        s.always_on_top = self.top_check.isChecked()
        s.remember_window = self.remember_check.isChecked()
        s.standalone = self.standalone_check.isChecked()
        s.hide_cursor = self.cursor_check.isChecked()
        s.status_overlay = self.overlay_check.isChecked()
        s.ipad_mode = self.ipad_mode_combo.currentData()
        s.mac_mode = self.mac_mode_combo.currentData()
        s.ask_on_connect = self.ask_check.isChecked()
        s.auto_start = self.autostart_check.isChecked()
        s.prevent_sleep = self.sleep_check.isChecked()
        s.tray_enabled = self.tray_check.isChecked()
        s.minimize_to_tray = self.minimize_check.isChecked()
        s.connect_sound = self.sound_check.isChecked()
        s.link_enabled = self.link_check.isChecked()
        s.link_clipboard = self.link_clip_check.isChecked()
        s.link_natural_scroll = self.natural_scroll_check.isChecked()
        s.link_require_stream = self.require_stream_check.isChecked()
        s.link_keymap_preset = self.keymap_combo.currentData() or "mac_physical"
        s.link_toggle_key = self.toggle_key_combo.currentData() or "F4"
        s.link_capture_trigger = self.trigger_combo.currentData() or "click_and_hotkey"
        s.link_mouse_speed = float(self.speed_combo.currentData() or 1.0)
        s.link_swap_ctrl_cmd = self._settings.link_swap_ctrl_cmd
        s.link_alt_tab_mode = self._settings.link_alt_tab_mode
        s.link_port = self._settings.link_port
        s.link_token = self._settings.link_token
        s.lan_share = self.lan_check.isChecked()
        return s
