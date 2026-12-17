# -*- coding: utf-8 -*-
"""Win32 句柄、电源事件、防休眠、窗口内嵌与全局键鼠钩子。"""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

# ---- Win32 常量 ----
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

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
GA_ROOT = 2

WM_POWERBROADCAST = 0x0218
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012

IDC_ARROW = 32512
SPI_SETCURSORS = 0x0057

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

VK_TAB = 0x09
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_ESCAPE = 0x1B
VK_LEFT = 0x25
VK_RIGHT = 0x27
VK_Q = 0x51
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_F1 = 0x70
VK_F2 = 0x71
VK_F3 = 0x72
VK_F4 = 0x73
VK_F5 = 0x74
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5

_EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_enum_callbacks: list = []

_LowLevelHookProc = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t
)


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


# ---- Win32 ctypes 原型声明（防止 64 位句柄/指针被截断） ----
kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint]
kernel32.SetThreadExecutionState.restype = ctypes.c_uint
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

user32.EnumWindows.argtypes = [_EnumWindowsProc, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
user32.SetParent.restype = wintypes.HWND
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
shell32.ShellExecuteW.argtypes = [
    wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
    wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int,
]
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
user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, _LowLevelHookProc, wintypes.HINSTANCE, wintypes.DWORD,
]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [
    ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM,
]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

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
    32512, 32513, 32514, 32515, 32516, 32642, 32643,
    32644, 32645, 32646, 32648, 32649, 32650,
)


class _SystemCursorHider:
    """接管 Mac 期间用 1x1 透明光标替换系统光标，退出/失焦立即恢复。"""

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

    def force_restore(self) -> None:
        """无条件恢复系统默认光标，防止历史异常退出留下隐身指针。"""
        user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0)
        self._hidden = False


_CURSOR_HIDER = _SystemCursorHider()
atexit.register(_CURSOR_HIDER.restore)


_CONCEALED_CLIPBOARD_FORMATS = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "Clipboard Viewer Ignore",
)


def is_clipboard_concealed() -> bool:
    """Return True if the active Windows clipboard contains a password-manager exclusion marker."""
    try:
        for name in _CONCEALED_CLIPBOARD_FORMATS:
            fmt = user32.RegisterClipboardFormatW(name)
            if fmt and user32.IsClipboardFormatAvailable(fmt):
                return True
    except OSError:
        return False
    return False


def set_prevent_sleep(enabled: bool, log_fn=None) -> bool:
    """开启/关闭“禁止自动熄屏与系统休眠”（必须在主线程调用）。"""
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if enabled else 0)
    ok = bool(kernel32.SetThreadExecutionState(flags))
    if log_fn:
        log_fn(f"prevent sleep: {enabled} (ok={ok})")
    return ok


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
    user32.ShowWindow(child_hwnd, 5)


def is_window_owned_by_us(fg_hwnd: int, main_hwnd: int, uxplay_pid: int = 0) -> bool:
    """判断前台窗口是否属于 Airflow 主窗口、其根属主或内嵌的 uxplay 子进程。"""
    if not fg_hwnd:
        return False
    if main_hwnd and fg_hwnd == main_hwnd:
        return True
    if main_hwnd:
        root = user32.GetAncestor(fg_hwnd, GA_ROOT)
        if root and root == main_hwnd:
            return True
    if uxplay_pid:
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(wpid))
        if wpid.value == uxplay_pid:
            return True
    return False


