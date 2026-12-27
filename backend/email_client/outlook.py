"""Official Microsoft Graph API OAuth 2.0 (MSAL) Outlook integration."""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Optional

import httpx

from backend.config import settings
from backend.email_client.base import EmailMessage
from backend.security.vault import vault

try:
    import msal
    MSAL_AVAILABLE = True
except Exception:
    msal = None  # type: ignore
    MSAL_AVAILABLE = False


GRAPH_BASE = "https://graph.microsoft.com/v1.0"
OUTLOOK_READONLY_SCOPES = ["Mail.Read", "User.Read"]
OUTLOOK_SCOPES = ["Mail.ReadWrite", "Mail.Send", "User.Read"]
VAULT_OUTLOOK_CLIENT_ID = "outlook_client_id"
VAULT_OUTLOOK_ACCOUNTS = "outlook_oauth_accounts"


class OutlookClient:
    """Connects to Outlook / Microsoft 365 via Microsoft Graph OAuth 2.0 (MSAL device/interactive flow)."""

    def list_accounts(self) -> list[str]:
        accounts = vault.get_secret(VAULT_OUTLOOK_ACCOUNTS, {}) or {}
        return sorted(accounts.keys())

    def configure_client_id(self, client_id: str) -> None:
        vault.set_secret(VAULT_OUTLOOK_CLIENT_ID, client_id.strip())

    def has_client_config(self) -> bool:
        return bool(vault.get_secret(VAULT_OUTLOOK_CLIENT_ID))

    def authenticate_interactive(self, readonly_only: bool = False) -> dict[str, Any]:
        if not MSAL_AVAILABLE or msal is None:
            return {"ok": False, "error": "MSAL library is not installed."}
        client_id = vault.get_secret(VAULT_OUTLOOK_CLIENT_ID)
        if not client_id:
            return {
                "ok": False,
                "error": "No Azure/Entra Application Client ID configured. Add it in ULTRON Settings.",
            }
        app = msal.PublicClientApplication(
            client_id=client_id,
            authority="https://login.microsoftonline.com/common",
        )
        scopes = OUTLOOK_READONLY_SCOPES if readonly_only else OUTLOOK_SCOPES
        result = app.acquire_token_interactive(scopes=scopes)
        if "access_token" not in result:
            return {"ok": False, "error": result.get("error_description", "Outlook OAuth failed.")}

        token = result["access_token"]
        me = httpx.get(f"{GRAPH_BASE}/me", headers={"Authorization": f"Bearer {token}"}, timeout=10.0)
        me_data = me.json() if me.status_code == 200 else {}
        acct = me_data.get("mail") or me_data.get("userPrincipalName") or "outlook_user"

        accounts = vault.get_secret(VAULT_OUTLOOK_ACCOUNTS, {}) or {}
        accounts[acct] = {
            "access_token": token,
            "refresh_token": result.get("refresh_token", ""),
            "scopes": scopes,
            "readonly_only": readonly_only,
        }
        vault.set_secret(VAULT_OUTLOOK_ACCOUNTS, accounts)
        return {"ok": True, "account": acct, "provider": "outlook", "readonly_only": readonly_only}

    def disconnect_account(self, account: str) -> dict[str, Any]:
        """Disconnect an Outlook account and remove its encrypted OAuth tokens."""
        accounts = vault.get_secret(VAULT_OUTLOOK_ACCOUNTS, {}) or {}
        if account not in accounts:
            return {"ok": False, "error": f"Outlook account '{account}' not found."}
        del accounts[account]
        vault.set_secret(VAULT_OUTLOOK_ACCOUNTS, accounts)
        return {"ok": True, "provider": "outlook", "account": account}

    def _get_headers(self, account: Optional[str] = None) -> tuple[dict[str, str], str]:
        accounts = vault.get_secret(VAULT_OUTLOOK_ACCOUNTS, {}) or {}
        if not accounts:
            raise RuntimeError("No Outlook account connected. Connect via Microsoft OAuth 2.0 in Settings.")
        acct = account if account and account in accounts else sorted(accounts.keys())[0]
        token = accounts[acct]["access_token"]
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, acct

    def search_messages(
        self, query: str = "", max_results: int = 10, account: Optional[str] = None
    ) -> list[EmailMessage]:
        headers, acct = self._get_headers(account)
        params: dict[str, Any] = {"$top": max_results}
        if query:
            params["$search"] = f'"{query}"'
        resp = httpx.get(f"{GRAPH_BASE}/me/messages", headers=headers, params=params, timeout=15.0)
        resp.raise_for_status()
        items = resp.json().get("value", [])
        out: list[EmailMessage] = []
        for m in items:
            sender = m.get("from", {}).get("emailAddress", {}).get("address", "")
            recips = [
                r.get("emailAddress", {}).get("address", "")
                for r in m.get("toRecipients", [])
            ]
            out.append(
                EmailMessage(
                    id=m["id"],
                    provider="outlook",
                    account=acct,
                    subject=m.get("subject", "(No Subject)"),
                    sender=sender,
                    recipients=[r for r in recips if r],
                    date=m.get("receivedDateTime", ""),
                    snippet=m.get("bodyPreview", ""),
                    body=m.get("body", {}).get("content", "")[:6000],
                    is_unread=not bool(m.get("isRead", True)),
                    has_attachments=bool(m.get("hasAttachments", False)),
                )
            )
        return out

    def download_attachments(
        self, message_id: str, dest_dir: Optional[str] = None, account: Optional[str] = None
    ) -> list[str]:
        headers, _ = self._get_headers(account)
        resp = httpx.get(
            f"{GRAPH_BASE}/me/messages/{message_id}/attachments", headers=headers, timeout=15.0
        )
        resp.raise_for_status()
        out_dir = Path(dest_dir).expanduser().resolve() if dest_dir else settings.resolved_downloads()
        out_dir.mkdir(parents=True, exist_ok=True)
        saved: list[str] = []
        for att in resp.json().get("value", []):
            if att.get("contentBytes") and att.get("name"):
                raw = base64.b64decode(att["contentBytes"])
                target = out_dir / Path(att["name"]).name
                target.write_bytes(raw)
                saved.append(str(target))
        return saved

    def mark_as_read(self, message_id: str, account: Optional[str] = None) -> dict[str, Any]:
        headers, acct = self._get_headers(account)
        resp = httpx.patch(
            f"{GRAPH_BASE}/me/messages/{message_id}",
            headers=headers,
            json={"isRead": True},
            timeout=10.0,
        )
        resp.raise_for_status()
        return {"ok": True, "account": acct, "message_id": message_id, "marked_read": True}

    def send_message(
        self, to: list[str], subject: str, body: str, account: Optional[str] = None
    ) -> dict[str, Any]:
        headers, acct = self._get_headers(account)
        payload = {
            "message": {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": {"address": addr}} for addr in to],
            },
            "saveToSentItems": True,
        }
        resp = httpx.post(f"{GRAPH_BASE}/me/sendMail", headers=headers, json=payload, timeout=15.0)
        resp.raise_for_status()
        return {"ok": True, "provider": "outlook", "account": acct}


outlook_client = OutlookClient()
