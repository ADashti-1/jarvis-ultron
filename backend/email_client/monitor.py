"""Intelligent Email Monitoring, AI Importance Detection & Morning Briefing.

READ-ONLY BY DESIGN:
- Only reads/analyses incoming messages from explicitly enabled Gmail/Outlook accounts.
- Never sends, replies, forwards, deletes, modifies, or archives emails.
- Tracks seen message IDs in SQLite to avoid repeatedly downloading or reprocessing entire inboxes.
- Respects per-account toggles, category filters, sensitivity threshold, and quiet hours.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from backend.config import DATA_DIR
from backend.email_client.base import EmailMessage
from backend.email_client.gmail import gmail_client
from backend.email_client.outlook import outlook_client
from backend.security.permissions import permission_manager

MONITOR_DB_PATH = DATA_DIR / "email_monitor.db"

DEFAULT_MONITOR_SETTINGS: dict[str, Any] = {
    "enabled": False,  # Strictly opt-in
    "gmail_enabled": True,
    "outlook_enabled": True,
    "account_toggles": {},  # e.g. {"gmail:user@gmail.com": true, "outlook:user@ucl.ac.uk": true}
    "poll_interval_sec": 120,
    "sensitivity": "medium",  # low | medium | high
    "categories": {
        "action_required": True,
        "university_ucl": True,
        "jobs_internships": True,
        "meetings_schedule": True,
        "financial_security": True,
        "frequent_contacts": True,
        "time_sensitive": True,
    },
    "quiet_hours_enabled": False,
    "quiet_hours_start": "22:30",
    "quiet_hours_end": "07:30",
    "morning_briefing_enabled": True,
    "morning_briefing_time": "08:30",
}

SENSITIVITY_THRESHOLDS = {
    "low": 75,     # Only highest-priority emails
    "medium": 55,  # Balanced (default)
    "high": 38,    # Broader priority alerts
}

PROMO_SUPPRESS_PATTERNS = [
    r"\bunsubscribe\b",
    r"\bnewsletter\b",
    r"\bpromo(tion|tional)?\b",
    r"\b\d+%\s*off\b",
    r"\bspecial offer\b",
    r"\bblack friday\b",
    r"\bweekly digest\b",
    r"\bmarketing\b",
    r"\bno-?reply@.*(marketing|promo|news|offers)",
    r"\bsale ends\b",
]

CATEGORY_RULES: dict[str, tuple[int, list[str], str]] = {
    "university_ucl": (
        48,
        [
            r"@ucl\.ac\.uk",
            r"\bucl\b",
            r"\bmoodle\b",
            r"\bcoursework\b",
            r"\bsubmission\b",
            r"\bexam(ination)?\b",
            r"\bmodule\b",
            r"\blecture\b",
            r"\bprofessor\b",
            r"\bassignment\b",
            r"\bthesis\b",
            r"\brobotics society\b",
        ],
        "UCL / University academic communication",
    ),
    "jobs_internships": (
        46,
        [
            r"\binterview\b",
            r"\binternship\b",
            r"\brecruiter\b",
            r"\bapplication\b",
            r"\bassessment\b",
            r"\boffer\b",
            r"\bhiring\b",
            r"\bshortlisted\b",
            r"\bcoding challenge\b",
            r"\bgraduate\b",
        ],
        "Job / internship opportunity or recruiter message",
    ),
    "meetings_schedule": (
        42,
        [
            r"\bmeeting\b",
            r"\binvitation\b",
            r"\breschedule\b",
            r"\bcalendar\b",
            r"\bzoom\b",
            r"\bteams\b",
            r"\bagenda\b",
            r"\bschedule change\b",
        ],
        "Meeting invitation or schedule change",
    ),
    "financial_security": (
        45,
        [
            r"\bsecurity alert\b",
            r"\bsign-?in\b",
            r"\bverification\b",
            r"\bsuspicious\b",
            r"\bpassword\b",
            r"\binvoice\b",
            r"\bpayment\b",
            r"\bbank\b",
            r"\bfraud\b",
            r"\baccount alert\b",
        ],
        "Financial or account security alert",
    ),
    "time_sensitive": (
        34,
        [
            r"\bdeadline\b",
            r"\burgent\b",
            r"\basap\b",
            r"\bchanged\b",
            r"\bnew deadline\b",
            r"\bdue\s+(today|tomorrow|monday|tuesday|wednesday|thursday|friday)\b",
            r"\bexpires\b",
            r"\bimmediate\b",
        ],
        "Time-sensitive information or deadline",
    ),
    "action_required": (
        32,
        [
            r"\baction required\b",
            r"\bplease reply\b",
            r"\bplease confirm\b",
            r"\brespond\b",
            r"\bcan you\b",
            r"\bcould you\b",
            r"\blet me know\b",
            r"\bawaiting your\b",
            r"\brequired\b",
        ],
        "Requires your response or action",
    ),
}


class EmailMonitorService:
    """Lightweight, read-only background email monitor with AI importance scoring and briefings."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._db_path = db_path or MONITOR_DB_PATH
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self._task: Optional[asyncio.Task[Any]] = None
        self._running = False
        self._on_alert: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None
        self._last_poll_at: float = 0.0
        self._last_error: str = ""

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS monitor_config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS monitored_emails (
                    message_key TEXT PRIMARY KEY,
                    message_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    account TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    snippet TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    score INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    urgency TEXT NOT NULL,
                    response_needed INTEGER NOT NULL,
                    is_important INTEGER NOT NULL,
                    dismissed INTEGER NOT NULL DEFAULT 0,
                    notified_at REAL NOT NULL
                )
                """
            )

    def set_notifier(self, on_alert: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self._on_alert = on_alert

    def get_settings(self) -> dict[str, Any]:
        merged = json.loads(json.dumps(DEFAULT_MONITOR_SETTINGS))
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM monitor_config WHERE key = 'settings'").fetchone()
            if row:
                try:
                    saved = json.loads(row["value"])
                    for k, v in saved.items():
                        if k in ("categories", "account_toggles") and isinstance(v, dict):
                            merged[k].update(v)
                        else:
                            merged[k] = v
                except Exception:
                    pass
        return merged

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_settings()
        for k, v in patch.items():
            if k in ("categories", "account_toggles") and isinstance(v, dict):
                cur[k].update(v)
            elif k in DEFAULT_MONITOR_SETTINGS:
                cur[k] = v
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO monitor_config (key, value) VALUES ('settings', ?)",
                (json.dumps(cur),),
            )
        return cur

    def is_in_quiet_hours(self, cfg: Optional[dict[str, Any]] = None, now: Optional[dt.datetime] = None) -> bool:
        c = cfg or self.get_settings()
        if not c.get("quiet_hours_enabled"):
            return False
        try:
            cur_time = (now or dt.datetime.now()).time()
            sh, sm = [int(x) for x in str(c.get("quiet_hours_start", "22:30")).split(":")]
            eh, em = [int(x) for x in str(c.get("quiet_hours_end", "07:30")).split(":")]
            start = dt.time(sh, sm)
            end = dt.time(eh, em)
            if start <= end:
                return start <= cur_time <= end
            return cur_time >= start or cur_time <= end
        except Exception:
            return False

    def is_account_monitored(self, provider: str, account: str, cfg: Optional[dict[str, Any]] = None) -> bool:
        c = cfg or self.get_settings()
        if not c.get("enabled"):
            return False
        if provider == "gmail" and not c.get("gmail_enabled", True):
            return False
        if provider == "outlook" and not c.get("outlook_enabled", True):
            return False
        toggles = c.get("account_toggles", {})
        key = f"{provider}:{account}"
        if key in toggles:
            return bool(toggles[key])
        return True

    def classify_email(
        self,
        sender: str,
        subject: str,
        snippet: str,
        body: str = "",
        cfg: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Classify email importance, category, urgency, response requirement, and concise summary."""
        c = cfg or self.get_settings()
        enabled_cats = c.get("categories", DEFAULT_MONITOR_SETTINGS["categories"])
        threshold = SENSITIVITY_THRESHOLDS.get(str(c.get("sensitivity", "medium")), 55)

        combined = f"{sender}\n{subject}\n{snippet}\n{body[:1200]}".lower()

        # 1. Promotional / newsletter / spam suppression penalty
        promo_hits = sum(1 for pat in PROMO_SUPPRESS_PATTERNS if re.search(pat, combined))
        score = 10
        matched_categories: list[tuple[str, int, str]] = []

        for cat_key, (weight, patterns, label) in CATEGORY_RULES.items():
            if not enabled_cats.get(cat_key, True):
                continue
            hits = sum(1 for pat in patterns if re.search(pat, combined))
            if hits > 0:
                cat_score = min(weight + (hits - 1) * 8, weight + 22)
                matched_categories.append((cat_key, cat_score, label))

        if matched_categories:
            matched_categories.sort(key=lambda x: x[1], reverse=True)
            primary_cat, top_score, primary_label = matched_categories[0]
            score += top_score
            # Boost when multiple important signals coincide (e.g. UCL + deadline + action required)
            if len(matched_categories) >= 2:
                score += min(24, sum(m[1] for m in matched_categories[1:3]) // 3)
        else:
            primary_cat = "general"
            primary_label = "Routine update"

        # Apply promotional suppression unless it's a critical security alert or UCL deadline
        if promo_hits > 0 and primary_cat not in ("financial_security", "university_ucl"):
            score -= promo_hits * 28

        score = max(0, min(100, score))

        response_needed = any(
            k in ("action_required", "meetings_schedule", "jobs_internships")
            for k, _, _ in matched_categories
        ) or ("?" in subject and score >= 45)

        if score >= 78:
            urgency = "high"
        elif score >= threshold:
            urgency = "medium"
        else:
            urgency = "low"

        is_important = score >= threshold

        reasons = [m[2] for m in matched_categories[:2]]
        reason = "; ".join(reasons) if reasons else ("Promotional or automated message" if promo_hits else "No urgent action detected")

        # Build crisp human-readable summary
        clean_sender = sender.split("<")[0].strip().strip('"') or sender
        clean_snip = re.sub(r"\s+", " ", (snippet or body[:180]).strip())
        if len(clean_snip) > 140:
            clean_snip = clean_snip[:137] + "..."
        action_tag = " Action required." if response_needed else ""
        summary = f"{clean_sender}: {subject}. {clean_snip}{action_tag}".strip()

        return {
            "score": score,
            "category": primary_cat,
            "reason": reason,
            "summary": summary,
            "urgency": urgency,
            "response_needed": response_needed,
            "is_important": is_important,
        }

    async def process_message(self, msg: EmailMessage, cfg: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
        """Deduplicate, classify, persist, and optionally notify Dynamic Island for a single message."""
        mkey = f"{msg.provider}:{msg.account}:{msg.id}"
        with self._conn() as conn:
            exists = conn.execute("SELECT 1 FROM monitored_emails WHERE message_key = ?", (mkey,)).fetchone()
            if exists:
                return None

        c = cfg or self.get_settings()
        classification = self.classify_email(msg.sender, msg.subject, msg.snippet, msg.body, cfg=c)
        now_ts = time.time()

        record = {
            "id": mkey,
            "message_id": msg.id,
            "provider": msg.provider,
            "account": msg.account,
            "sender": msg.sender,
            "subject": msg.subject,
            "snippet": msg.snippet[:280],
            "received_at": msg.date,
            "score": classification["score"],
            "category": classification["category"],
            "reason": classification["reason"],
            "summary": classification["summary"],
            "urgency": classification["urgency"],
            "response_needed": classification["response_needed"],
            "is_important": classification["is_important"],
            "dismissed": False,
            "notified_at": now_ts,
        }

        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO monitored_emails
                (message_key, message_id, provider, account, sender, subject, snippet, received_at,
                 score, category, reason, summary, urgency, response_needed, is_important, dismissed, notified_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    mkey,
                    msg.id,
                    msg.provider,
                    msg.account,
                    msg.sender,
                    msg.subject,
                    msg.snippet[:280],
                    msg.date,
                    record["score"],
                    record["category"],
                    record["reason"],
                    record["summary"],
                    record["urgency"],
                    1 if record["response_needed"] else 0,
                    1 if record["is_important"] else 0,
                    now_ts,
                ),
            )

        if record["is_important"] and not self.is_in_quiet_hours(c):
            if self._on_alert:
                try:
                    await self._on_alert(record)
                except Exception:
                    pass
        return record

    async def poll_once(self) -> dict[str, Any]:
        """Lightweight incremental read-only poll across enabled Gmail and Outlook accounts."""
        cfg = self.get_settings()
        if not cfg.get("enabled"):
            return {"ok": True, "skipped": True, "reason": "Email monitoring is disabled."}

        checked_accounts: list[str] = []
        new_important: list[dict[str, Any]] = []
        errors: list[str] = []

        # Gmail accounts (read-only query: unread recent messages only)
        if cfg.get("gmail_enabled", True):
            for acct in gmail_client.list_accounts():
                if not self.is_account_monitored("gmail", acct, cfg):
                    continue
                checked_accounts.append(f"gmail:{acct}")
                try:
                    msgs = await asyncio.to_thread(gmail_client.search_messages, "is:unread newer_than:2d", 8, acct)
                    for m in msgs:
                        rec = await self.process_message(m, cfg)
                        if rec and rec["is_important"]:
                            new_important.append(rec)
                except Exception as exc:
                    errors.append(f"gmail:{acct}: {exc}")

        # Outlook accounts (read-only query: latest messages)
        if cfg.get("outlook_enabled", True):
            for acct in outlook_client.list_accounts():
                if not self.is_account_monitored("outlook", acct, cfg):
                    continue
                checked_accounts.append(f"outlook:{acct}")
                try:
                    msgs = await asyncio.to_thread(outlook_client.search_messages, "", 8, acct)
                    for m in msgs:
                        if not m.is_unread:
                            continue
                        rec = await self.process_message(m, cfg)
                        if rec and rec["is_important"]:
                            new_important.append(rec)
                except Exception as exc:
                    errors.append(f"outlook:{acct}: {exc}")

        self._last_poll_at = time.time()
        self._last_error = "; ".join(errors) if errors else ""
        return {
            "ok": True,
            "checked_accounts": checked_accounts,
            "new_important_count": len(new_important),
            "new_important": new_important,
            "errors": errors,
        }

    def list_notifications(self, include_dismissed: bool = False, limit: int = 20) -> list[dict[str, Any]]:
        query = "SELECT * FROM monitored_emails WHERE is_important = 1"
        if not include_dismissed:
            query += " AND dismissed = 0"
        query += " ORDER BY notified_at DESC LIMIT ?"
        with self._conn() as conn:
            rows = conn.execute(query, (limit,)).fetchall()
        return [
            {
                "id": r["message_key"],
                "message_id": r["message_id"],
                "provider": r["provider"],
                "account": r["account"],
                "sender": r["sender"],
                "subject": r["subject"],
                "snippet": r["snippet"],
                "received_at": r["received_at"],
                "score": r["score"],
                "category": r["category"],
                "reason": r["reason"],
                "summary": r["summary"],
                "urgency": r["urgency"],
                "response_needed": bool(r["response_needed"]),
                "dismissed": bool(r["dismissed"]),
                "notified_at": r["notified_at"],
            }
            for r in rows
        ]

    def dismiss_notification(self, notification_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            conn.execute("UPDATE monitored_emails SET dismissed = 1 WHERE message_key = ?", (notification_id,))
        return {"ok": True, "id": notification_id, "dismissed": True}

    def generate_briefing(self, hours: int = 24) -> dict[str, Any]:
        """Generate a morning/periodic email briefing with important items, replies needed, deadlines, and digest."""
        since = time.time() - (hours * 3600)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM monitored_emails WHERE notified_at >= ? ORDER BY score DESC, notified_at DESC LIMIT 60",
                (since,),
            ).fetchall()

        important: list[dict[str, Any]] = []
        outstanding_replies: list[dict[str, Any]] = []
        approaching_deadlines: list[dict[str, Any]] = []
        low_priority_count = 0

        for r in rows:
            item = {
                "id": r["message_key"],
                "provider": r["provider"],
                "account": r["account"],
                "sender": r["sender"],
                "subject": r["subject"],
                "category": r["category"],
                "reason": r["reason"],
                "summary": r["summary"],
                "urgency": r["urgency"],
                "response_needed": bool(r["response_needed"]),
                "score": r["score"],
            }
            if r["is_important"]:
                important.append(item)
                if r["response_needed"]:
                    outstanding_replies.append(item)
                if r["category"] in ("university_ucl", "time_sensitive"):
                    approaching_deadlines.append(item)
            else:
                low_priority_count += 1

        return {
            "ok": True,
            "period_hours": hours,
            "generated_at": time.time(),
            "important_count": len(important),
            "important_emails": important[:12],
            "outstanding_replies": outstanding_replies[:8],
            "approaching_deadlines": approaching_deadlines[:8],
            "low_priority_digest": {
                "suppressed_count": low_priority_count,
                "note": f"{low_priority_count} lower-priority / newsletter messages were grouped out of interruptions.",
            },
        }

    def get_status(self) -> dict[str, Any]:
        cfg = self.get_settings()
        return {
            "settings": cfg,
            "running": self._running,
            "in_quiet_hours": self.is_in_quiet_hours(cfg),
            "last_poll_at": self._last_poll_at,
            "last_error": self._last_error,
            "active_alerts": self.list_notifications(include_dismissed=False, limit=10),
            "connected_accounts": {
                "gmail": gmail_client.list_accounts(),
                "outlook": outlook_client.list_accounts(),
            },
        }

    def start_background_loop(self) -> None:
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())

    def stop_background_loop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()

    async def _loop(self) -> None:
        while self._running:
            try:
                cfg = self.get_settings()
                interval = max(30, int(cfg.get("poll_interval_sec", 120)))
                if cfg.get("enabled"):
                    await self.poll_once()
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(60)


email_monitor = EmailMonitorService()