class GlobalHotkeyHook:
    """低层键盘钩子：Airflow 热键与纯净 Mac 控制模式（内部追踪修饰键状态）。"""

    def __init__(self, target_hwnd: int, dialog_check=None, settings_callback=None,
                 uxplay_pid_fn=None, restart_callback=None, present_callback=None,
                 lan_callback=None, toggle_capture_callback=None,
                 release_capture_callback=None, capture_active_fn=None,
                 key_forward_callback=None, toggle_vk_fn=None, log_fn=None):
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
        self._toggle_vk_fn = toggle_vk_fn or (lambda: VK_F4)
        self._log_fn = log_fn or (lambda _m: None)
        self._held_vks: set[int] = set()
        self._toggle_is_down = False
        self._swallow_toggle_up = False
        self._handle = None
        self._proc = _LowLevelHookProc(self._callback)

    def _is_foreground_ours(self) -> bool:
        return is_window_owned_by_us(
            user32.GetForegroundWindow(), self._target_hwnd, self._uxplay_pid_fn()
        )

    def _held_mods(self) -> list[str]:
        """完全从内部 _held_vks 集合计算当前修饰键，避免被吞键后 GetAsyncKeyState 失真。"""
        mods: list[str] = []
        if self._held_vks & {VK_SHIFT, VK_LSHIFT, VK_RSHIFT}:
            mods.append("shift")
        if self._held_vks & {VK_CONTROL, VK_LCONTROL, VK_RCONTROL}:
            mods.append("ctrl")
        if self._held_vks & {VK_MENU, VK_LMENU, VK_RMENU}:
            mods.append("alt")
        if self._held_vks & {VK_LWIN, VK_RWIN}:
            mods.append("cmd")
        return mods

    def release_all_held(self) -> None:
        """退出 Mac 代理模式时向 Mac 补发所有已按下键位的 KeyUp，防止卡键。"""
        if not self._held_vks:
            return
        vks = list(self._held_vks)
        self._held_vks.clear()
        if self._key_forward_callback:
            for vk in vks:
                self._key_forward_callback(vk, False, [])

    @staticmethod
    def _has_other_modifier(ignore_vk: int = 0) -> bool:
        """检查是否有除 ignore_vk 外的修饰键按下。"""
        return any(
            vk != ignore_vk and (user32.GetAsyncKeyState(vk) & 0x8000)
            for vk in (VK_LCONTROL, VK_RCONTROL, VK_LMENU, VK_RMENU, VK_LWIN, VK_RWIN)
        )

    def _callback(self, n_code, w_param, l_param):
        if n_code == 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP):
            if self._dialog_check():
                return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)
            info = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
            vk = int(info.vkCode)
            is_down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
            toggle_vk = int(self._toggle_vk_fn())

            if not is_down and vk == toggle_vk and self._swallow_toggle_up:
                self._toggle_is_down = False
                self._swallow_toggle_up = False
                return 1

            if not is_down and not self._capture_active_fn() and vk in self._held_vks:
                self._held_vks.discard(vk)
                if self._key_forward_callback:
                    self._key_forward_callback(vk, False, self._held_mods())

            if self._is_foreground_ours():
                if vk == toggle_vk and self._toggle_capture_callback:
                    if is_down:
                        if self._toggle_is_down:
                            return 1
                        if self._capture_active_fn() or not self._has_other_modifier(toggle_vk):
                            self._toggle_is_down = True
                            self._swallow_toggle_up = True
                            self._toggle_capture_callback()
                            return 1
                    else:
                        self._toggle_is_down = False

                if self._capture_active_fn():
                    if is_down:
                        self._held_vks.add(vk)
                        if self._key_forward_callback:
                            self._key_forward_callback(vk, True, self._held_mods())
                        return 1
                    if vk in self._held_vks:
                        self._held_vks.discard(vk)
                        if self._key_forward_callback:
                            self._key_forward_callback(vk, False, self._held_mods())
                        return 1
                    return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)

                if is_down and not self._has_other_modifier():
                    if vk == VK_F1 and self._settings_callback:
                        self._settings_callback()
                        return 1
                    if vk == VK_F5 and self._restart_callback:
                        self._restart_callback()
                        return 1
                    if vk == VK_F2 and self._present_callback:
                        self._present_callback()
                        return 1
                    if vk == VK_F3 and self._lan_callback:
                        self._lan_callback()
                        return 1
                    if vk in (VK_ESCAPE, VK_Q):
                        user32.PostMessageW(self._target_hwnd, WM_CLOSE, 0, 0)
                        return 1
        return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)

    def install(self) -> bool:
        if self._handle:
            return True
        self._cached_fg_hwnd = 0
        self._handle = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        ok = bool(self._handle)
        self._log_fn(f"global hotkey hook installed: {ok}")
        return ok

    def uninstall(self) -> None:
        if self._handle:
            user32.UnhookWindowsHookEx(self._handle)
            self._handle = None


