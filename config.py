# -*- coding: utf-8 -*-
"""配置管理：设置项定义、JSON 持久化、双语选项与开机自启动（注册表）。"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sys
import winreg
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from i18n import current_lang

APP_NAME = "Airseam"
CONFIG_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = APP_NAME

LANGUAGE_OPTIONS = [
    ("跟随系统 / Auto", "auto"),
    ("简体中文", "zh"),
    ("English", "en"),
]

# ---- 界面下拉框的候选选项（默认简体中文，供兼容直接引用；动态双语请用 localized_options） ----
VIDEO_SIZES = [
    ("原机/自动（不指定）", "auto"),
    ("1280 × 720", "1280x720"),
    ("1920 × 1080", "1920x1080"),
    ("1920 × 1200（MacBook 16:10）", "1920x1200"),
    ("2560 × 1440", "2560x1440"),
    ("3840 × 2160（4K，需高画质）", "3840x2160"),
]
VIDEO_QUALITIES = [
    ("标准（H.264）", "standard"),
    ("高（H.265，支持 4K）", "high"),
]
FPS_OPTIONS = [
    ("原机（不指定，默认 30）", 30),
    ("60", 60),
    ("90", 90),
    ("120", 120),
]
DISPLAY_MODES = [
    ("全屏", "fullscreen"),
    ("窗口", "windowed"),
]
PRESENT_MODES = [
    ("全屏镜像（拉伸铺满）", "fullscreen"),
    ("等比缩放（保持比例，完整显示）", "fit"),
    ("扩展屏（1:1 不拉伸）", "native"),
]
FLIP_MODES = [
    ("无", "none"),
    ("水平翻转", "h"),
    ("垂直翻转", "v"),
    ("旋转 180°（倒置）", "i"),
]
ROTATE_MODES = [
    ("无", "none"),
    ("顺时针 90°", "r"),
    ("逆时针 90°", "l"),
]
VIDEO_SINKS = [
    ("自动（推荐）", "auto"),
    ("D3D11（低延迟，推荐）", "d3d11videosink"),
    ("D3D12", "d3d12videosink"),
]
LINK_TRIGGERS = [
    ("点击画面自动接管 + 快捷键切换（推荐）", "click_and_hotkey"),
    ("仅快捷键切换", "hotkey"),
]
LINK_ALT_TAB_MODES = [
    ("切回 Windows 窗口（自动释放）", "windows"),
    ("切换 Mac 应用（⌘+Tab）", "mac"),
]
LINK_KEYMAP_PRESETS = [
    ("Mac 物理键位（Alt→⌘ / Win→⌥ / Ctrl→⌃，推荐）", "mac_physical"),
    ("Windows 习惯（Ctrl→⌘ / Alt→⌥ / Win→⌃）", "win_habit"),
    ("直通（Win→⌘ / Alt→⌥ / Ctrl→⌃）", "passthrough"),
]
LINK_TOGGLE_KEYS = [
    ("F4（默认）", "F4"),
    ("右 Ctrl", "RCtrl"),
    ("右 Alt", "RAlt"),
    ("Scroll Lock", "ScrollLock"),
    ("Pause", "Pause"),
]
LINK_MOUSE_SPEEDS = [
    ("0.5×（精细）", 0.5),
    ("0.75×", 0.75),
    ("1.0×（标准）", 1.0),
    ("1.25×", 1.25),
    ("1.5×", 1.5),
    ("2.0×（快速）", 2.0),
]

_OPTIONS_EN: dict[str, list[tuple[str, object]]] = {
    "language": LANGUAGE_OPTIONS,
    "video_size": [
        ("Native / Auto", "auto"),
        ("1280 × 720", "1280x720"),
        ("1920 × 1080", "1920x1080"),
        ("1920 × 1200 (MacBook 16:10)", "1920x1200"),
        ("2560 × 1440", "2560x1440"),
        ("3840 × 2160 (4K, requires High quality)", "3840x2160"),
    ],
    "video_quality": [
        ("Standard (H.264)", "standard"),
        ("High (H.265, supports 4K)", "high"),
    ],
    "fps": [
        ("Default (30 fps)", 30),
        ("60", 60),
        ("90", 90),
        ("120", 120),
    ],
    "display_mode": [
        ("Fullscreen", "fullscreen"),
        ("Windowed", "windowed"),
    ],
    "present_mode": [
        ("Fullscreen Stretch", "fullscreen"),
        ("Aspect Fit (no crop)", "fit"),
        ("Extended 1:1 (pixel-exact)", "native"),
    ],
    "flip_mode": [
        ("None", "none"),
        ("Horizontal", "h"),
        ("Vertical", "v"),
        ("Rotate 180°", "i"),
    ],
    "rotate_mode": [
        ("None", "none"),
        ("90° Clockwise", "r"),
        ("90° Counter-Clockwise", "l"),
    ],
    "video_sink": [
        ("Auto", "auto"),
        ("D3D11 (Low Latency, Recommended)", "d3d11videosink"),
        ("D3D12", "d3d12videosink"),
    ],
    "link_trigger": [
        ("Click Video + Toggle Key (Recommended)", "click_and_hotkey"),
        ("Toggle Key Only", "hotkey"),
    ],
    "link_keymap_preset": [
        ("Mac Physical Layout (Alt→⌘ / Win→⌥ / Ctrl→⌃, Recommended)", "mac_physical"),
        ("Windows Habit (Ctrl→⌘ / Alt→⌥ / Win→⌃)", "win_habit"),
        ("Passthrough (Win→⌘ / Alt→⌥ / Ctrl→⌃)", "passthrough"),
    ],
    "link_toggle_key": [
        ("F4 (Default)", "F4"),
        ("Right Ctrl", "RCtrl"),
        ("Right Alt", "RAlt"),
        ("Scroll Lock", "ScrollLock"),
        ("Pause", "Pause"),
    ],
    "link_mouse_speed": [
        ("0.5× (Precise)", 0.5),
        ("0.75×", 0.75),
        ("1.0× (Standard)", 1.0),
        ("1.25×", 1.25),
        ("1.5×", 1.5),
        ("2.0× (Fast)", 2.0),
    ],
}

_OPTIONS_ZH: dict[str, list[tuple[str, object]]] = {
    "language": LANGUAGE_OPTIONS,
    "video_size": VIDEO_SIZES,
    "video_quality": VIDEO_QUALITIES,
    "fps": FPS_OPTIONS,
    "display_mode": DISPLAY_MODES,
    "present_mode": PRESENT_MODES,
    "flip_mode": FLIP_MODES,
    "rotate_mode": ROTATE_MODES,
    "video_sink": VIDEO_SINKS,
    "link_trigger": LINK_TRIGGERS,
    "link_keymap_preset": LINK_KEYMAP_PRESETS,
    "link_toggle_key": LINK_TOGGLE_KEYS,
    "link_mouse_speed": LINK_MOUSE_SPEEDS,
}


def localized_options(kind: str) -> list[tuple[str, object]]:
    """Return localized [(label, value)] options for the active language."""
    table = _OPTIONS_ZH if current_lang() == "zh" else _OPTIONS_EN
    return list(table.get(kind, []))


_VALID = {
    "language": {"auto", "zh", "en"},
    "video_size": {v for _, v in VIDEO_SIZES},
    "video_quality": {v for _, v in VIDEO_QUALITIES},
    "display_mode": {v for _, v in DISPLAY_MODES},
    "flip_mode": {v for _, v in FLIP_MODES},
    "rotate_mode": {v for _, v in ROTATE_MODES},
    "ipad_mode": {v for _, v in PRESENT_MODES},
    "mac_mode": {v for _, v in PRESENT_MODES},
    "video_sink": {v for _, v in VIDEO_SINKS},
    "link_capture_trigger": {v for _, v in LINK_TRIGGERS},
    "link_alt_tab_mode": {v for _, v in LINK_ALT_TAB_MODES},
    "link_keymap_preset": {v for _, v in LINK_KEYMAP_PRESETS},
    "link_toggle_key": {v for _, v in LINK_TOGGLE_KEYS},
}


@dataclass
class Settings:
    r"""程序设置（持久化到 %APPDATA%\Airseam\config.json）。"""

    language: str = "auto"                  # auto | zh | en
    device_name: str = "iPad-Screen"
    video_size: str = "auto"                # auto | 1280x720 | 1920x1080 | 1920x1200 | 2560x1440 | 3840x2160
    video_quality: str = "standard"         # standard | high
    fps: int = 60                           # 30=不指定（uxplay 默认）| 60 | 90 | 120
    display_mode: str = "fullscreen"        # fullscreen | windowed
    always_on_top: bool = True
    standalone: bool = False                # 使用 uxplay 自带全屏窗口（-fs）
    auto_start: bool = False                # 开机自启动（以注册表为准）
    prevent_sleep: bool = True              # 禁止自动熄屏/系统休眠
    monitor_index: int = 0                  # 全屏使用的显示器（QGuiApplication.screens() 顺序）
    audio_enabled: bool = True              # 传输音频（关闭时给 uxplay 传 -as 0）
    legacy_ports: bool = True               # 优先使用标准 AirPlay 端口（-p，系统占用时自动切换空闲段）
    video_sink: str = "d3d11videosink"      # 视频渲染器：auto | d3d11videosink | d3d12videosink
    flip_mode: str = "none"                 # none | h | v | i
    rotate_mode: str = "none"               # none | r | l
    hide_cursor: bool = True                # 全屏投屏时闲置自动隐藏鼠标指针
    status_overlay: bool = True             # 显示投屏状态角标
    tray_enabled: bool = True               # 显示托盘图标
    minimize_to_tray: bool = False          # 关闭窗口时最小化到托盘（而不是退出）
    connect_sound: bool = True              # 客户端连上时播放提示音
    remember_window: bool = True            # 记住窗口模式的位置/大小
    window_rect: list = field(default_factory=lambda: [80, 80, 1280, 720])
    ipad_mode: str = "fullscreen"           # iPad 连接时的呈现方式：fullscreen | fit | native
    mac_mode: str = "native"                # Mac 连接时的呈现方式：fullscreen | fit | native
    ask_on_connect: bool = False            # 客户端连接时弹出快速选择窗口
    last_ip: str = ""                       # 上次运行时的局域网 IP（用于检测变化）
    last_client_ip: str = ""                # 上次连接的 iPad/Mac 地址（网络质量测量用）
    last_client_mac: str = ""               # 上次连接设备 MAC（用于查 IPv4）
    force_ipv4: bool = True                 # 关闭以太网 IPv6，强制 AirPlay 走 IPv4
    fps_telemetry: bool = True              # 启用 uxplay -FPSdata 实时帧率遥测
    link_enabled: bool = True               # Airseam Mac 伴侣（窗口级键鼠 + 剪贴板）
    link_port: int = 24810                  # Airseam Link 端口
    link_token: str = ""                    # 配对口令（空=自动生成 6 位数字）
    link_swap_ctrl_cmd: bool = False        # 旧版兼容字段
    link_clipboard: bool = True             # 启用双向剪贴板同步
    link_capture_trigger: str = "click_and_hotkey"  # click_and_hotkey | hotkey
    link_alt_tab_mode: str = "windows"              # windows | mac
    link_keymap_preset: str = "mac_physical"        # mac_physical | win_habit | passthrough
    link_toggle_key: str = "F4"                     # F4 | RCtrl | RAlt | ScrollLock | Pause
    link_mouse_speed: float = 1.0                   # 0.25 ~ 4.0
    link_natural_scroll: bool = True                # 与 Mac 触控板方向一致
    link_require_stream: bool = True                # 仅在投屏画面连接后允许接管键鼠
    lan_share: bool = False                 # 局域网分享 Mac 伴侣下载页

    def uxplay_args(self) -> list[str]:
        """把设置翻译成 uxplay 命令行参数。"""
        args = ["-n", self.device_name, "-nh"]
        if self.standalone:
            args.append("-fs")
        if self.video_quality == "high":
            args.append("-h265")
        if self.video_size != "auto":
            req_size = (
                "1920x1088"
                if (self.video_size == "1920x1080" and self.video_quality == "high")
                else self.video_size
            )
            size_arg = f"{req_size}@{self.fps}" if self.fps > 30 else req_size
            args += ["-s", size_arg]
        if self.fps != 30:
            args += ["-fps", str(self.fps)]
        if self.flip_mode in ("h", "v", "i"):
            args += ["-f", self.flip_mode.upper()]
        if self.rotate_mode in ("r", "l"):
            args += ["-r", self.rotate_mode.upper()]
        if not self.audio_enabled:
            args += ["-as", "0"]
        if self.legacy_ports:
            args.append("-p")
        if self.video_sink and self.video_sink != "auto":
            args += ["-vs", self.video_sink]
        args += ["-vsync", "no", "-nofreeze"]
        if self.fps_telemetry:
            args.append("-FPSdata")
        return args


_OLD_APP_NAMES = ("Airflow", "iPadScreenReceiver", "AirMirror")


def _migrate_old_config() -> None:
    r"""首次运行 Airseam 时，把历史版本的 config.json 迁移过来。"""
    if CONFIG_FILE.exists():
        return
    appdata = Path(os.environ.get("APPDATA", str(Path.home())))
    for old_name in _OLD_APP_NAMES:
        old = appdata / old_name / "config.json"
        if old.exists():
            try:
                CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                shutil.copy2(old, CONFIG_FILE)
            except OSError:
                pass
            return


def _cleanup_old_autostart() -> None:
    """删除历史应用名的开机自启注册表项（如果存在）。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0,
                            winreg.KEY_SET_VALUE) as key:
            for old_name in _OLD_APP_NAMES:
                try:
                    winreg.DeleteValue(key, old_name)
                except FileNotFoundError:
                    pass
    except OSError:
        pass


