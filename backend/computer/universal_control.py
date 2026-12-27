"""Universal Windows desktop interaction, window awareness, dynamic element recognition,
relative/ordinal targeting, visual verification, and undo/recovery.
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Any, Optional

import mss
import pyautogui

from backend.computer.privacy_history import screen_privacy_history
from backend.computer.screen import screen_inspector

try:
    import uiautomation as auto
    UIA_AVAILABLE = True
except Exception:
    auto = None  # type: ignore
    UIA_AVAILABLE = False

try:
    import win32con
    import win32gui
    import win32process
    import psutil
    WIN32_AVAILABLE = True
except Exception:
    win32con = None  # type: ignore
    win32gui = None  # type: ignore
    win32process = None  # type: ignore
    psutil = None  # type: ignore
    WIN32_AVAILABLE = False

ULTRON_SELF_TITLES = ("ultron // jarvis", "ultron")

ORDINAL_MAP = {
    "first": 1, "1st": 1,
    "second": 2, "2nd": 2,
    "third": 3, "3rd": 3,
    "fourth": 4, "4th": 4,
    "fifth": 5, "5th": 5,
    "sixth": 6, "6th": 6,
    "seventh": 7, "7th": 7,
    "eighth": 8, "8th": 8,
    "ninth": 9, "9th": 9,
    "tenth": 10, "10th": 10,
    "last": -1,
}


def _extract_ordinal(text: str) -> tuple[Optional[int], str]:
    low = text.strip().lower()
    for word, idx in ORDINAL_MAP.items():
        m = re.search(rf"\b(?:the\s+)?{re.escape(word)}\b", low)
        if m:
            cleaned = (low[: m.start()] + " " + low[m.end() :]).strip()
            cleaned = re.sub(r"\s+", " ", cleaned)
            return idx, cleaned
    return None, text.strip()


def _screen_region_hash(left: int, top: int, width: int, height: int) -> str:
    try:
        with mss.mss() as sct:
            mon = sct.monitors[0]
            l = max(mon["left"], int(left))
            t = max(mon["top"], int(top))
            w = max(16, min(int(width), mon["width"] - (l - mon["left"])))
            h = max(16, min(int(height), mon["height"] - (t - mon["top"])))
            raw = sct.grab({"left": l, "top": t, "width": w, "height": h})
            return hashlib.blake2b(raw.rgb, digest_size=12).hexdigest()
    except Exception:
        return ""


class UniversalDesktopController:
    """Controls any Windows application or webpage using UIA, Win32, OCR, and Playwright/CDP."""

    # ---- Window Awareness (Z-order) ----

    def list_windows_z_order(self, include_ultron: bool = False, limit: int = 30) -> list[dict[str, Any]]:
        if not WIN32_AVAILABLE or win32gui is None:
            return screen_inspector.list_windows(limit=limit)

        windows: list[dict[str, Any]] = []
        fg_hwnd = win32gui.GetForegroundWindow()

        def _cb(hwnd: int, _extra: Any) -> bool:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title:
                return True
            if not include_ultron and any(t in title.lower() for t in ULTRON_SELF_TITLES):
                return True
            try:
                rect = win32gui.GetWindowRect(hwnd)
                w = rect[2] - rect[0]
                h = rect[3] - rect[1]
                if w < 40 or h < 30:
                    return True
            except Exception:
                return True

            proc_name = ""
            pid = 0
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if psutil is not None and pid:
                    proc_name = psutil.Process(pid).name()
            except Exception:
                pass

            placement = None
            is_min = False
            is_max = False
            try:
                placement = win32gui.GetWindowPlacement(hwnd)
                is_min = placement[1] == win32con.SW_SHOWMINIMIZED
                is_max = placement[1] == win32con.SW_SHOWMAXIMIZED
            except Exception:
                pass

            windows.append(
                {
                    "hwnd": hwnd,
                    "title": title,
                    "process_name": proc_name,
                    "process_id": pid,
                    "is_foreground": hwnd == fg_hwnd,
                    "is_minimized": is_min,
                    "is_maximized": is_max,
                    "z_index": len(windows),
                    "rect": {
                        "left": rect[0],
                        "top": rect[1],
                        "right": rect[2],
                        "bottom": rect[3],
                        "width": w,
                        "height": h,
                    },
                }
            )
            return len(windows) < limit

        try:
            win32gui.EnumWindows(_cb, None)
        except Exception:
            pass
        return windows

    def resolve_window(self, target: Optional[str] = None) -> Optional[dict[str, Any]]:
        """Resolve contextual window references like 'this window', 'behind chrome', 'previous', or app names."""
        wins = self.list_windows_z_order(include_ultron=False, limit=40)
        if not wins:
            return None

        t = (target or "").strip().lower()
        if not t or t in ("this", "this window", "this app", "this application", "this page", "current", "active", "active window"):
            for w in wins:
                if not w.get("is_minimized"):
                    return w
            return wins[0]

        if t in ("previous", "previous window", "last window", "other window", "that window"):
            non_min = [w for w in wins if not w.get("is_minimized")]
            return non_min[1] if len(non_min) >= 2 else wins[0]

        m_behind = re.search(r"behind\s+(.+)$", t)
        if m_behind:
            ref = m_behind.group(1).strip()
            for idx, w in enumerate(wins):
                if ref in w["title"].lower() or ref in w["process_name"].lower():
                    for nxt in wins[idx + 1 :]:
                        if not nxt.get("is_minimized"):
                            return nxt
                    break

        # App alias normalization
        alias_map = {
            "chrome": "chrome",
            "google chrome": "chrome",
            "vs code": "visual studio code",
            "vscode": "visual studio code",
            "code": "visual studio code",
            "file explorer": "explorer",
            "explorer": "explorer",
            "settings": "settings",
            "notepad": "notepad",
            "terminal": "terminal",
            "powershell": "powershell",
            "spotify": "spotify",
            "fusion": "fusion",
            "fusion 360": "fusion",
            "edge": "edge",
        }
        needle = alias_map.get(t, t)
        for w in wins:
            if needle in w["title"].lower() or needle in w["process_name"].lower().replace(".exe", ""):
                return w
        return None

    # ---- Window Management (Maximize, Minimize, Resize, Close, Switch) ----

    def manage_window(
        self,
        action: str,
        target: Optional[str] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        x: Optional[int] = None,
        y: Optional[int] = None,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        win = self.resolve_window(target)
        if not win:
            return {"ok": False, "error": f"Could not find window matching '{target or 'active'}'."}

        act = action.strip().lower()
        title = win["title"]
        proc = win.get("process_name", "")
        hwnd = win.get("hwnd")

        if act == "close" and not confirmed:
            safety = screen_privacy_history.check_action_safety("close", window_title=title, action_kind="close_window")
            if safety.get("requires_confirmation"):
                return {
                    "ok": False,
                    "requires_confirmation": True,
                    "window": title,
                    "error": safety["reason"],
                }

        if not WIN32_AVAILABLE or not hwnd:
            return {"ok": False, "error": "Win32 window control unavailable."}

        try:
            undo_hint: dict[str, Any] = {}
            if act in ("maximize", "maximise"):
                win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
                undo_hint = {"kind": "window_action", "action": "restore", "target": title}
            elif act in ("minimize", "minimise"):
                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                undo_hint = {"kind": "window_action", "action": "restore", "target": title}
            elif act == "restore":
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            elif act in ("focus", "switch", "activate"):
                if win.get("is_minimized"):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                try:
                    win32gui.SetForegroundWindow(hwnd)
                except Exception:
                    pyautogui.press("alt")
                    win32gui.SetForegroundWindow(hwnd)
            elif act == "resize":
                cur = win["rect"]
                nx = cur["left"] if x is None else int(x)
                ny = cur["top"] if y is None else int(y)
                nw = cur["width"] if width is None else max(240, int(width))
                nh = cur["height"] if height is None else max(180, int(height))
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.MoveWindow(hwnd, nx, ny, nw, nh, True)
                undo_hint = {
                    "kind": "window_resize",
                    "target": title,
                    "x": cur["left"],
                    "y": cur["top"],
                    "width": cur["width"],
                    "height": cur["height"],
                }
            elif act == "close":
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            else:
                return {"ok": False, "error": f"Unsupported window action '{action}'."}

            time.sleep(0.12)
            screen_privacy_history.record_action(
                action_type=f"window_{act}",
                app_name=proc,
                window_title=title,
                target=target or title,
                detail={"action": act, "hwnd": hwnd},
                verified=True,
                undo_hint=undo_hint,
            )
            return {"ok": True, "action": act, "window": title, "process_name": proc, "verified": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "window": title}

    # ---- Zoom, Scroll, Navigation ----

    def zoom(self, direction: str = "in", steps: int = 1, target: Optional[str] = None) -> dict[str, Any]:
        win = self.resolve_window(target)
        if win:
            self.manage_window("focus", target=win["title"])
            time.sleep(0.08)
        d = direction.strip().lower()
        n = max(1, min(int(steps), 10))
        if d == "in":
            for _ in range(n):
                pyautogui.hotkey("ctrl", "=")
                time.sleep(0.06)
            undo = {"kind": "zoom", "direction": "out", "steps": n}
        elif d == "out":
            for _ in range(n):
                pyautogui.hotkey("ctrl", "-")
                time.sleep(0.06)
            undo = {"kind": "zoom", "direction": "in", "steps": n}
        elif d == "reset":
            pyautogui.hotkey("ctrl", "0")
            undo = {}
        else:
            return {"ok": False, "error": f"Unknown zoom direction '{direction}'."}

        screen_privacy_history.record_action(
            action_type="zoom",
            app_name=win.get("process_name", "") if win else "",
            window_title=win.get("title", "") if win else "",
            target=f"{d} x{n}",
            verified=True,
            undo_hint=undo,
        )
        return {"ok": True, "direction": d, "steps": n, "window": win.get("title", "") if win else ""}

    def navigate(self, direction: str = "back", target: Optional[str] = None) -> dict[str, Any]:
        win = self.resolve_window(target)
        if win:
            self.manage_window("focus", target=win["title"])
            time.sleep(0.08)
        d = direction.strip().lower()
        undo: dict[str, Any] = {}
        if d == "back":
            pyautogui.hotkey("alt", "left")
            undo = {"kind": "navigate", "direction": "forward"}
        elif d == "forward":
            pyautogui.hotkey("alt", "right")
            undo = {"kind": "navigate", "direction": "back"}
        elif d in ("refresh", "reload"):
            pyautogui.press("f5")
        else:
            return {"ok": False, "error": f"Unknown navigation action '{direction}'."}

        screen_privacy_history.record_action(
            action_type=f"navigate_{d}",
            app_name=win.get("process_name", "") if win else "",
            window_title=win.get("title", "") if win else "",
            target=d,
            verified=True,
            undo_hint=undo,
        )
        return {"ok": True, "direction": d, "window": win.get("title", "") if win else ""}

    def smart_scroll(
        self,
        direction: str = "down",
        amount: str = "medium",
        target: Optional[str] = None,
    ) -> dict[str, Any]:
        win = self.resolve_window(target)
        if win:
            self.manage_window("focus", target=win["title"])
            time.sleep(0.06)
            r = win["rect"]
            cx, cy = (r["left"] + r["right"]) // 2, (r["top"] + r["bottom"]) // 2
        else:
            cx, cy = None, None

        d = direction.strip().lower()
        amt = amount.strip().lower()

        if amt == "bottom" or (d == "down" and amt == "end"):
            pyautogui.hotkey("ctrl", "end")
            undo = {"kind": "hotkey", "keys": ["ctrl", "home"]}
        elif amt == "top" or (d == "up" and amt == "home"):
            pyautogui.hotkey("ctrl", "home")
            undo = {"kind": "hotkey", "keys": ["ctrl", "end"]}
        else:
            clicks_map = {"little": 240, "small": 240, "a little": 240, "medium": 560, "large": 1100, "page": 900}
            mag = clicks_map.get(amt, 560)
            signed = -mag if d == "down" else mag
            if d in ("left", "right"):
                pyautogui.hscroll(-mag if d == "left" else mag, x=cx, y=cy)
            else:
                pyautogui.scroll(signed, x=cx, y=cy)
            undo = {"kind": "scroll", "direction": "up" if d == "down" else "down", "amount": amt}

        screen_privacy_history.record_action(
            action_type="scroll",
            app_name=win.get("process_name", "") if win else "",
            window_title=win.get("title", "") if win else "",
            target=f"{d} ({amt})",
            verified=True,
            undo_hint=undo,
        )
        return {"ok": True, "direction": d, "amount": amt, "window": win.get("title", "") if win else ""}

    # ---- Dynamic Element Recognition (UIA + OCR + Relative/Ordinal) ----

    def _collect_uia_elements(self, window_title: Optional[str] = None, max_depth: int = 6, max_elements: int = 180) -> tuple[str, list[dict[str, Any]]]:
        if not UIA_AVAILABLE or auto is None:
            return "", []
        items: list[dict[str, Any]] = []
        win_name = ""
        try:
            with auto.UIAutomationInitializerInThread():
                win = (
                    auto.WindowControl(SubName=window_title, searchDepth=1)
                    if window_title
                    else auto.GetForegroundControl()
                )
                if not win or (window_title and not win.Exists(maxSearchSeconds=1.5)):
                    return "", []
                win_name = win.Name or ""

                def _walk(ctrl: Any, depth: int) -> None:
                    if depth > max_depth or len(items) >= max_elements:
                        return
                    try:
                        children = ctrl.GetChildren()
                    except Exception:
                        return
                    for ch in children:
                        if len(items) >= max_elements:
                            break
                        ctype = ch.ControlTypeName or ""
                        cname = (ch.Name or "").strip()
                        aid = (ch.AutomationId or "").strip()
                        try:
                            rect = ch.BoundingRectangle
                            w = rect.width() if rect else 0
                            h = rect.height() if rect else 0
                        except Exception:
                            rect, w, h = None, 0, 0
                        if (cname or aid) and rect and w > 2 and h > 2:
                            items.append(
                                {
                                    "name": cname or aid,
                                    "control_type": ctype,
                                    "automation_id": aid,
                                    "source": "uia",
                                    "rect": {
                                        "left": int(rect.left),
                                        "top": int(rect.top),
                                        "width": int(w),
                                        "height": int(h),
                                    },
                                    "center_x": int((rect.left + rect.right) / 2),
                                    "center_y": int((rect.top + rect.bottom) / 2),
                                }
                            )
                        _walk(ch, depth + 1)

                _walk(win, 0)
        except Exception:
            pass
        return win_name, items

    def find_elements(
        self,
        query: str,
        window_title: Optional[str] = None,
        control_type: Optional[str] = None,
        ordinal: Optional[int] = None,
        relative_to: Optional[str] = None,
    ) -> dict[str, Any]:
        """Locate interactive UI elements by label, text, type, ordinal, or proximity to another element."""
        win = self.resolve_window(window_title)
        resolved_title = win["title"] if win else (window_title or "")
        proc_name = win.get("process_name", "") if win else ""

        excluded, reason = screen_privacy_history.is_window_excluded(resolved_title, proc_name)
        if excluded:
            return {"ok": False, "privacy_blocked": True, "error": reason}

        if win and not win.get("is_foreground"):
            self.manage_window("focus", target=resolved_title)
            time.sleep(0.1)

        ord_from_q, clean_q = _extract_ordinal(query)
        eff_ordinal = ordinal if ordinal is not None else ord_from_q
        q_low = clean_q.lower()
        # Strip generic role words when matching labels
        role_hint = control_type
        for role_word, uia_type in (
            ("button", "ButtonControl"),
            ("dropdown", "ComboBoxControl"),
            ("menu", "MenuItemControl"),
            ("tab", "TabItemControl"),
            ("link", "HyperlinkControl"),
            ("checkbox", "CheckBoxControl"),
            ("text field", "EditControl"),
            ("input", "EditControl"),
            ("search bar", "EditControl"),
        ):
            if role_word in q_low and not role_hint:
                role_hint = uia_type
            q_low = re.sub(rf"\b{re.escape(role_word)}s?\b", "", q_low).strip()
        q_low = re.sub(r"^(the|a|an)\s+", "", q_low).strip()

        win_name, uia_items = self._collect_uia_elements(resolved_title or None)

        # Optional anchor for relative queries (e.g. "next to the search bar")
        anchor: Optional[dict[str, Any]] = None
        if relative_to:
            rel_low = relative_to.strip().lower()
            for it in uia_items:
                if rel_low in it["name"].lower() or (
                    "search" in rel_low and ("search" in it["name"].lower() or it["control_type"] == "EditControl")
                ):
                    anchor = it
                    break

        matches: list[dict[str, Any]] = []
        for it in uia_items:
            name_low = it["name"].lower()
            score = 0.0
            if q_low:
                if name_low == q_low:
                    score += 100.0
                elif q_low in name_low:
                    score += 70.0 - min(20.0, len(name_low) - len(q_low))
                elif all(tok in name_low for tok in q_low.split() if len(tok) > 1):
                    score += 55.0
                else:
                    continue
            else:
                if role_hint and it["control_type"] == role_hint:
                    score += 40.0
                elif anchor:
                    score += 25.0
                else:
                    continue

            if role_hint and it["control_type"] == role_hint:
                score += 20.0

            if anchor:
                dx = it["center_x"] - anchor["center_x"]
                dy = it["center_y"] - anchor["center_y"]
                dist = (dx * dx + dy * dy) ** 0.5
                if dist < 5:
                    continue
                if dist > 450:
                    continue
                score += max(0.0, 45.0 - dist / 10.0)

            it_copy = dict(it)
            it_copy["score"] = round(score, 1)
            matches.append(it_copy)

        # Fallback to native Windows 11 WinRT OCR if UIA found no match
        if not matches and q_low:
            ocr_res = screen_inspector.find_text_on_screen(q_low)
            if ocr_res.get("ok"):
                for m in ocr_res.get("matches", []):
                    matches.append(
                        {
                            "name": m.get("text", q_low),
                            "control_type": "OcrText",
                            "automation_id": "",
                            "source": "ocr",
                            "rect": {
                                "left": int(m.get("x", 0)),
                                "top": int(m.get("y", 0)),
                                "width": max(12, int(m.get("width", 40))),
                                "height": max(12, int(m.get("height", 20))),
                            },
                            "center_x": int(m.get("center_x", 0)),
                            "center_y": int(m.get("center_y", 0)),
                            "score": 60.0,
                        }
                    )

        # Sort by top-to-bottom for ordinal queries, else by score descending
        if eff_ordinal is not None:
            matches.sort(key=lambda m: (m["center_y"], m["center_x"]))
        else:
            matches.sort(key=lambda m: (-m["score"], m["center_y"], m["center_x"]))

        return {
            "ok": len(matches) > 0,
            "window": win_name or resolved_title,
            "process_name": proc_name,
            "query": query,
            "ordinal": eff_ordinal,
            "count": len(matches),
            "matches": matches[:20],
        }

    def interact_element(
        self,
        target: str,
        action: str = "click",
        value: Optional[str] = None,
        window_title: Optional[str] = None,
        ordinal: Optional[int] = None,
        relative_to: Optional[str] = None,
        verify: bool = True,
        highlight: bool = True,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Find an element dynamically, highlight it, interact with it, and verify the result."""
        found = self.find_elements(
            query=target,
            window_title=window_title,
            ordinal=ordinal,
            relative_to=relative_to,
        )
        if found.get("privacy_blocked"):
            return found
        if not found.get("ok") or not found.get("matches"):
            return {
                "ok": False,
                "error": f"Could not find '{target}' in '{found.get('window') or 'active window'}'.",
            }

        matches = found["matches"]
        eff_ordinal = found.get("ordinal")
        win_title = found.get("window", "")
        proc_name = found.get("process_name", "")

        # Disambiguate if multiple equally strong distinct candidates match and no ordinal was given
        if eff_ordinal is None and len(matches) >= 2:
            top_score = matches[0]["score"]
            close = [m for m in matches[:5] if (top_score - m["score"]) <= 4.0 and m["name"].lower() != matches[0]["name"].lower()]
            if close:
                return {
                    "ok": False,
                    "needs_disambiguation": True,
                    "window": win_title,
                    "message": f"Multiple elements match '{target}'. Which one did you mean?",
                    "candidates": [
                        {"index": i + 1, "name": m["name"], "type": m["control_type"], "center": [m["center_x"], m["center_y"]]}
                        for i, m in enumerate(matches[:5])
                    ],
                }

        if eff_ordinal is not None:
            idx = eff_ordinal - 1 if eff_ordinal > 0 else len(matches) + eff_ordinal
            if idx < 0 or idx >= len(matches):
                return {"ok": False, "error": f"Requested match #{eff_ordinal}, but only {len(matches)} found."}
            chosen = matches[idx]
        else:
            chosen = matches[0]

        # Safety check (email send, destructive actions)
        safety = screen_privacy_history.check_action_safety(chosen["name"], window_title=win_title, action_kind=action)
        if safety.get("blocked"):
            return {"ok": False, "blocked": True, "error": safety["reason"]}
        if safety.get("requires_confirmation") and not confirmed:
            return {"ok": False, "requires_confirmation": True, "target": chosen["name"], "error": safety["reason"]}

        rect = chosen["rect"]
        cx, cy = int(chosen["center_x"]), int(chosen["center_y"])

        if highlight:
            screen_privacy_history.highlight_rect(rect["left"], rect["top"], rect["width"], rect["height"])
            time.sleep(0.18)

        before_hash = _screen_region_hash(rect["left"] - 40, rect["top"] - 40, rect["width"] + 80, rect["height"] + 80) if verify else ""
        before_title = (screen_inspector.get_active_window().get("name") or "") if verify else ""

        act = action.strip().lower()
        undo_hint: dict[str, Any] = {}
        if act == "click":
            pyautogui.click(x=cx, y=cy, button="left", clicks=1)
        elif act == "double_click":
            pyautogui.click(x=cx, y=cy, button="left", clicks=2)
        elif act == "right_click":
            pyautogui.click(x=cx, y=cy, button="right", clicks=1)
            undo_hint = {"kind": "hotkey", "keys": ["escape"]}
        elif act == "middle_click":
            pyautogui.click(x=cx, y=cy, button="middle", clicks=1)
        elif act == "hover":
            pyautogui.moveTo(cx, cy, duration=0.18)
        elif act == "select_option":
            pyautogui.click(x=cx, y=cy, button="left", clicks=1)
            time.sleep(0.28)
            if value:
                opt = self.find_elements(query=value, window_title=win_title)
                if opt.get("ok") and opt.get("matches"):
                    o = opt["matches"][0]
                    pyautogui.click(x=int(o["center_x"]), y=int(o["center_y"]))
                else:
                    pyautogui.write(value, interval=0.02)
                    pyautogui.press("enter")
        else:
            return {"ok": False, "error": f"Unsupported element action '{action}'."}

        verified = True
        verify_note = "Action executed."
        if verify and act != "hover":
            time.sleep(0.25)
            after_hash = _screen_region_hash(rect["left"] - 40, rect["top"] - 40, rect["width"] + 80, rect["height"] + 80)
            after_title = screen_inspector.get_active_window().get("name") or ""
            changed = (before_hash != after_hash) or (before_title != after_title)
            verified = bool(changed)
            verify_note = (
                f"Verified: window changed to '{after_title}'."
                if before_title != after_title
                else ("Verified: UI updated after interaction." if changed else "Executed, though no immediate visual change was detected.")
            )

        screen_privacy_history.record_action(
            action_type=f"element_{act}",
            app_name=proc_name,
            window_title=win_title,
            target=chosen["name"],
            detail={"source": chosen["source"], "x": cx, "y": cy, "value": value, "verify_note": verify_note},
            verified=verified,
            undo_hint=undo_hint,
        )

        return {
            "ok": True,
            "action": act,
            "target": chosen["name"],
            "control_type": chosen["control_type"],
            "source": chosen["source"],
            "window": win_title,
            "x": cx,
            "y": cy,
            "verified": verified,
            "verification_note": verify_note,
        }

    # ---- Undo & Recovery ----

    def undo_last_action(self) -> dict[str, Any]:
        """Undo the most recent undoable screen/window/navigation action, or send Ctrl+Z."""
        latest = screen_privacy_history.get_latest_undoable()
        if not latest:
            pyautogui.hotkey("ctrl", "z")
            return {"ok": True, "method": "ctrl+z", "detail": "Sent Ctrl+Z to active application."}

        hint = latest.get("undo_hint") or {}
        kind = hint.get("kind")
        if kind == "window_action":
            return self.manage_window(hint.get("action", "restore"), target=hint.get("target"))
        if kind == "window_resize":
            return self.manage_window(
                "resize",
                target=hint.get("target"),
                x=hint.get("x"),
                y=hint.get("y"),
                width=hint.get("width"),
                height=hint.get("height"),
            )
        if kind == "zoom":
            return self.zoom(direction=hint.get("direction", "reset"), steps=int(hint.get("steps", 1)))
        if kind == "navigate":
            return self.navigate(direction=hint.get("direction", "back"))
        if kind == "scroll":
            return self.smart_scroll(direction=hint.get("direction", "up"), amount=hint.get("amount", "medium"))
        if kind == "hotkey":
            keys = hint.get("keys") or ["ctrl", "z"]
            if len(keys) == 1:
                pyautogui.press(keys[0])
            else:
                pyautogui.hotkey(*keys)
            return {"ok": True, "method": "+".join(keys), "undid_action": latest.get("action_type")}

        pyautogui.hotkey("ctrl", "z")
        return {"ok": True, "method": "ctrl+z", "undid_action": latest.get("action_type")}


universal_controller = UniversalDesktopController()
