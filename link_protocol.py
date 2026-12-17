# -*- coding: utf-8 -*-
"""Airflow Link protocol: JSON-line framing and Windows VK -> macOS CGKeyCode mapping."""

from __future__ import annotations

import json

DEFAULT_LINK_PORT = 24810
PROTOCOL_VERSION = 1

# Windows Virtual-Key -> macOS Quartz CGKeyCode (US ANSI layout)
VK_TO_MAC_KEYCODE: dict[int, int] = {
    # Letters A-Z
    0x41: 0x00,  # A
    0x42: 0x0B,  # B
    0x43: 0x08,  # C
    0x44: 0x02,  # D
    0x45: 0x0E,  # E
    0x46: 0x03,  # F
    0x47: 0x05,  # G
    0x48: 0x04,  # H
    0x49: 0x22,  # I
    0x4A: 0x26,  # J
    0x4B: 0x28,  # K
    0x4C: 0x25,  # L
    0x4D: 0x2E,  # M
    0x4E: 0x2D,  # N
    0x4F: 0x1F,  # O
    0x50: 0x23,  # P
    0x51: 0x0C,  # Q
    0x52: 0x0F,  # R
    0x53: 0x01,  # S
    0x54: 0x11,  # T
    0x55: 0x20,  # U
    0x56: 0x09,  # V
    0x57: 0x0D,  # W
    0x58: 0x07,  # X
    0x59: 0x10,  # Y
    0x5A: 0x06,  # Z
    # Digits 0-9
    0x30: 0x1D,  # 0
    0x31: 0x12,  # 1
    0x32: 0x13,  # 2
    0x33: 0x14,  # 3
    0x34: 0x15,  # 4
    0x35: 0x17,  # 5
    0x36: 0x16,  # 6
    0x37: 0x1A,  # 7
    0x38: 0x1C,  # 8
    0x39: 0x19,  # 9
    # Function keys F1-F12
    0x70: 0x7A,  # F1
    0x71: 0x78,  # F2
    0x72: 0x63,  # F3
    0x73: 0x76,  # F4
    0x74: 0x60,  # F5
    0x75: 0x61,  # F6
    0x76: 0x62,  # F7
    0x77: 0x64,  # F8
    0x78: 0x65,  # F9
    0x79: 0x6D,  # F10
    0x7A: 0x67,  # F11
    0x7B: 0x6F,  # F12
    # Control / Navigation / Editing
    0x08: 0x33,  # Backspace -> Delete
    0x09: 0x30,  # Tab
    0x0D: 0x24,  # Enter / Return
    0x14: 0x39,  # Caps Lock
    0x1B: 0x35,  # Escape
    0x20: 0x31,  # Space
    0x21: 0x74,  # PageUp
    0x22: 0x79,  # PageDown
    0x23: 0x77,  # End
    0x24: 0x73,  # Home
    0x25: 0x7B,  # Left
    0x26: 0x7E,  # Up
    0x27: 0x7C,  # Right
    0x28: 0x7D,  # Down
    0x2E: 0x75,  # Delete -> Forward Delete
    # Punctuation (US ANSI)
    0xBA: 0x29,  # ;:
    0xBB: 0x18,  # =+
    0xBC: 0x2B,  # ,<
    0xBD: 0x1B,  # -_
    0xBE: 0x2F,  # .>
    0xBF: 0x2C,  # /?
    0xC0: 0x32,  # `~
    0xDB: 0x21,  # [{
    0xDC: 0x2A,  # \|
    0xDD: 0x1E,  # ]}
    0xDE: 0x27,  # '"
    # Modifiers
    0x10: 0x38,  # Shift (generic) -> LShift
    0xA0: 0x38,  # LShift
    0xA1: 0x3C,  # RShift
    0x11: 0x3B,  # Ctrl (generic) -> LControl
    0xA2: 0x3B,  # LCtrl
    0xA3: 0x3E,  # RCtrl
    0x12: 0x3A,  # Alt (generic) -> LOption
    0xA4: 0x3A,  # LAlt -> LOption
    0xA5: 0x3D,  # RAlt -> ROption
    0x5B: 0x37,  # LWin -> LCommand
    0x5C: 0x36,  # RWin -> RCommand
    0x91: 0x6B,  # Scroll Lock -> F14
    0x13: 0x71,  # Pause -> F15
}

_SHIFT_VKS = (0x10, 0xA0, 0xA1)
_CTRL_VKS = (0x11, 0xA2, 0xA3)
_ALT_VKS = (0x12, 0xA4, 0xA5)
_WIN_VKS = (0x5B, 0x5C)

