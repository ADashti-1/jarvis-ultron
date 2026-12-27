"""Windows desktop integration helpers: settings store and Win32 fullscreen detection."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
from typing import Any

from backend.memory.store import memory_store

DEFAULT_DESKTOP_SETTINGS: dict[str, Any] = {
    "dynamic_island_enabled": True,
    "auto_minimize_enabled": True,
    "idle_timeout_sec": 120,
    "always_on_top": True,
    "position": "top-center",  # top-center | top-left | top-right | bottom-center
    "monitor_id": "primary",
    "animation_speed": "normal",  # snappy | normal | smooth
    "orb_appearance": "ultron-cyan",  # ultron-cyan | jarvis-gold | crimson-core | emerald-pulse
    "transparency": 0.86,
    "notifications_enabled": True,
    "native_windows_notifications": True,
    "fullscreen_auto_hide": True,
    "launch_on_startup": False,
    "minimize_to_tray": True,
}

SETTINGS_KEY = "desktop_island_settings"


def get_desktop_settings() -> dict[str, Any]:
    """Return merged desktop & Dynamic Island settings from SQLite."""
    saved = memory_store.get_setting(SETTINGS_KEY, {})
    if not isinstance(saved, dict):
        saved = {}
    merged = dict(DEFAULT_DESKTOP_SETTINGS)
    merged.update(saved)
    return merged


def update_desktop_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist a partial update to desktop & Dynamic Island settings."""
    current = get_desktop_settings()
    for key, value in patch.items():
        if key not in DEFAULT_DESKTOP_SETTINGS or value is None:
            continue
        if key == "idle_timeout_sec":
            current[key] = max(15, min(3600, int(value)))
        elif key == "transparency":
            current[key] = round(max(0.45, min(0.98, float(value))), 2)
        elif key == "position":
            if value in ("top-center", "top-left", "top-right", "bottom-center"):
                current[key] = value
        elif key == "animation_speed":
            if value in ("snappy", "normal", "smooth"):
                current[key] = value
        elif key == "orb_appearance":
            if value in ("ultron-cyan", "jarvis-gold", "crimson-core", "emerald-pulse"):
                current[key] = value
        elif key == "monitor_id":
            current[key] = str(value)
        else:
            current[key] = bool(value)

    memory_store.set_setting(SETTINGS_KEY, current)
    return current


# Win32 QUERY_USER_NOTIFICATION_STATE values
_QUNS_LABELS = {
    1: "not_present",
    2: "busy_fullscreen",
    3: "d3d_fullscreen",
    4: "presentation_mode",
    5: "accepts_notifications",
    6: "quiet_time",
    7: "windows_store_app",
}


def detect_fullscreen_app() -> dict[str, Any]:
    """Detect whether a fullscreen Windows game, video, or presentation is active.

    Uses the official Win32 SHQueryUserNotificationState API (<1ms, no subprocess).
    """
    try:
        shell32 = ctypes.windll.shell32
        state = ctypes.c_int(0)
        hr = shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if hr != 0:
            return {"fullscreen": False, "state_code": -1, "state_label": "unknown", "source": "win32_error"}

        code = int(state.value)
        label = _QUNS_LABELS.get(code, f"code_{code}")
        # 2 = QUNS_BUSY (full-screen app/F11/screensaver), 3 = QUNS_RUNNING_D3D_FULL_SCREEN, 4 = QUNS_PRESENTATION_MODE
        is_fullscreen = code in (2, 3, 4)

        # Avoid hiding because of ULTRON itself
        foreground_title = ""
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if hwnd:
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                foreground_title = buf.value or ""
                if "ULTRON" in foreground_title.upper() and "DYNAMIC ISLAND" not in foreground_title.upper():
                    is_fullscreen = False
        except Exception:
            pass

        return {
            "fullscreen": is_fullscreen,
            "state_code": code,
            "state_label": label,
            "foreground_title": foreground_title,
            "source": "win32_shquery",
        }
    except Exception as exc:
        return {
            "fullscreen": False,
            "state_code": -1,
            "state_label": "unavailable",
            "error": str(exc),
            "source": "fallback",
        }
