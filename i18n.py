# -*- coding: utf-8 -*-
"""Lightweight ZH/EN localization helper for Airseam."""

from __future__ import annotations

import locale
import os

LANGUAGE_CHOICES = ("auto", "zh", "en")


def detect_system_lang() -> str:
    """Detect OS UI language ('zh' or 'en')."""
    try:
        from PyQt6.QtCore import QLocale
        name = (QLocale.system().name() or "").lower()
        if name.startswith("zh"):
            return "zh"
        if name:
            return "en"
    except Exception:  # noqa: BLE001
        pass
    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        val = (os.environ.get(env_key) or "").lower()
        if val.startswith("zh"):
            return "zh"
    try:
        loc = locale.getlocale()[0] or ""
        if loc.lower().startswith("zh") or "chinese" in loc.lower():
            return "zh"
    except Exception:  # noqa: BLE001
        pass
    return "en"


def resolve_lang(pref: str) -> str:
    """Resolve user preference ('auto' | 'zh' | 'en') to 'zh' or 'en'."""
    p = (pref or "auto").strip().lower()
    if p in ("zh", "en"):
        return p
    return detect_system_lang()


_LANG: str = detect_system_lang()


def set_language(pref: str) -> str:
    """Apply language preference globally and return active code ('zh' or 'en')."""
    global _LANG
    _LANG = resolve_lang(pref)
    return _LANG


def current_lang() -> str:
    return _LANG


def tr(zh: str, en: str) -> str:
    """Return Simplified Chinese or English string based on active language."""
    return zh if _LANG == "zh" else en
