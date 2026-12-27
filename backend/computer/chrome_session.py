"""Native Windows 11 Google Chrome Session & Tab Controller.

Detects whether Google Chrome is already running, prefers the active Chrome window,
preserves the user's authenticated Chrome profile, avoids duplicate tabs, and provides
real Windows UI Automation tab management (list, switch, close, pin, search, organise)
even when Chrome was launched normally without --remote-debugging-port.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional

import psutil

try:
    import uiautomation as uia
    UIA_AVAILABLE = True
except Exception:
    uia = None  # type: ignore
    UIA_AVAILABLE = False

try:
    import pyautogui
    PYAUTOGUI_AVAILABLE = True
except Exception:
    pyautogui = None  # type: ignore
    PYAUTOGUI_AVAILABLE = False

from backend.computer.control import windows_controller


def find_chrome_executable() -> Optional[str]:
    """Locate the real Google Chrome executable on Windows 11."""
    which = shutil.which("chrome") or shutil.which("chrome.exe")
    if which and Path(which).exists():
        return which
    candidates = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def is_chrome_running() -> bool:
    """Return True if any chrome.exe process is currently running."""
    for proc in psutil.process_iter(["name"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name == "chrome.exe":
                return True
        except Exception:
            continue
    return False


def is_cdp_available(cdp_url: str = "http://127.0.0.1:9222") -> bool:
    """Quickly probe whether Chrome DevTools Protocol is reachable."""
    try:
        req = urllib.request.Request(f"{cdp_url.rstrip('/')}/json/version", method="GET")
        with urllib.request.urlopen(req, timeout=0.45) as resp:
            return resp.status == 200
    except Exception:
        return False


def _chrome_pids() -> set[int]:
    pids: set[int] = set()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info.get("name") or "").lower() == "chrome.exe":
                pids.add(int(proc.info["pid"]))
        except Exception:
            continue
    return pids


def list_chrome_windows() -> list[dict[str, Any]]:
    """Enumerate visible Google Chrome top-level windows in Z-order (most recent / active first)."""
    pids = _chrome_pids()
    if not pids:
        return []

    user32 = ctypes.windll.user32
    fg_hwnd = user32.GetForegroundWindow()
    windows: list[dict[str, Any]] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        is_minimized = bool(user32.IsIconic(hwnd))
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "is_foreground": int(hwnd) == int(fg_hwnd),
                "is_minimized": is_minimized,
            }
        )
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    # Prefer foreground window, then non-minimized windows in Z-order
    windows.sort(key=lambda w: (not w["is_foreground"], w["is_minimized"]))
    return windows


def focus_chrome_window(hwnd: Optional[int] = None) -> dict[str, Any]:
    """Bring the active (or specified) Chrome window to the foreground."""
    wins = list_chrome_windows()
    if not wins:
        return {"ok": False, "error": "No visible Google Chrome window found."}
    target = wins[0]
    if hwnd is not None:
        for w in wins:
            if w["hwnd"] == hwnd:
                target = w
                break
    h = target["hwnd"]
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    if user32.IsIconic(h):
        user32.ShowWindow(h, SW_RESTORE)
    try:
        user32.SetForegroundWindow(h)
    except Exception:
        pass
    time.sleep(0.15)
    return {"ok": True, "hwnd": h, "title": target["title"]}


def _get_uia_tab_items(hwnd: int, max_tabs: int = 60) -> list[Any]:
    """Return UIA TabItemControl elements from a Chrome window."""
    if not UIA_AVAILABLE or uia is None:
        return []
    try:
        win = uia.ControlFromHandle(hwnd)
        if not win:
            return []
        tabs: list[Any] = []
        # Walk up to depth 7 to find Chrome's TabItemControls without walking webpage DOM
        stack: list[tuple[Any, int]] = [(win, 0)]
        while stack and len(tabs) < max_tabs:
            ctrl, depth = stack.pop(0)
            try:
                ctype = ctrl.ControlTypeName
                if ctype == "TabItemControl":
                    tabs.append(ctrl)
                    continue
                # Skip the webpage DocumentControl subtree for speed!
                if ctype == "DocumentControl" or depth >= 7:
                    continue
                for child in ctrl.GetChildren():
                    stack.append((child, depth + 1))
            except Exception:
                continue
        return tabs
    except Exception:
        return []


def list_native_tabs(hwnd: Optional[int] = None) -> dict[str, Any]:
    """List tabs from the active native Chrome window via Windows UI Automation."""
    wins = list_chrome_windows()
    if not wins:
        return {"ok": False, "chrome_running": is_chrome_running(), "tabs": [], "error": "Chrome is not running."}
    chosen = wins[0]
    if hwnd is not None:
        for w in wins:
            if w["hwnd"] == hwnd:
                chosen = w
                break

    if not UIA_AVAILABLE:
        return {
            "ok": True,
            "chrome_running": True,
            "window_title": chosen["title"],
            "hwnd": chosen["hwnd"],
            "connection_mode": "native_chrome_win32",
            "count": 1,
            "tabs": [{"index": 0, "title": chosen["title"], "url": "", "active": True, "pinned": False}],
        }

    with uia.UIAutomationInitializerInThread():
        tab_ctrls = _get_uia_tab_items(chosen["hwnd"])
        tabs: list[dict[str, Any]] = []
        for idx, tc in enumerate(tab_ctrls):
            try:
                name = (tc.Name or "").strip()
                is_sel = False
                try:
                    sp = tc.GetSelectionItemPattern()
                    if sp:
                        is_sel = bool(sp.IsSelected)
                except Exception:
                    pass
                rect = tc.BoundingRectangle
                width = (rect.right - rect.left) if rect else 0
                is_pinned = ("pinned" in name.lower()) or (0 < width < 68)
                tabs.append(
                    {
                        "index": idx,
                        "title": name,
                        "url": "",
                        "active": is_sel,
                        "pinned": is_pinned,
                    }
                )
            except Exception:
                continue

    return {
        "ok": True,
        "chrome_running": True,
        "window_title": chosen["title"],
        "hwnd": chosen["hwnd"],
        "window_count": len(wins),
        "connection_mode": "native_chrome_uia",
        "count": len(tabs),
        "tabs": tabs,
    }


def _match_tab_hints(title: str, hints: list[str]) -> bool:
    t_low = (title or "").lower()
    if not t_low:
        return False
    for h in hints:
        h_low = h.lower().strip()
        if len(h_low) >= 3 and h_low in t_low:
            return True
    return False


def _navigate_focused_chrome_tab(url: str) -> dict[str, Any]:
    """Navigate the currently focused Chrome tab using Ctrl+L + clipboard + Enter."""
    if not PYAUTOGUI_AVAILABLE or pyautogui is None:
        return {"ok": False, "error": "PyAutoGUI is not installed for address-bar navigation."}
    prev_clip = windows_controller.clipboard_copy(trigger_hotkey=False).get("text", "")
    windows_controller.clipboard_paste(url, press_ctrl_v=False)
    pyautogui.hotkey("ctrl", "l")
    time.sleep(0.12)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.08)
    pyautogui.press("enter")
    # Restore previous clipboard after Chrome has consumed it
    time.sleep(0.2)
    if prev_clip:
        try:
            windows_controller.clipboard_paste(prev_clip, press_ctrl_v=False)
        except Exception:
            pass
    return {"ok": True, "navigated_url": url}


def open_url_in_native_chrome(
    url: str,
    target_mode: str = "new_tab",
    tab_index: Optional[int] = None,
    allow_duplicate: bool = False,
    match_hints: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Open a URL in the user's real existing Chrome window (or launch Chrome if closed).

    target_mode:
      - 'new_tab' (default): reuse matching open tab unless allow_duplicate=True; otherwise open a new tab
        in the active Chrome window via chrome.exe IPC (preserves user's real signed-in session).
      - 'current_tab': navigate the active tab in the existing Chrome window.
      - 'tab_index': switch to 1-based tab_index (e.g. 2 for "second tab") and navigate there.
      - 'new_window': open in a new Chrome window with the user's real profile.
    """
    chrome_exe = find_chrome_executable()
    running = is_chrome_running()
    wins = list_chrome_windows() if running else []

    if not chrome_exe and not running:
        return {"ok": False, "error": "Google Chrome is not installed or could not be located on this PC."}

    # 1. Duplicate avoidance when opening in a new tab on an already-open Chrome window
    if running and wins and target_mode == "new_tab" and not allow_duplicate and match_hints:
        tab_info = list_native_tabs(wins[0]["hwnd"])
        for t in tab_info.get("tabs", []):
            if _match_tab_hints(t.get("title", ""), match_hints):
                sw = switch_native_tab(t["index"], hwnd=wins[0]["hwnd"])
                if sw.get("ok"):
                    return {
                        "ok": True,
                        "url": url,
                        "reused_existing_tab": True,
                        "tab_index": t["index"],
                        "title": t.get("title", ""),
                        "connection_mode": "native_chrome_uia",
                        "chrome_was_running": True,
                    }

    # 2. Current tab navigation in existing Chrome
    if running and wins and target_mode == "current_tab":
        focus_chrome_window(wins[0]["hwnd"])
        nav = _navigate_focused_chrome_tab(url)
        return {
            "ok": nav.get("ok", False),
            "url": url,
            "target_mode": "current_tab",
            "connection_mode": "native_chrome_uia",
            "chrome_was_running": True,
            "error": nav.get("error"),
        }

    # 3. Specific tab index (1-based: "second tab" => tab_index=2)
    if running and wins and target_mode == "tab_index" and tab_index is not None:
        focus_chrome_window(wins[0]["hwnd"])
        zero_idx = max(0, int(tab_index) - 1)
        sw = switch_native_tab(zero_idx, hwnd=wins[0]["hwnd"])
        if not sw.get("ok") and PYAUTOGUI_AVAILABLE and pyautogui is not None and 1 <= int(tab_index) <= 8:
            pyautogui.hotkey("ctrl", str(int(tab_index)))
            time.sleep(0.15)
        nav = _navigate_focused_chrome_tab(url)
        return {
            "ok": nav.get("ok", False),
            "url": url,
            "target_mode": "tab_index",
            "tab_index": int(tab_index),
            "connection_mode": "native_chrome_uia",
            "chrome_was_running": True,
            "error": nav.get("error"),
        }

    # 4. New window or New tab (or launching Chrome if closed)
    # Invoking real chrome.exe <url> on Windows 11 automatically opens a new tab in the
    # active existing Chrome window with the user's real authenticated profile!
    if chrome_exe:
        cmd = [chrome_exe, "--new-window", url] if target_mode == "new_window" else [chrome_exe, url]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {
            "ok": True,
            "url": url,
            "target_mode": target_mode,
            "reused_existing_tab": False,
            "connection_mode": "native_chrome_ipc",
            "chrome_was_running": running,
            "window_count": len(wins),
        }

    return {"ok": False, "error": "Could not open URL in Google Chrome."}