TOGGLE_KEY_VK: dict[str, int] = {
    "F4": 0x73,
    "RCtrl": 0xA3,
    "RAlt": 0xA5,
    "ScrollLock": 0x91,
    "Pause": 0x13,
}

MODIFIER_MAC_KEYCODES = frozenset({0x36, 0x37, 0x38, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E})


def encode_msg(obj: dict) -> bytes:
    """Encode a protocol message as a UTF-8 JSON line."""
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def decode_msg(line: bytes | str) -> dict | None:
    """Decode one JSON-line message; returns None on malformed input."""
    if not line:
        return None
    try:
        text = line.decode("utf-8", errors="replace") if isinstance(line, (bytes, bytearray)) else line
        obj = json.loads(text.strip())
        return obj if isinstance(obj, dict) else None
    except (ValueError, TypeError):
        return None


def map_vk_and_mods(
    vk: int, mods: list[str], preset: str = "mac_physical"
) -> tuple[int | None, list[str]]:
    """Map Windows VK + modifier list to macOS CGKeyCode + CGEventFlags names."""
    if preset == "mac_physical":
        # Physical Mac bottom row: Ctrl->Control, Win->Option, Alt->Command
        if vk in _ALT_VKS:
            code: int | None = 0x36 if vk == 0xA5 else 0x37  # Command
        elif vk in _WIN_VKS:
            code = 0x3D if vk == 0x5C else 0x3A  # Option
        elif vk in _CTRL_VKS:
            code = 0x3E if vk == 0xA3 else 0x3B  # Control
        else:
            code = VK_TO_MAC_KEYCODE.get(vk)
        mod_map = {"alt": "cmd", "cmd": "alt", "ctrl": "ctrl", "shift": "shift"}
    elif preset == "win_habit":
        # Windows muscle-memory: Ctrl->Command, Win->Control, Alt->Option
        if vk in _CTRL_VKS:
            code = 0x36 if vk == 0xA3 else 0x37  # Command
        elif vk in _WIN_VKS:
            code = 0x3E if vk == 0x5C else 0x3B  # Control
        elif vk in _ALT_VKS:
            code = 0x3D if vk == 0xA5 else 0x3A  # Option
        else:
            code = VK_TO_MAC_KEYCODE.get(vk)
        mod_map = {"ctrl": "cmd", "cmd": "ctrl", "alt": "alt", "shift": "shift"}
    else:
        # passthrough: Win->Command, Alt->Option, Ctrl->Control
        code = VK_TO_MAC_KEYCODE.get(vk)
        mod_map = {"ctrl": "ctrl", "alt": "alt", "cmd": "cmd", "shift": "shift"}

    mapped_mods: list[str] = []
    for m in mods:
        mm = mod_map.get(m)
        if mm and mm not in mapped_mods:
            mapped_mods.append(mm)
    return code, mapped_mods


def map_vk_to_mac(vk: int, swap_ctrl_cmd: bool = False) -> int | None:
    """Map a Windows virtual keycode to a macOS CGKeyCode."""
    preset = "win_habit" if swap_ctrl_cmd else "passthrough"
    code, _ = map_vk_and_mods(vk, [], preset=preset)
    return code


def normalize_point(
    px: int, py: int, vx: int, vy: int, vw: int, vh: int
) -> tuple[float, float] | None:
    """Map a point inside video rect (vx, vy, vw, vh) into clamped [0.0, 1.0] coordinates."""
    if vw <= 0 or vh <= 0:
        return None
    if px < vx or py < vy or px >= vx + vw or py >= vy + vh:
        return None
    nx = max(0.0, min(1.0, (px - vx) / float(vw)))
    ny = max(0.0, min(1.0, (py - vy) / float(vh)))
    return nx, ny


_CONCEALED_CLIP_MARKERS = frozenset({
    "excludeclipboardcontentfrommonitorprocessing",
    "clipboard viewer ignore",
    "org.nspasteboard.concealedtype",
    "org.nspasteboard.transienttype",
    "org.nspasteboard.autogeneratedtype",
})


def is_concealed_clipboard_formats(formats) -> bool:
    """Return True if clipboard MIME/format names include any password-manager exclusion marker."""
    if not formats:
        return False
    for fmt in formats:
        if not fmt:
            continue
        low = str(fmt).strip().lower()
        if any(marker in low for marker in _CONCEALED_CLIP_MARKERS):
            return True
    return False
