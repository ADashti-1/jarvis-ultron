"""Interactive Antigravity CLI (agy) PowerShell Session Launcher & Prompt Controller.

Allows JARVIS to:
1. Launch a real interactive Antigravity CLI (`agy`) session in a visible Windows PowerShell window.
2. Prepare a user-specified prompt, request explicit user confirmation via ULTRON's approval gate
   (Dynamic Island / Full ULTRON), and only after approval focus the PowerShell window and send the prompt.

Note: JARVIS's own AI reasoning remains 100% independent (local Ollama/OpenVINO + user's Gemini API key).
This module simply automates the user's own local PowerShell terminal window running `agy`.
"""
from __future__ import annotations

import asyncio
import ctypes
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.config import settings
from backend.security.permissions import PermissionCategory, permission_manager

try:
    import pyautogui
except Exception:
    pyautogui = None  # type: ignore


WINDOW_TITLE_PREFIX = "ULTRON — Antigravity CLI"


def find_agy_binary() -> Optional[str]:
    """Locate the installed Antigravity CLI (`agy.exe`) on Windows."""
    found = shutil.which("agy") or shutil.which("agy.exe")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe",
        Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
    ]
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return str(cand)
    return None


def _is_pid_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def _find_window_hwnd(pid: Optional[int] = None, title_substring: str = WINDOW_TITLE_PREFIX) -> Optional[int]:
    """Find the PowerShell Antigravity CLI window HWND by PID or window title."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        found: list[int] = []
        title_matches: list[int] = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            proc_id = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
            if pid and proc_id.value == pid:
                found.append(int(hwnd))
                return False
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_substring.lower() in buf.value.lower():
                    title_matches.append(int(hwnd))
            return True

        user32.EnumWindows(_enum_cb, 0)
        if found:
            return found[0]
        if title_matches:
            return title_matches[0]
    except Exception:
        pass
    return None


def _focus_hwnd(hwnd: int) -> bool:
    """Reliably bring the target PowerShell window to the foreground on Windows 11."""
    try:
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        fg = user32.GetForegroundWindow()
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception:
        return False


def _set_clipboard_text(text: str) -> bool:
    """Copy UTF-8 text into the Windows clipboard via PowerShell Set-Clipboard."""
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
            input=text,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except Exception:
        return False


class AntigravityCLISessionManager:
    """Manages an interactive PowerShell Antigravity CLI session on Windows."""

    def __init__(self) -> None:
        self._pid: Optional[int] = None
        self._hwnd: Optional[int] = None
        self._working_dir: str = str(settings.resolved_workspace())
        self._window_title: str = WINDOW_TITLE_PREFIX
        self._started_at: Optional[str] = None
        self._prompt_history: list[dict[str, Any]] = []

    def get_status(self) -> dict[str, Any]:
        alive = _is_pid_alive(self._pid)
        hwnd = _find_window_hwnd(self._pid if alive else None, self._window_title)
        if not alive and hwnd:
            alive = True
        self._hwnd = hwnd
        return {
            "ok": True,
            "agy_binary": find_agy_binary(),
            "session_active": alive,
            "pid": self._pid if alive else None,
            "hwnd": hwnd,
            "window_title": self._window_title,
            "working_dir": self._working_dir,
            "started_at": self._started_at if alive else None,
            "prompt_history": self._prompt_history[-15:],
        }

    def start_session(self, working_dir: str = "") -> dict[str, Any]:
        """Launch a new interactive PowerShell window running Antigravity CLI (`agy`)."""
        agy_bin = find_agy_binary()
        if not agy_bin:
            return {
                "ok": False,
                "error": "Could not find `agy.exe` on PATH or in %LOCALAPPDATA%\\agy\\bin\\agy.exe.",
            }

        target_dir = Path(working_dir).expanduser() if working_dir else Path.home()
        if not target_dir.exists() or not target_dir.is_dir():
            target_dir = Path.home()

        # Escape single quotes for PowerShell
        ps_dir = str(target_dir).replace("'", "''")
        ps_bin = agy_bin.replace("'", "''")
        ps_title = WINDOW_TITLE_PREFIX.replace("'", "''")
        ps_cmd = (
            f"$Host.UI.RawUI.WindowTitle = '{ps_title}'; "
            f"Set-Location -LiteralPath '{ps_dir}'; "
            f"& '{ps_bin}'"
        )

        try:
            proc = subprocess.Popen(
                ["powershell.exe", "-NoExit", "-NoLogo", "-Command", ps_cmd],
                cwd=str(target_dir),
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
            )
        except Exception as exc:
            return {"ok": False, "error": f"Failed to launch PowerShell Antigravity CLI session: {exc}"}

        self._pid = proc.pid
        self._working_dir = str(target_dir)
        self._started_at = datetime.now(timezone.utc).isoformat()

        # Give PowerShell a moment to create its visible console window
        hwnd = None
        for _ in range(12):
            time.sleep(0.25)
            hwnd = _find_window_hwnd(self._pid, self._window_title)
            if hwnd:
                break
        self._hwnd = hwnd
        if hwnd:
            _focus_hwnd(hwnd)

        return {
            "ok": True,
            "launched": "Antigravity CLI (PowerShell)",
            "agy_binary": agy_bin,
            "pid": self._pid,
            "hwnd": self._hwnd,
            "working_dir": self._working_dir,
            "window_title": self._window_title,
            "message": f"Started an interactive Antigravity CLI session in PowerShell (`{self._working_dir}`).",
        }

    async def send_prompt(
        self,
        prompt: str,
        working_dir: str = "",
        require_confirmation: bool = True,
    ) -> dict[str, Any]:
        """Request user confirmation, then focus the PowerShell Antigravity CLI window and send the prompt."""
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            return {"ok": False, "error": "Prompt cannot be empty."}

        status = self.get_status()
        target_dir = working_dir or status["working_dir"]

        if require_confirmation:
            approved = await permission_manager.request_confirmation(
                action="send_antigravity_prompt",
                category=PermissionCategory.APP_CONTROL,
                summary=f"Send prompt to Antigravity CLI in PowerShell?",
                details={
                    "prompt": clean_prompt,
                    "working_dir": target_dir,
                    "session_active": status["session_active"],
                    "window_title": self._window_title,
                },
            )
            if not approved:
                return {
                    "ok": False,
                    "rejected": True,
                    "error": "Prompt sending cancelled by user.",
                    "prompt": clean_prompt,
                }

        # Ensure the PowerShell Antigravity CLI session is running
        newly_started = False
        if not self.get_status()["session_active"]:
            start_res = await asyncio.to_thread(self.start_session, target_dir)
            if not start_res.get("ok"):
                return start_res
            newly_started = True
            # Allow agy TUI to finish initialising before sending keys
            await asyncio.sleep(2.2)

        hwnd = _find_window_hwnd(self._pid, self._window_title)
        if not hwnd:
            return {
                "ok": False,
                "error": "Could not locate the active PowerShell Antigravity CLI window to focus.",
            }

        sent = await asyncio.to_thread(self._type_and_submit_to_hwnd, hwnd, clean_prompt)
        if not sent:
            return {
                "ok": False,
                "error": "Focused PowerShell window, but keyboard input driver (pyautogui) is unavailable.",
            }

        entry = {
            "prompt": clean_prompt,
            "sent_at": datetime.now(timezone.utc).isoformat(),
            "pid": self._pid,
            "hwnd": hwnd,
            "newly_started": newly_started,
        }
        self._prompt_history.append(entry)
        return {
            "ok": True,
            "sent": True,
            "newly_started": newly_started,
            "pid": self._pid,
            "hwnd": hwnd,
            "prompt": clean_prompt,
            "message": f"Confirmed and sent prompt to Antigravity CLI in PowerShell: \"{clean_prompt[:120]}\"",
        }

    @staticmethod
    def _type_and_submit_to_hwnd(hwnd: int, prompt: str) -> bool:
        if pyautogui is None:
            return False
        _focus_hwnd(hwnd)
        time.sleep(0.25)
        # Prefer clipboard paste (Ctrl+V) so newlines, quotes, and symbols arrive intact in PowerShell/agy
        if _set_clipboard_text(prompt):
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.18)
        else:
            pyautogui.write(prompt, interval=0.01)
            time.sleep(0.15)
        pyautogui.press("enter")
        return True


agy_session_manager = AntigravityCLISessionManager()