class GlobalMouseHook:
    """低层鼠标钩子：方案 A 相对位移锁定转发 + 点击画面自动接管。"""

    def __init__(self, target_hwnd: int, dialog_check, capture_active_fn,
                 uxplay_pid_fn, video_rect_fn, link_server,
                 anchor_fn, click_capture_fn, enter_capture_callback,
                 mouse_speed_fn=None, natural_scroll_fn=None,
                 normalize_point_fn=None, log_fn=None):
        self._target_hwnd = target_hwnd
        self._dialog_check = dialog_check
        self._capture_active_fn = capture_active_fn
        self._uxplay_pid_fn = uxplay_pid_fn
        self._video_rect_fn = video_rect_fn
        self._link = link_server
        self._anchor_fn = anchor_fn
        self._click_capture_fn = click_capture_fn
        self._enter_capture_callback = enter_capture_callback
        self._mouse_speed_fn = mouse_speed_fn or (lambda: 1.0)
        self._natural_scroll_fn = natural_scroll_fn or (lambda: True)
        if normalize_point_fn is None:
            from link_protocol import normalize_point as normalize_point_fn
        self._normalize_point = normalize_point_fn
        self._log_fn = log_fn or (lambda _m: None)
        self._held_buttons: set[str] = set()
        self._swallow_click_up = False
        self._cached_fg_hwnd: int = 0
        self._cached_fg_ours: bool = False
        self._handle = None
        self._proc = _LowLevelHookProc(self._callback)

    def release_all_buttons(self) -> None:
        """退出接管或窗口关闭时释放所有仍按住的鼠标键。"""
        self._cached_fg_hwnd = 0
        if not self._held_buttons:
            return
        buttons = list(self._held_buttons)
        self._held_buttons.clear()
        for btn in buttons:
            self._link.send_mouse_button_rel(btn, False)

    def _is_foreground_ours(self) -> bool:
        fg = user32.GetForegroundWindow()
        if fg and fg == self._cached_fg_hwnd:
            return self._cached_fg_ours
        ours = is_window_owned_by_us(fg, self._target_hwnd, self._uxplay_pid_fn())
        self._cached_fg_hwnd = int(fg) if fg else 0
        self._cached_fg_ours = ours
        return ours

    def _callback(self, n_code, w_param, l_param):
        if n_code == 0 and not self._dialog_check() and self._is_foreground_ours():
            info = ctypes.cast(l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
            if (info.flags & 0x01) == 0:
                if w_param == WM_LBUTTONUP and self._swallow_click_up:
                    self._swallow_click_up = False
                    return 1
                if self._capture_active_fn():
                    if w_param == WM_MOUSEMOVE:
                        ax, ay = self._anchor_fn()
                        dx = info.pt.x - ax
                        dy = info.pt.y - ay
                        if dx or dy:
                            speed = float(self._mouse_speed_fn())
                            self._link.send_mouse_delta(dx * speed, dy * speed)
                        return 1
                    btn_map = {
                        WM_LBUTTONDOWN: ("left", True),
                        WM_LBUTTONUP: ("left", False),
                        WM_RBUTTONDOWN: ("right", True),
                        WM_RBUTTONUP: ("right", False),
                        WM_MBUTTONDOWN: ("middle", True),
                        WM_MBUTTONUP: ("middle", False),
                    }
                    if w_param in btn_map:
                        btn, down = btn_map[w_param]
                        if down:
                            self._held_buttons.add(btn)
                            self._link.send_mouse_button_rel(btn, True)
                            return 1
                        if btn in self._held_buttons:
                            self._held_buttons.discard(btn)
                            self._link.send_mouse_button_rel(btn, False)
                            return 1
                        return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)
                    if w_param == WM_MOUSEWHEEL:
                        delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                        sign = 1 if self._natural_scroll_fn() else -1
                        self._link.send_mouse_scroll(0, sign * int(delta / 3))
                        return 1
                    if w_param == WM_MOUSEHWHEEL:
                        delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                        sign = 1 if self._natural_scroll_fn() else -1
                        self._link.send_mouse_scroll(sign * int(delta / 3), 0)
                        return 1
                elif w_param == WM_LBUTTONDOWN and self._click_capture_fn():
                    origin = wintypes.POINT(0, 0)
                    user32.ClientToScreen(self._target_hwnd, ctypes.byref(origin))
                    cx = info.pt.x - origin.x
                    cy = info.pt.y - origin.y
                    vx, vy, vw, vh = self._video_rect_fn()
                    if self._normalize_point(cx, cy, vx, vy, vw, vh) is not None:
                        self._swallow_click_up = True
                        self._enter_capture_callback()
                        return 1
        return user32.CallNextHookEx(self._handle, n_code, w_param, l_param)

    def install(self) -> bool:
        if self._handle:
            return True
        self._cached_fg_hwnd = 0
        self._handle = user32.SetWindowsHookExW(
            WH_MOUSE_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        ok = bool(self._handle)
        self._log_fn(f"global mouse hook installed: {ok}")
        return ok

    def uninstall(self) -> None:
        if self._handle:
            user32.UnhookWindowsHookEx(self._handle)
            self._handle = None