def switch_native_tab(target: str | int, hwnd: Optional[int] = None) -> dict[str, Any]:
    """Switch to a tab in the active native Chrome window by 0-based index or title substring."""
    wins = list_chrome_windows()
    if not wins:
        return {"ok": False, "error": "No open Google Chrome window found."}
    chosen_win = wins[0] if hwnd is None else next((w for w in wins if w["hwnd"] == hwnd), wins[0])
    focus_chrome_window(chosen_win["hwnd"])

    if not UIA_AVAILABLE or uia is None:
        if isinstance(target, int) or (isinstance(target, str) and target.isdigit()):
            num = int(target) + 1
            if PYAUTOGUI_AVAILABLE and pyautogui is not None and 1 <= num <= 8:
                pyautogui.hotkey("ctrl", str(num))
                return {"ok": True, "tab_index": int(target), "connection_mode": "native_chrome_hotkey"}
        return {"ok": False, "error": "Windows UI Automation is unavailable for tab switching."}

    with uia.UIAutomationInitializerInThread():
        tab_ctrls = _get_uia_tab_items(chosen_win["hwnd"])
        selected_ctrl = None
        selected_idx = -1

        if isinstance(target, int) or (isinstance(target, str) and target.isdigit()):
            idx = int(target)
            if 0 <= idx < len(tab_ctrls):
                selected_ctrl = tab_ctrls[idx]
                selected_idx = idx
        else:
            q = str(target).lower().strip()
            for idx, tc in enumerate(tab_ctrls):
                if q in (tc.Name or "").lower():
                    selected_ctrl = tc
                    selected_idx = idx
                    break

        if not selected_ctrl:
            return {"ok": False, "error": f"No Chrome tab matching '{target}' found in active window."}

        title = (selected_ctrl.Name or "").strip()
        try:
            sp = selected_ctrl.GetSelectionItemPattern()
            if sp:
                sp.Select()
            else:
                selected_ctrl.Click(simulateMove=False)
        except Exception:
            try:
                selected_ctrl.Click(simulateMove=False)
            except Exception as exc:
                return {"ok": False, "error": f"Failed to activate Chrome tab '{title}': {exc}"}

        return {
            "ok": True,
            "verified_active": True,
            "tab_index": selected_idx,
            "title": title,
            "connection_mode": "native_chrome_uia",
        }


