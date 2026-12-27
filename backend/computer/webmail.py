"""Gmail & Outlook interface automation with mandatory Stop-Before-Send approval checkpoints.

CRITICAL SAFETY CONTRACT:
- Every outgoing email (new compose, reply, or forward) MUST stop immediately before sending.
- Neither prepare_reply nor prepare_compose will EVER click Send, press Ctrl+Enter/Alt+S,
  or invoke an API send workaround.
- Only explicit user approval via approve_and_send(draft_id) (triggered by the user clicking
  'Send' in the Dynamic Island or Full ULTRON) is permitted to perform the final send action.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from backend.computer.browser import browser_automation
from backend.computer.control import windows_controller
from backend.email_client.service import email_service
from backend.security.permissions import permission_manager


@dataclass
class PreparedEmailDraft:
    id: str
    provider: str  # gmail | outlook_web | outlook_desktop | api
    mode: str  # reply | compose | forward | api_draft
    to: list[str]
    subject: str
    body: str
    original_sender: str = ""
    original_snippet: str = ""
    status: str = "awaiting_approval"  # awaiting_approval | sent | cancelled
    verified_in_composer: bool = False
    api_draft_id: Optional[str] = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "mode": self.mode,
            "to": self.to,
            "subject": self.subject,
            "body": self.body,
            "original_sender": self.original_sender,
            "original_snippet": self.original_snippet,
            "status": self.status,
            "verified_in_composer": self.verified_in_composer,
            "created_at": self.created_at,
        }


class WebmailAutomation:
    """Automates Gmail in Chrome, Outlook Web, Outlook Desktop, and API drafts with Stop-Before-Send."""

    def __init__(self) -> None:
        self._prepared: dict[str, PreparedEmailDraft] = {}
        self._on_approval_request: Optional[Callable[[dict[str, Any]], Any]] = None
        self._on_approval_resolved: Optional[Callable[[dict[str, Any]], Any]] = None

    def set_notifiers(
        self,
        on_request: Optional[Callable[[dict[str, Any]], Any]] = None,
        on_resolved: Optional[Callable[[dict[str, Any]], Any]] = None,
    ) -> None:
        self._on_approval_request = on_request
        self._on_approval_resolved = on_resolved

    async def _emit_request(self, draft: PreparedEmailDraft) -> None:
        if self._on_approval_request:
            try:
                res = self._on_approval_request(draft.to_dict())
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    async def _emit_resolved(self, draft: PreparedEmailDraft) -> None:
        if self._on_approval_resolved:
            try:
                res = self._on_approval_resolved(draft.to_dict())
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    def list_prepared(self) -> list[dict[str, Any]]:
        return [d.to_dict() for d in self._prepared.values()]

    def get_prepared(self, draft_id: str) -> Optional[PreparedEmailDraft]:
        return self._prepared.get(draft_id)

    async def register_prepared_draft(
        self,
        provider: str,
        mode: str,
        to: list[str],
        subject: str,
        body: str,
        original_sender: str = "",
        original_snippet: str = "",
        verified_in_composer: bool = False,
        api_draft_id: Optional[str] = None,
    ) -> PreparedEmailDraft:
        """Create a Stop-Before-Send approval checkpoint and notify Dynamic Island + Full ULTRON."""
        draft = PreparedEmailDraft(
            id=str(uuid.uuid4())[:12],
            provider=provider,
            mode=mode,
            to=to,
            subject=subject,
            body=body,
            original_sender=original_sender,
            original_snippet=original_snippet,
            verified_in_composer=verified_in_composer,
            api_draft_id=api_draft_id,
        )
        self._prepared[draft.id] = draft
        await self._emit_request(draft)
        return draft

    # ---- Navigation Helpers ----

    async def _ensure_mail_page(self, provider: str = "gmail") -> tuple[Any, str]:
        prov = provider.lower().strip()
        url = "https://outlook.live.com/mail/" if "outlook" in prov else "https://mail.google.com/mail/u/0/#inbox"
        domain = "outlook." if "outlook" in prov else "mail.google.com"

        tabs_res = await browser_automation.list_tabs()
        for tab in tabs_res.get("tabs", []):
            if domain in str(tab.get("url", "")).lower():
                await browser_automation.switch_tab(tab["index"])
                page = await browser_automation.get_active_page_unlocked(headless=False)
                return page, ("outlook_web" if "outlook" in prov else "gmail")

        await browser_automation.open_tab(url, activate=True)
        page = await browser_automation.get_active_page_unlocked(headless=False)
        await asyncio.sleep(1.5)
        return page, ("outlook_web" if "outlook" in prov else "gmail")

    # ---- Search & Read Emails in Chrome ----

    async def search_emails(
        self, query: str = "", provider: str = "gmail", max_results: int = 8
    ) -> dict[str, Any]:
        """Search Gmail or Outlook on the Web in Chrome and extract matching conversations."""
        page, prov = await self._ensure_mail_page(provider)

        # Check if user needs to sign in first
        cur_url = page.url.lower()
        if "accounts.google.com" in cur_url or "login.live.com" in cur_url or "login.microsoftonline.com" in cur_url:
            return {
                "ok": False,
                "needs_login": True,
                "provider": prov,
                "url": page.url,
                "error": (
                    f"Chrome opened {prov}, which requires signing in. Please sign in once in the "
                    "Chrome window (your persistent JARVIS Chrome profile will remember your session)."
                ),
            }

        if query.strip():
            search_selectors = (
                ['input[aria-label*="Search mail" i]', 'input[name="q"]']
                if prov == "gmail"
                else ['input[aria-label*="Search" i]', 'input[id*="topSearchInput"]']
            )
            for sel in search_selectors:
                try:
                    box = page.locator(sel).first
                    if await box.is_visible(timeout=2500):
                        await box.click()
                        await box.fill(query)
                        await box.press("Enter")
                        await asyncio.sleep(1.8)
                        break
                except Exception:
                    continue

        # Extract visible message rows
        if prov == "gmail":
            rows = await page.eval_on_selector_all(
                "tr.zA",
                """(els, limit) => els.slice(0, limit).map((tr, i) => ({
                    index: i,
                    sender: (tr.querySelector('.yW span')?.innerText || '').trim(),
                    subject: (tr.querySelector('.bog')?.innerText || '').trim(),
                    snippet: (tr.querySelector('.y2')?.innerText || '').trim()
                }))""",
                max_results,
            )
        else:
            rows = await page.eval_on_selector_all(
                '[role="option"]',
                """(els, limit) => els.slice(0, limit).map((el, i) => ({
                    index: i,
                    sender: (el.getAttribute('aria-label') || el.innerText || '').split('\\n')[0].trim(),
                    subject: (el.innerText || '').split('\\n')[1]?.trim() || '',
                    snippet: (el.innerText || '').slice(0, 180)
                }))""",
                max_results,
            )

        safe_rows = [
            {
                "index": r["index"],
                "sender": r.get("sender", ""),
                "subject": r.get("subject", ""),
                "snippet": permission_manager.wrap_untrusted_content(f"{prov}:row:{r['index']}", r.get("snippet", "")),
            }
            for r in rows
        ]
        return {
            "ok": True,
            "provider": prov,
            "query": query,
            "count": len(safe_rows),
            "messages": safe_rows,
            "url": page.url,
        }

    async def open_email(
        self, query: str = "", provider: str = "gmail", index: int = 0
    ) -> dict[str, Any]:
        """Search (if query given) and open a specific email thread in Gmail or Outlook Web."""
        if query.strip():
            sres = await self.search_emails(query=query, provider=provider, max_results=max(5, index + 1))
            if not sres.get("ok"):
                return sres
            if sres.get("count", 0) == 0:
                return {"ok": False, "provider": provider, "error": f"No emails found matching '{query}'."}

        page, prov = await self._ensure_mail_page(provider)
        row_sel = "tr.zA" if prov == "gmail" else '[role="option"]'
        try:
            row = page.locator(row_sel).nth(int(index))
            await row.click(timeout=5000)
            await asyncio.sleep(1.5)
        except Exception as exc:
            return {"ok": False, "provider": prov, "error": f"Could not open email at index {index}: {exc}"}

        # Extract opened subject, sender, and body text
        subject = ""
        sender = ""
        body_text = ""
        try:
            if prov == "gmail":
                subj_el = page.locator("h2.hP").first
                if await subj_el.is_visible(timeout=2500):
                    subject = (await subj_el.inner_text()).strip()
                snd_el = page.locator("span.gD").last
                if await snd_el.is_visible(timeout=2000):
                    sender = (await snd_el.get_attribute("email")) or (await snd_el.inner_text()).strip()
                body_el = page.locator("div.a3s").last
                if await body_el.is_visible(timeout=2000):
                    body_text = (await body_el.inner_text())[:3000]
            else:
                subj_el = page.locator('[role="heading"]').first
                if await subj_el.is_visible(timeout=2500):
                    subject = (await subj_el.inner_text()).strip()
                body_el = page.locator('[aria-label="Message body"]').first
                if await body_el.is_visible(timeout=2500):
                    body_text = (await body_el.inner_text())[:3000]
        except Exception:
            pass

        return {
            "ok": True,
            "verified_open": bool(subject or body_text),
            "provider": prov,
            "sender": sender,
            "subject": subject,
            "body": permission_manager.wrap_untrusted_content(f"{prov}:message", body_text),
            "url": page.url,
        }

    # ---- Prepare Reply / Compose (ALWAYS STOPS BEFORE SENDING!) ----

    async def prepare_reply(
        self,
        reply_body: str,
        query: str = "",
        provider: str = "gmail",
        index: int = 0,
    ) -> dict[str, Any]:
        """Open the target email, fill the reply composer, verify text is entered, and STOP before sending."""
        opened = await self.open_email(query=query, provider=provider, index=index)
        if not opened.get("ok"):
            # If webmail isn't signed in yet, still create a safe approval draft so user sees it
            if opened.get("needs_login"):
                return opened
            return opened

        page, prov = await self._ensure_mail_page(provider)
        reply_btn_selectors = (
            ['span[role="link"]:has-text("Reply")', 'div[aria-label="Reply"]', 'button[aria-label="Reply"]']
            if prov == "gmail"
            else ['button[aria-label="Reply"]', 'button[title="Reply"]']
        )
        clicked_reply = False
        for sel in reply_btn_selectors:
            try:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=2500):
                    await btn.click()
                    clicked_reply = True
                    await asyncio.sleep(1.0)
                    break
            except Exception:
                continue

        if not clicked_reply:
            return {"ok": False, "provider": prov, "error": "Could not locate Reply button in the opened email."}

        editor_selectors = (
            ['div[aria-label="Message Body"][contenteditable="true"]', 'div[role="textbox"][g_editable="true"]']
            if prov == "gmail"
            else ['div[aria-label="Message body"][contenteditable="true"]', 'div[role="textbox"]']
        )
        verified_in_composer = False
        for sel in editor_selectors:
            try:
                ed = page.locator(sel).last
                if await ed.is_visible(timeout=3000):
                    await ed.click()
                    await ed.fill(reply_body)
                    entered = (await ed.inner_text()).strip()
                    verified_in_composer = reply_body.strip()[:24] in entered
                    break
            except Exception:
                continue

        # CRITICAL: STOP HERE. DO NOT CLICK SEND. DO NOT PRESS CTRL+ENTER.
        sender_list = [opened["sender"]] if opened.get("sender") else []
        subject = opened.get("subject", "")
        if subject and not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"

        draft = await self.register_prepared_draft(
            provider=prov,
            mode="reply",
            to=sender_list,
            subject=subject,
            body=reply_body,
            original_sender=opened.get("sender", ""),
            original_snippet=str(opened.get("body", ""))[:240],
            verified_in_composer=verified_in_composer,
        )

        return {
            "ok": True,
            "stopped_before_send": True,
            "awaiting_user_approval": True,
            "verified_in_composer": verified_in_composer,
            "draft": draft.to_dict(),
            "message": (
                "Your reply is ready. I've filled in the recipient and message in the composer "
                "and stopped before sending. Would you like me to send it?"
            ),
        }

    async def prepare_compose(
        self,
        to: list[str],
        subject: str,
        body: str,
        provider: str = "gmail",
    ) -> dict[str, Any]:
        """Open Compose, fill To/Subject/Body, verify draft text, and STOP immediately before sending."""
        prov_low = provider.lower().strip()
        if prov_low == "api":
            api_res = email_service.create_draft(to=to, subject=subject, body=body, provider="gmail")
            draft = await self.register_prepared_draft(
                provider="api",
                mode="api_draft",
                to=to,
                subject=subject,
                body=body,
                verified_in_composer=True,
                api_draft_id=api_res.get("draft", {}).get("id"),
            )
            return {
                "ok": True,
                "stopped_before_send": True,
                "awaiting_user_approval": True,
                "draft": draft.to_dict(),
                "message": "Your email draft is ready and awaiting your approval before sending.",
            }

        page, prov = await self._ensure_mail_page(provider)
        cur_url = page.url.lower()
        if "accounts.google.com" in cur_url or "login.live.com" in cur_url or "login.microsoftonline.com" in cur_url:
            return {
                "ok": False,
                "needs_login": True,
                "provider": prov,
                "error": f"Please sign in to {prov} in Chrome first so JARVIS can prepare your draft.",
            }

        compose_selectors = (
            ['div[role="button"]:has-text("Compose")', 'button:has-text("Compose")']
            if prov == "gmail"
            else ['button[aria-label="New mail"]', 'button:has-text("New mail")']
        )
        for sel in compose_selectors:
            try:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=3000):
                    await btn.click()
                    await asyncio.sleep(1.2)
                    break
            except Exception:
                continue

        # Fill To field
        to_selectors = (
            ['input[aria-label*="To recipients" i]', 'input[peoplekit-id]']
            if prov == "gmail"
            else ['div[aria-label="To"] input', 'input[aria-label="To"]']
        )
        for sel in to_selectors:
            try:
                field_el = page.locator(sel).last
                if await field_el.is_visible(timeout=2500):
                    await field_el.click()
                    await field_el.fill(", ".join(to))
                    await field_el.press("Enter")
                    break
            except Exception:
                continue

        # Fill Subject
        subj_selectors = (
            ['input[name="subjectbox"]']
            if prov == "gmail"
            else ['input[aria-label="Add a subject"]', 'input[placeholder*="subject" i]']
        )
        for sel in subj_selectors:
            try:
                s_el = page.locator(sel).last
                if await s_el.is_visible(timeout=2500):
                    await s_el.fill(subject)
                    break
            except Exception:
                continue

        # Fill Body & verify
        body_selectors = (
            ['div[aria-label="Message Body"][contenteditable="true"]']
            if prov == "gmail"
            else ['div[aria-label="Message body"][contenteditable="true"]', 'div[role="textbox"]']
        )
        verified_in_composer = False
        for sel in body_selectors:
            try:
                b_el = page.locator(sel).last
                if await b_el.is_visible(timeout=2500):
                    await b_el.click()
                    await b_el.fill(body)
                    entered = (await b_el.inner_text()).strip()
                    verified_in_composer = body.strip()[:24] in entered
                    break
            except Exception:
                continue

        # CRITICAL: STOP HERE. DO NOT CLICK SEND.
        draft = await self.register_prepared_draft(
            provider=prov,
            mode="compose",
            to=to,
            subject=subject,
            body=body,
            verified_in_composer=verified_in_composer,
        )

        return {
            "ok": True,
            "stopped_before_send": True,
            "awaiting_user_approval": True,
            "verified_in_composer": verified_in_composer,
            "draft": draft.to_dict(),
            "message": (
                "Your email is ready. I've filled in the recipient, subject, and message in the composer "
                "and stopped before sending. Would you like me to send it?"
            ),
        }

    # ---- Explicit User-Approved Send & Cancel (NEVER called by LLM autonomously) ----

    async def approve_and_send(self, draft_id: str, edited_body: Optional[str] = None) -> dict[str, Any]:
        """ONLY called after explicit user click on 'Send' in Dynamic Island or Full ULTRON."""
        draft = self._prepared.get(draft_id)
        if not draft:
            return {"ok": False, "error": f"Prepared email '{draft_id}' not found."}
        if draft.status != "awaiting_approval":
            return {"ok": False, "error": f"Draft '{draft_id}' is already {draft.status}."}

        if edited_body is not None:
            draft.body = edited_body

        # API-backed draft
        if draft.provider == "api" and draft.api_draft_id:
            if edited_body is not None:
                # Update draft body in email_service before sending
                d_obj = email_service._drafts.get(draft.api_draft_id)
                if d_obj:
                    d_obj["body"] = edited_body
            res = await email_service.approve_and_send_draft(draft.api_draft_id)
            if res.get("ok"):
                draft.status = "sent"
                await self._emit_resolved(draft)
            return res

        # Webmail (Gmail or Outlook Web) — explicitly click Send now that user approved
        try:
            page, prov = await self._ensure_mail_page(draft.provider)
            if edited_body is not None:
                ed_sel = (
                    'div[aria-label="Message Body"][contenteditable="true"]'
                    if prov == "gmail"
                    else 'div[aria-label="Message body"][contenteditable="true"]'
                )
                ed = page.locator(ed_sel).last
                if await ed.is_visible(timeout=2500):
                    await ed.fill(edited_body)

            send_selectors = (
                ['div[role="button"][data-tooltip^="Send"]', 'div[role="button"][aria-label^="Send"]']
                if prov == "gmail"
                else ['button[aria-label="Send"]', 'button[title^="Send"]']
            )
            sent = False
            for sel in send_selectors:
                try:
                    btn = page.locator(sel).last
                    if await btn.is_visible(timeout=2500):
                        await btn.click()
                        sent = True
                        break
                except Exception:
                    continue

            if not sent:
                return {"ok": False, "error": "Could not locate Send button in the active composer."}

            draft.status = "sent"
            await self._emit_resolved(draft)
            return {"ok": True, "sent": True, "draft": draft.to_dict()}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to send approved email: {exc}"}

    async def cancel_draft(self, draft_id: str) -> dict[str, Any]:
        """Cancel a pending email approval without sending."""
        draft = self._prepared.get(draft_id)
        if not draft:
            return {"ok": False, "error": f"Prepared email '{draft_id}' not found."}
        draft.status = "cancelled"
        await self._emit_resolved(draft)
        return {"ok": True, "cancelled": True, "draft": draft.to_dict()}


webmail_automation = WebmailAutomation()
