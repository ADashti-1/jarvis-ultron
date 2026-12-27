"""Real Windows desktop control: UI Automation actions, clipboard, OCR click fallback, mouse, keyboard, and window management."""
from __future__ import annotations

import subprocess
import time
from typing import Any, Optional

try:
    import pyautogui
    # Safety: moving mouse to top-left corner aborts PyAutoGUI if needed
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
except Exception:
    pyautogui = None  # type: ignore

from backend.computer.screen import screen_inspector
from backend.security.permissions import permission_manager

try:
    import uiautomation as auto
    UIA_AVAILABLE = True
except Exception:
    auto = None  # type: ignore
    UIA_AVAILABLE = False

EMAIL_WINDOW_KEYWORDS = ("gmail", "outlook", "mail -", "compose", "inbox -")


class WindowsController:
    """Executes genuine desktop actions via Windows UI Automation (primary), OCR visual fallback, and PyAutoGUI."""

    def _is_email_window_active(self) -> tuple[bool, str]:
        info = screen_inspector.get_active_window()
        title = str(info.get("name") or "")
        low = title.lower()
        return any(k in low for k in EMAIL_WINDOW_KEYWORDS), title

    # ---- UI Automation (Primary) ----

    def click_ui_element(
        self,
        name: str,
        control_type: Optional[str] = None,
        window_title: Optional[str] = None,
    ) -> dict[str, Any]:
        """Find an accessible UI element in the target or active window by name and click it."""
        if not UIA_AVAILABLE or auto is None:
            return {"ok": False, "error": "Windows UI Automation not available."}

        # Safety guard: block clicking Send in email clients via generic UI click
        is_mail, active_title = self._is_email_window_active()
        target_win_label = (window_title or active_title).lower()
        if (is_mail or any(k in target_win_label for k in EMAIL_WINDOW_KEYWORDS)) and name.strip().lower() in (
            "send",
            "send email",
            "send message",
        ):
            return {
                "ok": False,
                "blocked": True,
                "error": (
                    "Safety policy blocked clicking 'Send' in an email window. "
                    "Use the email approval workflow so the user explicitly approves sending."
                ),
            }

        try:
            with auto.UIAutomationInitializerInThread():
                win = (
                    auto.WindowControl(SubName=window_title, searchDepth=1)
                    if window_title
                    else auto.GetForegroundControl()
                )
                if not win or (window_title and not win.Exists(maxSearchSeconds=2.0)):
                    return {"ok": False, "error": f"Window '{window_title or 'foreground'}' not detected."}
                if window_title:
                    win.SetActive()
                search_kwargs: dict[str, Any] = {"SubName": name, "searchDepth": 8}
                if control_type:
                    ctrl = getattr(win, control_type, None)
                    target = ctrl(**search_kwargs) if callable(ctrl) else win.Control(**search_kwargs)
                else:
                    target = win.Control(**search_kwargs)

                if not target.Exists(maxSearchSeconds=2.5):
                    return {"ok": False, "error": f"UI element '{name}' not found in '{win.Name}'."}
                target.Click()
                return {"ok": True, "clicked": target.Name or name, "window": win.Name, "method": "uia"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_ui_text(
        self,
        name: str,
        text: str,
        window_title: Optional[str] = None,
        press_enter: bool = False,
    ) -> dict[str, Any]:
        """Locate an Edit/Document control via UI Automation and enter text cleanly."""
        if not UIA_AVAILABLE or auto is None:
            return {"ok": False, "error": "Windows UI Automation not available."}
        try:
            with auto.UIAutomationInitializerInThread():
                win = (
                    auto.WindowControl(SubName=window_title, searchDepth=1)
                    if window_title
                    else auto.GetForegroundControl()
                )
                if not win or (window_title and not win.Exists(maxSearchSeconds=2.0)):
                    return {"ok": False, "error": f"Window '{window_title or 'foreground'}' not detected."}
                if window_title:
                    win.SetActive()
                target = win.EditControl(SubName=name, searchDepth=8)
                if not target.Exists(maxSearchSeconds=2.0):
                    target = win.Control(SubName=name, searchDepth=8)
                if not target.Exists(maxSearchSeconds=2.0):
                    return {"ok": False, "error": f"Input element '{name}' not found in '{win.Name}'."}
                target.Click()
                try:
                    vp = target.GetValuePattern()
                    vp.SetValue(text)
                except Exception:
                    pyautogui.hotkey("ctrl", "a")
                    self.clipboard_paste(text)
                if press_enter:
                    pyautogui.press("enter")
                return {
                    "ok": True,
                    "element": target.Name or name,
                    "window": win.Name,
                    "typed_length": len(text),
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def select_menu_item(self, menu_path: list[str], window_title: Optional[str] = None) -> dict[str, Any]:
        """Navigate an application's menu bar sequentially (e.g. ['File', 'Open'])."""
        if not menu_path:
            return {"ok": False, "error": "Empty menu_path."}
        clicked: list[str] = []
        for item in menu_path:
            res = self.click_ui_element(item, control_type="MenuItemControl", window_title=window_title if not clicked else None)
            if not res.get("ok"):
                res = self.click_ui_element(item, window_title=window_title if not clicked else None)
            if not res.get("ok"):
                return {"ok": False, "clicked_so_far": clicked, "error": res.get("error")}
            clicked.append(item)
            time.sleep(0.25)
        return {"ok": True, "menu_path": clicked}

    def read_window_text(self, window_title: Optional[str] = None, max_elements: int = 80) -> dict[str, Any]:
        """Read visible accessible text and controls from a Windows application."""
        if window_title:
            focus = self.focus_window(window_title)
            if not focus.get("ok"):
                return focus
            time.sleep(0.15)
        insp = screen_inspector.inspect_active_ui_elements(max_depth=5, max_elements=max_elements)
        names = [e["name"] for e in insp.get("elements", []) if e.get("name")]
        joined = "\n".join(names)
        return {
            "ok": bool(insp.get("available")),
            "window": insp.get("window", ""),
            "element_count": len(insp.get("elements", [])),
            "text": permission_manager.wrap_untrusted_content(insp.get("window", "window"), joined),
            "elements": insp.get("elements", []),
        }

    # ---- Visual OCR Fallback Click ----

    def click_text_on_screen(self, text: str, monitor_index: int = 1) -> dict[str, Any]:
        """Visual computer-use fallback: find visible text via Windows 11 OCR and click its centre."""
        is_mail, _ = self._is_email_window_active()
        if is_mail and text.strip().lower() in ("send", "send email", "send message"):
            return {
                "ok": False,
                "blocked": True,
                "error": "Safety policy blocked OCR-clicking 'Send' in an email window.",
            }
        found = screen_inspector.find_text_on_screen(text, monitor_index=monitor_index)
        if not found.get("ok") or not found.get("matches"):
            return {"ok": False, "error": f"Text '{text}' not found on screen via OCR."}
        best = found["matches"][0]
        cx, cy = int(best["center_x"]), int(best["center_y"])
        pyautogui.click(x=cx, y=cy)
        return {
            "ok": True,
            "method": "ocr_visual_click",
            "matched_text": best.get("text"),
            "x": cx,
            "y": cy,
        }

    # ---- Clipboard Operations ----

    def clipboard_copy(self, trigger_hotkey: bool = False) -> dict[str, Any]:
        """Optionally press Ctrl+C and read the current Windows clipboard text."""
        if trigger_hotkey:
            pyautogui.hotkey("ctrl", "c")
            time.sleep(0.12)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        content = proc.stdout if proc.returncode == 0 else ""
        return {
            "ok": proc.returncode == 0,
            "length": len(content),
            "text": permission_manager.wrap_untrusted_content("windows_clipboard", content[:4000]),
        }

    def clipboard_paste(self, text: str, press_ctrl_v: bool = True) -> dict[str, Any]:
        """Set Windows clipboard text safely and optionally paste with Ctrl+V."""
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
            input=text,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode != 0:
            return {"ok": False, "error": proc.stderr.strip() or "Set-Clipboard failed."}
        if press_ctrl_v:
            time.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
        return {"ok": True, "length": len(text), "pasted": press_ctrl_v}

    # ---- Mouse Control ----

    def move_mouse(self, x: int, y: int, duration: float = 0.15) -> dict[str, Any]:
        pyautogui.moveTo(int(x), int(y), duration=duration)
        pos = pyautogui.position()
        return {"ok": True, "x": pos.x, "y": pos.y}

    def click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        clicks: int = 1,
    ) -> dict[str, Any]:
        if x is not None and y is not None:
            pyautogui.click(x=int(x), y=int(y), clicks=int(clicks), button=button)
        else:
            pyautogui.click(clicks=int(clicks), button=button)
        pos = pyautogui.position()
        return {"ok": True, "x": pos.x, "y": pos.y, "button": button, "clicks": clicks}

    def drag(
        self, start_x: int, start_y: int, end_x: int, end_y: int, duration: float = 0.35
    ) -> dict[str, Any]:
        pyautogui.moveTo(int(start_x), int(start_y), duration=0.1)
        pyautogui.dragTo(int(end_x), int(end_y), duration=duration, button="left")
        return {"ok": True, "from": [start_x, start_y], "to": [end_x, end_y]}

    def scroll(self, clicks: int, x: Optional[int] = None, y: Optional[int] = None) -> dict[str, Any]:
        if x is not None and y is not None:
            pyautogui.scroll(int(clicks), x=int(x), y=int(y))
        else:
            pyautogui.scroll(int(clicks))
        return {"ok": True, "scroll": int(clicks)}

    # ---- Keyboard Control ----

    def type_text(self, text: str, interval: float = 0.015, press_enter: bool = False) -> dict[str, Any]:
        pyautogui.write(text, interval=interval)
        if press_enter:
            pyautogui.press("enter")
        return {"ok": True, "typed_length": len(text), "pressed_enter": press_enter}

    def press_hotkey(self, keys: list[str]) -> dict[str, Any]:
        cleaned = [k.strip().lower() for k in keys if k.strip()]
        if not cleaned:
            return {"ok": False, "error": "No keys provided."}

        # CRITICAL SAFETY GUARD: Never send emails via keyboard shortcut (Ctrl+Enter / Alt+S)
        key_set = set(cleaned)
        if key_set in ({"ctrl", "enter"}, {"ctrl", "return"}, {"alt", "s"}):
            is_mail, title = self._is_email_window_active()
            if is_mail:
                return {
                    "ok": False,
                    "blocked": True,
                    "error": (
                        f"Safety policy blocked email send shortcut {cleaned} in active window '{title}'. "
                        "Emails require explicit user approval before sending."
                    ),
                }

        if len(cleaned) == 1:
            pyautogui.press(cleaned[0])
        else:
            pyautogui.hotkey(*cleaned)
        return {"ok": True, "keys": cleaned}

    # ---- Window Management ----

    def focus_window(self, title_substring: str) -> dict[str, Any]:
        if not UIA_AVAILABLE or auto is None:
            return {"ok": False, "error": "UI Automation unavailable."}
        try:
            with auto.UIAutomationInitializerInThread():
                win = auto.WindowControl(SubName=title_substring, searchDepth=1)
                if not win.Exists(maxSearchSeconds=2.5):
                    return {"ok": False, "error": f"Window matching '{title_substring}' not found."}
                win.SetActive()
                return {"ok": True, "window": win.Name}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def wait_for_window(self, title_substring: str, timeout_sec: float = 8.0) -> dict[str, Any]:
        """Wait until an application window matching title_substring appears and verify it."""
        deadline = time.time() + max(0.5, float(timeout_sec))
        while time.time() < deadline:
            res = self.focus_window(title_substring)
            if res.get("ok"):
                return {"ok": True, "verified_open": True, "window": res.get("window")}
            time.sleep(0.4)
        return {"ok": False, "verified_open": False, "error": f"Timed out waiting for window '{title_substring}'."}

    def manage_window(self, title_substring: str, action: str) -> dict[str, Any]:
        """Focus, minimise, maximise, restore, or close a matching Windows application window."""
        action = action.lower().strip()
        if action == "focus":
            return self.focus_window(title_substring)
        if not UIA_AVAILABLE or auto is None:
            return {"ok": False, "error": "UI Automation unavailable."}
        try:
            with auto.UIAutomationInitializerInThread():
                win = auto.WindowControl(SubName=title_substring, searchDepth=1)
                if not win.Exists(maxSearchSeconds=2.0):
                    return {"ok": False, "error": f"Window matching '{title_substring}' not found."}
                pattern = win.GetWindowPattern()
                if action in ("minimize", "minimise"):
                    pattern.SetWindowVisualState(auto.WindowVisualState.Minimized)
                elif action in ("maximize", "maximise"):
                    pattern.SetWindowVisualState(auto.WindowVisualState.Maximized)
                elif action == "restore":
                    pattern.SetWindowVisualState(auto.WindowVisualState.Normal)
                elif action == "close":
                    pattern.Close()
                else:
                    return {"ok": False, "error": f"Unsupported window action '{action}'."}
                return {"ok": True, "window": win.Name, "action": action}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def resize_window(self, title_substring: str, width: int, height: int) -> dict[str, Any]:
        if not UIA_AVAILABLE or auto is None:
            return {"ok": False, "error": "UI Automation unavailable."}
        try:
            with auto.UIAutomationInitializerInThread():
                win = auto.WindowControl(SubName=title_substring, searchDepth=1)
                if not win.Exists(maxSearchSeconds=2.0):
                    return {"ok": False, "error": f"Window matching '{title_substring}' not found."}
                tp = win.GetTransformPattern()
                tp.Resize(int(width), int(height))
                return {"ok": True, "window": win.Name, "width": width, "height": height}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


windows_controller = WindowsController()
