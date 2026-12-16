"""Secrets at rest: Fernet-encrypted credential blobs (ADR/security). Key from env or generated file.

Honesty: the app still has NO user-supplied provider credential path — every endpoint is
configured from the environment (LF_OLLAMA_BASE_URL, LF_HA_URL/LF_HA_TOKEN), and the `credentials`
DB table is defined but never written. So today this store generates and keeps the key at rest, but
there is nothing to encrypt yet. What IS verified by tests: the generated key is stable across
processes (survives a restart while the data volume does), the file is written atomically, and an
unreadable key file raises SecretKeyUnreadable with actionable guidance instead of a bare
cryptography error.
"""
from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet


class SecretKeyUnreadable(Exception):
    """data_dir/secret.key exists but cannot be used as a Fernet key."""


class SecretStore:
    def __init__(self, key: bytes):
        self._fernet = Fernet(key)

    @classmethod
    def from_config(cls, secret_key: str | None, data_dir: Path) -> "SecretStore":
        if secret_key:
            return cls(secret_key.encode())
        key_path = data_dir / "secret.key"
        if key_path.exists():
            raw = key_path.read_bytes().strip()
            try:
                return cls(raw)
            except (ValueError, TypeError) as exc:
                raise SecretKeyUnreadable(
                    f"{key_path} is not a usable Fernet key — it was probably edited, truncated "
                    "or copied with the shell adding a newline. Anything encrypted with the "
                    "previous key cannot be recovered. Fix: restore the original file, set "
                    "LF_SECRET_KEY to the original key, or delete the file to start fresh."
                ) from exc
        data_dir.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        # written atomically: a half-written key file would poison the NEXT startup
        tmp = key_path.with_suffix(".tmp")
        tmp.write_bytes(key)
        os.replace(tmp, key_path)
        try:
            os.chmod(key_path, 0o600)
        except OSError:  # Windows ACLs are inherited; best-effort only
            pass
        return cls(key)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode()