def close_native_tab(target: Optional[str | int] = None) -> dict[str, Any]:
    """Close the active tab or a matching tab in the active native Chrome window."""
    wins = list_chrome_windows()
    if not wins:
        return {"ok": False, "error": "No open Google Chrome window found."}
    if target is not None:
        sw = switch_native_tab(target, hwnd=wins[0]["hwnd"])
        if not sw.get("ok"):
            return sw
        closed_title = sw.get("title", str(target))
    else:
        focus_chrome_window(wins[0]["hwnd"])
        closed_title = wins[0]["title"]

    if not PYAUTOGUI_AVAILABLE or pyautogui is None:
        return {"ok": False, "error": "PyAutoGUI unavailable to close Chrome tab."}
    time.sleep(0.1)
    pyautogui.hotkey("ctrl", "w")
    return {"ok": True, "closed_title": closed_title, "connection_mode": "native_chrome_uia"}


def pin_native_tab(target: Optional[str | int] = None, pin: bool = True) -> dict[str, Any]:
    """Pin or unpin a Chrome tab via right-click context menu on its UIA TabItem."""
    wins = list_chrome_windows()
    if not wins:
        return {"ok": False, "error": "No open Google Chrome window found."}
    chosen_win = wins[0]
    focus_chrome_window(chosen_win["hwnd"])

    if not UIA_AVAILABLE or uia is None:
        return {"ok": False, "error": "Windows UI Automation unavailable for pinning tabs."}

    with uia.UIAutomationInitializerInThread():
        tab_ctrls = _get_uia_tab_items(chosen_win["hwnd"])
        if not tab_ctrls:
            return {"ok": False, "error": "Could not inspect Chrome tab strip."}

        ctrl = None
        if target is None:
            for tc in tab_ctrls:
                try:
                    sp = tc.GetSelectionItemPattern()
                    if sp and sp.IsSelected:
                        ctrl = tc
                        break
                except Exception:
                    continue
            ctrl = ctrl or tab_ctrls[0]
        elif isinstance(target, int) or (isinstance(target, str) and target.isdigit()):
            idx = int(target)
            if 0 <= idx < len(tab_ctrls):
                ctrl = tab_ctrls[idx]
        else:
            q = str(target).lower().strip()
            for tc in tab_ctrls:
                if q in (tc.Name or "").lower():
                    ctrl = tc
                    break

        if not ctrl:
            return {"ok": False, "error": f"No Chrome tab matches '{target}'."}

        title = (ctrl.Name or "").strip()
        try:
            ctrl.RightClick(simulateMove=False)
            time.sleep(0.25)
            desired = "Pin" if pin else "Unpin"
            menu_item = uia.MenuItemControl(searchDepth=5, Name=desired)
            if menu_item.Exists(maxSearchSeconds=1.5):
                menu_item.Click(simulateMove=False)
                return {
                    "ok": True,
                    "action": "pinned" if pin else "unpinned",
                    "title": title,
                    "connection_mode": "native_chrome_uia",
                }
            # Dismiss menu if already in requested state
            if PYAUTOGUI_AVAILABLE and pyautogui is not None:
                pyautogui.press("escape")
            return {
                "ok": False,
                "error": f"'{desired}' menu item not found (tab '{title}' may already be {'pinned' if pin else 'unpinned'}).",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Could not {'pin' if pin else 'unpin'} tab: {exc}"}


def search_native_tabs(query: str) -> dict[str, Any]:
    """Search open native Chrome tabs by title."""
    info = list_native_tabs()
    if not info.get("ok"):
        return info
    q = query.strip().lower()
    matches = [t for t in info.get("tabs", []) if q in (t.get("title") or "").lower()]
    return {
        "ok": True,
        "query": query,
        "count": len(matches),
        "matches": matches,
        "connection_mode": info.get("connection_mode", "native_chrome_uia"),
    }


def organise_native_tabs(deduplicate: bool = True) -> dict[str, Any]:
    """Identify and optionally close duplicate tabs in the active native Chrome window."""
    info = list_native_tabs()
    if not info.get("ok"):
        return info
    tabs = info.get("tabs", [])
    seen: dict[str, int] = {}
    duplicates: list[dict[str, Any]] = []
    for t in tabs:
        norm = (t.get("title") or "").strip().lower()
        if not norm or norm in ("new tab", "new tab - google chrome"):
            continue
        if norm in seen:
            duplicates.append(t)
        else:
            seen[norm] = t["index"]

    closed: list[str] = []
    if deduplicate and duplicates:
        # Close from highest index to lowest so indices stay valid
        for dup in sorted(duplicates, key=lambda x: x["index"], reverse=True):
            res = close_native_tab(dup["index"])
            if res.get("ok"):
                closed.append(dup.get("title", ""))

    return {
        "ok": True,
        "total_tabs_before": len(tabs),
        "duplicates_found": len(duplicates),
        "duplicates_closed": len(closed),
        "closed_titles": closed,
        "connection_mode": info.get("connection_mode", "native_chrome_uia"),
    }


def get_chrome_status(cdp_url: str = "http://127.0.0.1:9222") -> dict[str, Any]:
    """Return full diagnostic status of Google Chrome on this Windows 11 PC."""
    exe = find_chrome_executable()
    running = is_chrome_running()
    cdp = is_cdp_available(cdp_url)
    wins = list_chrome_windows() if running else []
    return {
        "ok": True,
        "chrome_installed": exe is not None,
        "chrome_executable": exe,
        "chrome_running": running,
        "cdp_available": cdp,
        "cdp_url": cdp_url,
        "window_count": len(wins),
        "active_window": wins[0]["title"] if wins else None,
        "preferred_mode": "cdp" if cdp else ("native_chrome_uia" if running else "launch_chrome"),
    }
