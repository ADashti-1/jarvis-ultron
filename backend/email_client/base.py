"""Unified email models and draft-and-approval safety structures."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


@dataclass
class EmailMessage:
    id: str
    provider: str       # gmail | outlook
    account: str
    subject: str
    sender: str
    recipients: list[str]
    date: str
    snippet: str
    body: str = ""
    is_unread: bool = False
    has_attachments: bool = False
    attachments: list[dict[str, Any]] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "account": self.account,
            "subject": self.subject,
            "sender": self.sender,
            "recipients": self.recipients,
            "date": self.date,
            "snippet": self.snippet,
            "body": self.body,
            "is_unread": self.is_unread,
            "has_attachments": self.has_attachments,
            "attachments": self.attachments,
            "labels": self.labels,
        }


@dataclass
class EmailDraft:
    draft_id: str = field(default_factory=lambda: str(uuid.uuid4())[:12])
    provider: str = "gmail"
    account: str = ""
    to: list[str] = field(default_factory=list)
    subject: str = ""
    body: str = ""
    reply_to_message_id: Optional[str] = None
    original_message_preview: str = ""
    status: str = "pending_approval"  # pending_approval | sent | discarded
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "draft_id": self.draft_id,
            "provider": self.provider,
            "account": self.account,
            "to": self.to,
            "subject": self.subject,
            "body": self.body,
            "reply_to_message_id": self.reply_to_message_id,
            "original_message_preview": self.original_message_preview,
            "status": self.status,
            "created_at": self.created_at,
        }
