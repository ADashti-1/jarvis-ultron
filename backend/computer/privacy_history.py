"""Privacy exclusions, sensitive-text redaction, destructive-action detection,
visual element highlighting, and searchable screen action history + undo stack.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.config import DATA_DIR

HISTORY_DB_PATH = DATA_DIR / "screen_control.db"

DEFAULT_PRIVACY_EXCLUSIONS = [
    {"pattern": "1password", "reason": "Password manager (default)", "is_default": 1},
    {"pattern": "bitwarden", "reason": "Password manager (default)", "is_default": 1},
    {"pattern": "keepass", "reason": "Password manager (default)", "is_default": 1},
    {"pattern": "lastpass", "reason": "Password manager (default)", "is_default": 1},
    {"pattern": "dashlane", "reason": "Password manager (default)", "is_default": 1},
    {"pattern": "windows security", "reason": "OS credential prompt (default)", "is_default": 1},
    {"pattern": "credential manager", "reason": "Windows credentials (default)", "is_default": 1},
    {"pattern": "incognito", "reason": "Private browsing window (default)", "is_default": 1},
    {"pattern": "inprivate", "reason": "Private browsing window (default)", "is_default": 1},
]

DESTRUCTIVE_KEYWORDS = (
    "delete permanently",
    "permanently delete",
    "empty recycle bin",
    "format drive",
    "erase disk",
    "place order",
    "confirm purchase",
    "buy now",
    "pay now",
    "submit payment",
    "complete payment",
    "transfer funds",
    "delete account",
    "close account",
    "unsubscribe",
    "reset factory",
)

EMAIL_SEND_KEYWORDS = ("send", "send email", "send message", "send now")

_SECRET_PATTERNS = [
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bsk-[0-9A-Za-z]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bghp_[0-9A-Za-z]{25,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_\s-]?key|token)\s*[:=]\s*\S+"), r"\1: [REDACTED]"),
    (re.compile(r"\b(?:\d[ -]*?){13,16}\b"), "[REDACTED_CARD_NUMBER]"),
]


class ScreenPrivacyAndHistory:
    """Manages privacy exclusions, redaction, visual highlights, and searchable action history."""

    def __init__(self, db_path: Path = HISTORY_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS privacy_exclusions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pattern TEXT UNIQUE NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS screen_action_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    app_name TEXT NOT NULL DEFAULT '',
                    window_title TEXT NOT NULL DEFAULT '',
                    target TEXT NOT NULL DEFAULT '',
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    verified INTEGER NOT NULL DEFAULT 0,
                    undo_hint_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_sah_ts ON screen_action_history(timestamp DESC);
                CREATE INDEX IF NOT EXISTS idx_sah_type ON screen_action_history(action_type);
                """
            )
            now = datetime.now(timezone.utc).isoformat()
            for item in DEFAULT_PRIVACY_EXCLUSIONS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO privacy_exclusions (pattern, reason, enabled, is_default, created_at)
                    VALUES (?, ?, 1, ?, ?)
                    """,
                    (item["pattern"], item["reason"], item["is_default"], now),
                )

    # ---- Privacy Controls ----

    def list_exclusions(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, pattern, reason, enabled, is_default, created_at FROM privacy_exclusions ORDER BY is_default DESC, pattern ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def add_exclusion(self, pattern: str, reason: str = "User excluded") -> dict[str, Any]:
        clean = pattern.strip().lower()
        if not clean:
            return {"ok": False, "error": "Exclusion pattern cannot be empty."}
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO privacy_exclusions (pattern, reason, enabled, is_default, created_at)
                VALUES (?, ?, 1, 0, ?)
                ON CONFLICT(pattern) DO UPDATE SET enabled=1, reason=excluded.reason
                """,
                (clean, reason, now),
            )
        return {"ok": True, "pattern": clean, "reason": reason}

    def remove_exclusion(self, pattern: str) -> dict[str, Any]:
        clean = pattern.strip().lower()
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM privacy_exclusions WHERE pattern = ?", (clean,))
        return {"ok": cur.rowcount > 0, "pattern": clean}

    def set_exclusion_enabled(self, pattern: str, enabled: bool) -> dict[str, Any]:
        clean = pattern.strip().lower()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE privacy_exclusions SET enabled = ? WHERE pattern = ?",
                (1 if enabled else 0, clean),
            )
        return {"ok": cur.rowcount > 0, "pattern": clean, "enabled": enabled}

    def is_window_excluded(self, window_title: str = "", process_name: str = "") -> tuple[bool, str]:
        haystack = f"{window_title} {process_name}".lower().strip()
        if not haystack:
            return False, ""
        for row in self.list_exclusions():
            if not row.get("enabled"):
                continue
            pat = str(row.get("pattern") or "").lower()
            if pat and pat in haystack:
                return True, f"Window matches privacy exclusion '{pat}' ({row.get('reason') or 'excluded'})."
        return False, ""

    def redact_sensitive_text(self, text: str) -> str:
        if not text:
            return ""
        out = text
        for regex, repl in _SECRET_PATTERNS:
            out = regex.sub(repl, out)
        return out

    def check_action_safety(
        self,
        action_label: str,
        window_title: str = "",
        action_kind: str = "click",
    ) -> dict[str, Any]:
        """Detect email-send blocks, destructive actions, or unsaved-work window closes."""
        low_label = (action_label or "").strip().lower()
        low_win = (window_title or "").strip().lower()

        is_mail = any(k in low_win for k in ("gmail", "outlook", "mail -", "compose", "inbox -"))
        if is_mail and low_label in EMAIL_SEND_KEYWORDS:
            return {
                "allowed": False,
                "blocked": True,
                "requires_confirmation": False,
                "reason": "Safety policy blocks auto-clicking 'Send' in email clients. Use the approval workflow.",
            }

        for kw in DESTRUCTIVE_KEYWORDS:
            if kw in low_label:
                return {
                    "allowed": False,
                    "blocked": False,
                    "requires_confirmation": True,
                    "reason": f"Action '{action_label}' appears destructive or irreversible ('{kw}'). Explicit confirmation required.",
                }

        if action_kind == "close_window" and ("*" in window_title or "unsaved" in low_win or "•" in window_title):
            return {
                "allowed": False,
                "blocked": False,
                "requires_confirmation": True,
                "reason": f"Window '{window_title}' appears to have unsaved changes. Confirm before closing.",
            }

        return {"allowed": True, "blocked": False, "requires_confirmation": False, "reason": ""}

    # ---- Visual Element Highlighting (Win32 GDI transient overlay) ----

    def highlight_rect(
        self,
        left: int,
        top: int,
        width: int,
        height: int,
        duration_ms: int = 420,
        color_bgr: int = 0x00FFE500,  # Cyan #00E5FF in Win32 COLORREF (0x00BBGGRR)
        thickness: int = 3,
    ) -> bool:
        """Briefly draw a glowing Win32 GDI border around a screen rect before clicking/capturing."""
        if width <= 2 or height <= 2:
            return False

        def _draw() -> None:
            try:
                import win32con
                import win32gui

                hdc = win32gui.GetDC(0)
                if not hdc:
                    return
                pen = win32gui.CreatePen(win32con.PS_SOLID, thickness, color_bgr)
                old_pen = win32gui.SelectObject(hdc, pen)
                old_brush = win32gui.SelectObject(hdc, win32gui.GetStockObject(win32con.NULL_BRUSH))
                try:
                    x1, y1 = max(0, int(left) - 2), max(0, int(top) - 2)
                    x2, y2 = int(left + width) + 2, int(top + height) + 2
                    win32gui.Rectangle(hdc, x1, y1, x2, y2)
                    time.sleep(max(0.08, min(1.2, duration_ms / 1000.0)))
                finally:
                    win32gui.SelectObject(hdc, old_pen)
                    win32gui.SelectObject(hdc, old_brush)
                    win32gui.DeleteObject(pen)
                    win32gui.ReleaseDC(0, hdc)
                    # Trigger repaint of the highlighted area to erase the transient rectangle cleanly
                    try:
                        win32gui.InvalidateRect(0, (x1 - 4, y1 - 4, x2 + 4, y2 + 4), True)
                    except Exception:
                        pass
            except Exception:
                pass

        t = threading.Thread(target=_draw, daemon=True)
        t.start()
        return True

    # ---- Action History & Undo Stack ----

    def record_action(
        self,
        action_type: str,
        app_name: str = "",
        window_title: str = "",
        target: str = "",
        detail: Optional[dict[str, Any]] = None,
        verified: bool = False,
        undo_hint: Optional[dict[str, Any]] = None,
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO screen_action_history
                (timestamp, action_type, app_name, window_title, target, detail_json, verified, undo_hint_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    action_type,
                    app_name[:120],
                    window_title[:240],
                    target[:240],
                    json.dumps(detail or {}, default=str),
                    1 if verified else 0,
                    json.dumps(undo_hint or {}, default=str),
                ),
            )
            return int(cur.lastrowid or 0)

    def search_history(
        self,
        query: str = "",
        action_type: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM screen_action_history WHERE 1=1"
        params: list[Any] = []
        if action_type:
            sql += " AND action_type = ?"
            params.append(action_type)
        if query:
            q = f"%{query.strip()}%"
            sql += " AND (app_name LIKE ? OR window_title LIKE ? OR target LIKE ? OR detail_json LIKE ?)"
            params.extend([q, q, q, q])
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 200)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["detail"] = json.loads(d.pop("detail_json", "{}") or "{}")
                d["undo_hint"] = json.loads(d.pop("undo_hint_json", "{}") or "{}")
                d["verified"] = bool(d.get("verified"))
                out.append(d)
            return out

    def get_latest_undoable(self) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM screen_action_history WHERE undo_hint_json != '{}' ORDER BY id DESC LIMIT 1"
            ).fetchall()
            if not rows:
                return None
            d = dict(rows[0])
            d["detail"] = json.loads(d.pop("detail_json", "{}") or "{}")
            d["undo_hint"] = json.loads(d.pop("undo_hint_json", "{}") or "{}")
            return d


screen_privacy_history = ScreenPrivacyAndHistory()