def _sanitize(s: Settings) -> Settings:
    """把手工编辑/旧版本配置文件里的非法值收敛到默认值。"""
    from netutil import is_lan_ipv4

    s.device_name = (s.device_name or "").strip()[:63] or "iPad-Screen"
    for name, allowed in _VALID.items():
        if getattr(s, name) not in allowed:
            setattr(s, name, getattr(Settings(), name))
    if not isinstance(s.fps, int) or isinstance(s.fps, bool) or s.fps not in (30, 60, 90, 120):
        s.fps = 60
    if not isinstance(s.monitor_index, int) or isinstance(s.monitor_index, bool) or s.monitor_index < 0:
        s.monitor_index = 0
    if (not isinstance(s.link_port, int) or isinstance(s.link_port, bool)
            or not (1024 <= s.link_port <= 65535)):
        s.link_port = 24810
    s.link_token = (s.link_token or "").strip()
    if not s.link_token:
        s.link_token = str(secrets.randbelow(900000) + 100000)
    if (isinstance(s.link_mouse_speed, bool)
            or not isinstance(s.link_mouse_speed, (int, float))
            or not (0.25 <= float(s.link_mouse_speed) <= 4.0)):
        s.link_mouse_speed = 1.0
    else:
        s.link_mouse_speed = float(s.link_mouse_speed)
    rect = s.window_rect
    if not (isinstance(rect, list) and len(rect) == 4
            and all(isinstance(v, int) and not isinstance(v, bool) for v in rect)
            and rect[2] > 200 and rect[3] > 150):
        s.window_rect = [80, 80, 1280, 720]
    if s.last_ip and not is_lan_ipv4(s.last_ip):
        s.last_ip = ""
    return s


