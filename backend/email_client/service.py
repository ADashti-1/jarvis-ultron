"""Unified multi-account Email Service with strict draft-and-approval safety policy."""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from backend.config import settings
from backend.email_client.base import EmailDraft
from backend.email_client.gmail import gmail_client
from backend.email_client.outlook import outlook_client
from backend.security.permissions import PermissionCategory, permission_manager


class EmailService:
    """Orchestrates Gmail and Outlook accounts with draft-first safety and untrusted-content wrapping."""

    def __init__(self) -> None:
        self._drafts: dict[str, EmailDraft] = {}

    def get_status(self) -> dict[str, Any]:
        return {
            "gmail": {
                "client_configured": gmail_client.has_client_config(),
                "accounts": gmail_client.list_accounts(),
            },
            "outlook": {
                "client_configured": outlook_client.has_client_config(),
                "accounts": outlook_client.list_accounts(),
            },
            "autonomous_send_enabled": settings.autonomous_email_send,
            "pending_drafts": [d.to_dict() for d in self._drafts.values() if d.status == "pending_approval"],
        }

    async def search(
        self,
        query: str = "",
        provider: str = "all",
        max_results: int = 10,
        account: Optional[str] = None,
    ) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        errors: list[str] = []

        if provider in ("all", "gmail") and gmail_client.list_accounts():
            try:
                msgs = await asyncio.to_thread(gmail_client.search_messages, query, max_results, account)
                for m in msgs:
                    d = m.to_dict()
                    d["body"] = permission_manager.wrap_untrusted_content(f"gmail:{m.sender}", d["body"])
                    results.append(d)
            except Exception as exc:
                errors.append(f"gmail: {exc}")

        if provider in ("all", "outlook") and outlook_client.list_accounts():
            try:
                msgs = await asyncio.to_thread(outlook_client.search_messages, query, max_results, account)
                for m in msgs:
                    d = m.to_dict()
                    d["body"] = permission_manager.wrap_untrusted_content(f"outlook:{m.sender}", d["body"])
                    results.append(d)
            except Exception as exc:
                errors.append(f"outlook: {exc}")

        if not gmail_client.list_accounts() and not outlook_client.list_accounts():
            return {
                "ok": False,
                "error": "No Gmail or Outlook accounts connected yet. Connect an OAuth 2.0 account in ULTRON Email panel.",
                "messages": [],
            }

        return {"ok": True, "count": len(results), "messages": results, "errors": errors}

    def create_draft(
        self,
        to: list[str],
        subject: str,
        body: str,
        provider: str = "gmail",
        account: str = "",
        reply_to_message_id: Optional[str] = None,
        original_message_preview: str = "",
    ) -> dict[str, Any]:
        """Default safe mode: create a draft requiring explicit user approval before sending."""
        draft = EmailDraft(
            provider=provider,
            account=account,
            to=to,
            subject=subject,
            body=body,
            reply_to_message_id=reply_to_message_id,
            original_message_preview=original_message_preview,
        )
        self._drafts[draft.draft_id] = draft
        return {"ok": True, "draft": draft.to_dict(), "requires_approval": True}

    def list_drafts(self) -> list[dict[str, Any]]:
        return [d.to_dict() for d in self._drafts.values()]

    async def approve_and_send_draft(self, draft_id: str) -> dict[str, Any]:
        draft = self._drafts.get(draft_id)
        if not draft:
            return {"ok": False, "error": f"Draft '{draft_id}' not found."}
        if draft.status != "pending_approval":
            return {"ok": False, "error": f"Draft '{draft_id}' is already {draft.status}."}

        if draft.provider == "outlook":
            res = await asyncio.to_thread(
                outlook_client.send_message, draft.to, draft.subject, draft.body, draft.account or None
            )
        else:
            res = await asyncio.to_thread(
                gmail_client.send_message, draft.to, draft.subject, draft.body, draft.account or None
            )
        draft.status = "sent"
        return {"ok": True, "draft": draft.to_dict(), "send_result": res}

    def discard_draft(self, draft_id: str) -> dict[str, Any]:
        draft = self._drafts.get(draft_id)
        if not draft:
            return {"ok": False, "error": f"Draft '{draft_id}' not found."}
        draft.status = "discarded"
        return {"ok": True, "draft": draft.to_dict()}

    async def download_attachments(
        self, message_id: str, provider: str = "gmail", dest_dir: Optional[str] = None, account: Optional[str] = None
    ) -> dict[str, Any]:
        if provider == "outlook":
            paths = await asyncio.to_thread(outlook_client.download_attachments, message_id, dest_dir, account)
        else:
            paths = await asyncio.to_thread(gmail_client.download_attachments, message_id, dest_dir, account)
        return {"ok": True, "downloaded": paths}


email_service = EmailService()
