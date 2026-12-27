"""Official Gmail API OAuth 2.0 integration (zero passwords, encrypted local token storage)."""
from __future__ import annotations

import base64
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Optional

from backend.config import settings
from backend.email_client.base import EmailMessage
from backend.security.vault import vault

try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    GMAIL_LIBS_AVAILABLE = True
except Exception:
    GMAIL_LIBS_AVAILABLE = False


GMAIL_READONLY_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
]
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
]

VAULT_GMAIL_ACCOUNTS = "gmail_oauth_accounts"
VAULT_GMAIL_CLIENT_CONFIG = "gmail_oauth_client_config"


class GmailClient:
    """Manages one or more Gmail accounts using official Google OAuth 2.0 tokens stored in CredentialVault."""

    def list_accounts(self) -> list[str]:
        accounts = vault.get_secret(VAULT_GMAIL_ACCOUNTS, {}) or {}
        return sorted(accounts.keys())

    def configure_client_secret(self, client_config: dict[str, Any]) -> None:
        vault.set_secret(VAULT_GMAIL_CLIENT_CONFIG, client_config)

    def has_client_config(self) -> bool:
        return bool(vault.get_secret(VAULT_GMAIL_CLIENT_CONFIG))

    def authenticate_interactive(self, readonly_only: bool = False) -> dict[str, Any]:
        """Run local loopback OAuth 2.0 consent flow in the user's browser and store token encrypted."""
        if not GMAIL_LIBS_AVAILABLE:
            return {"ok": False, "error": "Gmail Google API libraries are not installed."}
        client_cfg = vault.get_secret(VAULT_GMAIL_CLIENT_CONFIG)
        if not client_cfg:
            return {
                "ok": False,
                "error": "No Gmail OAuth client_secret JSON configured. Upload your Google Cloud Desktop OAuth JSON in Settings.",
            }
        scopes = GMAIL_READONLY_SCOPES if readonly_only else GMAIL_SCOPES
        flow = InstalledAppFlow.from_client_config(client_cfg, scopes)
        creds = flow.run_local_server(port=0)
        service = build("gmail", "v1", credentials=creds)
        profile = service.users().getProfile(userId="me").execute()
        email_addr = profile.get("emailAddress", "gmail_user")

        accounts = vault.get_secret(VAULT_GMAIL_ACCOUNTS, {}) or {}
        accounts[email_addr] = {
            "token": creds.token,
            "refresh_token": creds.refresh_token,
            "token_uri": creds.token_uri,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "scopes": list(creds.scopes or scopes),
            "readonly_only": readonly_only,
        }
        vault.set_secret(VAULT_GMAIL_ACCOUNTS, accounts)
        return {"ok": True, "account": email_addr, "provider": "gmail", "readonly_only": readonly_only}

    def disconnect_account(self, account: str) -> dict[str, Any]:
        """Disconnect a Gmail account, remove its encrypted token, and attempt OAuth token revocation."""
        accounts = vault.get_secret(VAULT_GMAIL_ACCOUNTS, {}) or {}
        if account not in accounts:
            return {"ok": False, "error": f"Gmail account '{account}' not found."}
        token = accounts[account].get("token")
        del accounts[account]
        vault.set_secret(VAULT_GMAIL_ACCOUNTS, accounts)
        revoked = False
        if token:
            try:
                import httpx
                r = httpx.post("https://oauth2.googleapis.com/revoke", params={"token": token}, timeout=5.0)
                revoked = r.status_code == 200
            except Exception:
                pass
        return {"ok": True, "provider": "gmail", "account": account, "revoked": revoked}

    def _get_service(self, account: Optional[str] = None) -> tuple[Any, str]:
        if not GMAIL_LIBS_AVAILABLE:
            raise RuntimeError("Gmail API libraries not installed.")
        accounts = vault.get_secret(VAULT_GMAIL_ACCOUNTS, {}) or {}
        if not accounts:
            raise RuntimeError("No Gmail account connected. Connect via OAuth 2.0 in ULTRON Email settings.")
        acct = account if account and account in accounts else sorted(accounts.keys())[0]
        token_data = accounts[acct]
        creds = Credentials.from_authorized_user_info(token_data, GMAIL_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            accounts[acct]["token"] = creds.token
            vault.set_secret(VAULT_GMAIL_ACCOUNTS, accounts)
        return build("gmail", "v1", credentials=creds), acct

    def search_messages(
        self, query: str = "", max_results: int = 10, account: Optional[str] = None
    ) -> list[EmailMessage]:
        service, acct = self._get_service(account)
        resp = (
            service.users()
            .messages()
            .list(userId="me", q=query, maxResults=max_results)
            .execute()
        )
        msg_refs = resp.get("messages", [])
        messages: list[EmailMessage] = []
        for ref in msg_refs:
            full = service.users().messages().get(userId="me", id=ref["id"], format="full").execute()
            headers = {h["name"].lower(): h["value"] for h in full.get("payload", {}).get("headers", [])}
            body_text, attachments = self._extract_parts(full.get("payload", {}))
            labels = full.get("labelIds", [])
            messages.append(
                EmailMessage(
                    id=full["id"],
                    provider="gmail",
                    account=acct,
                    subject=headers.get("subject", "(No Subject)"),
                    sender=headers.get("from", ""),
                    recipients=[r.strip() for r in headers.get("to", "").split(",") if r.strip()],
                    date=headers.get("date", ""),
                    snippet=full.get("snippet", ""),
                    body=body_text[:6000],
                    is_unread="UNREAD" in labels,
                    has_attachments=len(attachments) > 0,
                    attachments=attachments,
                    labels=labels,
                )
            )
        return messages

    def _extract_parts(self, payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        body = ""
        attachments: list[dict[str, Any]] = []

        def walk(part: dict[str, Any]) -> None:
            nonlocal body
            fname = part.get("filename")
            part_body = part.get("body", {})
            if fname and part_body.get("attachmentId"):
                attachments.append(
                    {
                        "filename": fname,
                        "attachment_id": part_body["attachmentId"],
                        "size": part_body.get("size", 0),
                        "mime_type": part.get("mimeType", ""),
                    }
                )
            elif part.get("mimeType") == "text/plain" and part_body.get("data") and not body:
                try:
                    body = base64.urlsafe_b64decode(part_body["data"]).decode("utf-8", errors="ignore")
                except Exception:
                    pass
            for sub in part.get("parts", []) or []:
                walk(sub)

        walk(payload)
        return body, attachments

    def download_attachments(
        self, message_id: str, dest_dir: Optional[str] = None, account: Optional[str] = None
    ) -> list[str]:
        service, _ = self._get_service(account)
        full = service.users().messages().get(userId="me", id=message_id, format="full").execute()
        _, attachments = self._extract_parts(full.get("payload", {}))
        out_dir = Path(dest_dir).expanduser().resolve() if dest_dir else settings.resolved_downloads()
        out_dir.mkdir(parents=True, exist_ok=True)
        saved: list[str] = []
        for att in attachments:
            data = (
                service.users()
                .messages()
                .attachments()
                .get(userId="me", messageId=message_id, id=att["attachment_id"])
                .execute()
            )
            raw = base64.urlsafe_b64decode(data["data"])
            target = out_dir / Path(att["filename"]).name
            target.write_bytes(raw)
            saved.append(str(target))
        return saved

    def mark_as_read(self, message_id: str, account: Optional[str] = None) -> dict[str, Any]:
        service, acct = self._get_service(account)
        service.users().messages().modify(
            userId="me", id=message_id, body={"removeLabelIds": ["UNREAD"]}
        ).execute()
        return {"ok": True, "account": acct, "message_id": message_id, "marked_read": True}

    def send_message(
        self, to: list[str], subject: str, body: str, account: Optional[str] = None
    ) -> dict[str, Any]:
        service, acct = self._get_service(account)
        mime = MIMEText(body)
        mime["to"] = ", ".join(to)
        mime["subject"] = subject
        raw = base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")
        sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()
        return {"ok": True, "provider": "gmail", "account": acct, "id": sent.get("id")}


gmail_client = GmailClient()
