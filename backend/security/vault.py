"""Encrypted local credential vault.

Stores sensitive credentials (e.g., independent Gemini API key, Gmail/Outlook OAuth tokens)
encrypted at rest using Fernet (AES-128-CBC + HMAC-SHA256).
The master encryption key is stored in the OS credential manager via `keyring`
(Windows Credential Manager) with a local DPAPI/file fallback restricted to the user profile.
Never logs or exposes secret values in ordinary memory or API responses.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken

try:
    import keyring
    KEYRING_AVAILABLE = True
except Exception:
    KEYRING_AVAILABLE = False

from backend.config import DATA_DIR, settings


SERVICE_NAME = "JARVIS_ULTRON_VAULT"
KEY_ACCOUNT = "master_fernet_key"


class CredentialVault:
    """Encrypted key-value store for API keys and OAuth tokens."""

    def __init__(self, vault_path: Optional[Path] = None) -> None:
        self.vault_path = Path(vault_path or settings.vault_path)
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        self._key_file = DATA_DIR / ".vault_key"
        self._fernet = Fernet(self._load_or_create_key())

    def _load_or_create_key(self) -> bytes:
        # 1. Try Windows Credential Manager via keyring
        if KEYRING_AVAILABLE:
            try:
                stored = keyring.get_password(SERVICE_NAME, KEY_ACCOUNT)
                if stored:
                    return stored.encode("utf-8")
            except Exception:
                pass

        # 2. Fallback to local key file in user-private data directory
        if self._key_file.exists():
            return self._key_file.read_bytes().strip()

        # 3. Generate new key and persist
        key = Fernet.generate_key()
        saved_in_keyring = False
        if KEYRING_AVAILABLE:
            try:
                keyring.set_password(SERVICE_NAME, KEY_ACCOUNT, key.decode("utf-8"))
                saved_in_keyring = True
            except Exception:
                saved_in_keyring = False

        if not saved_in_keyring:
            self._key_file.write_bytes(key)
            try:
                os.chmod(self._key_file, stat.S_IRUSR | stat.S_IWUSR)
            except Exception:
                pass
        return key

    def _read_all(self) -> dict[str, Any]:
        if not self.vault_path.exists():
            return {}
        try:
            raw = self.vault_path.read_bytes()
            if not raw:
                return {}
            decrypted = self._fernet.decrypt(raw)
            data = json.loads(decrypted.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (InvalidToken, json.JSONDecodeError):
            return {}

    def _write_all(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data).encode("utf-8")
        encrypted = self._fernet.encrypt(payload)
        self.vault_path.write_bytes(encrypted)

    def set_secret(self, name: str, value: Any) -> None:
        """Store or update a secret in the encrypted vault."""
        data = self._read_all()
        data[name] = value
        self._write_all(data)

    def get_secret(self, name: str, default: Any = None) -> Any:
        """Retrieve a secret from the encrypted vault."""
        return self._read_all().get(name, default)

    def delete_secret(self, name: str) -> bool:
        """Remove a secret from the encrypted vault."""
        data = self._read_all()
        if name in data:
            del data[name]
            self._write_all(data)
            return True
        return False

    def has_secret(self, name: str) -> bool:
        val = self.get_secret(name)
        return val is not None and val != ""

    def list_secret_names(self) -> list[str]:
        """Return only the names of stored secrets (never values)."""
        return sorted(self._read_all().keys())


vault = CredentialVault()