def load_settings() -> Settings:
    """读取配置；环境变量可临时覆盖（测试/临时调整用）。"""
    _migrate_old_config()
    _cleanup_old_autostart()
    s = Settings()
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
        for f in fields(Settings):
            if f.name in data and f.name != "auto_start":
                val = data[f.name]
                cur = getattr(s, f.name)
                if isinstance(cur, bool):
                    if isinstance(val, bool):
                        setattr(s, f.name, val)
                elif isinstance(cur, float):
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        setattr(s, f.name, float(val))
                elif isinstance(cur, int):
                    if isinstance(val, int) and not isinstance(val, bool):
                        setattr(s, f.name, val)
                elif isinstance(val, type(cur)):
                    setattr(s, f.name, val)
    except (OSError, ValueError):
        pass
    if os.environ.get("UXPLAY_NAME"):
        s.device_name = os.environ["UXPLAY_NAME"]
    if os.environ.get("UXPLAY_FPS"):
        try:
            s.fps = int(os.environ["UXPLAY_FPS"])
        except ValueError:
            pass
    if os.environ.get("UXPLAY_EMBED", "1") == "0":
        s.standalone = True
    s.auto_start = is_autostart_enabled()
    return _sanitize(s)


def save_settings(s: Settings) -> None:
    """保存设置（auto_start 不入文件，以注册表为准）。"""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = asdict(s)
        data.pop("auto_start", None)
        CONFIG_FILE.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def _autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.is_file() else Path(sys.executable)
    return f'"{exe}" "{Path(sys.argv[0]).resolve()}"'


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0,
                            winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ,
                                  _autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
    except OSError:
        pass
