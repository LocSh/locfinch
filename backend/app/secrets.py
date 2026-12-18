"""Secrets at rest: Fernet-encrypted credential blobs. Key from env or a generated file.

What this actually protects (corrected 2026-12-16; the paragraph here used to say the
opposite, from a round when no credential had ever been written): a provider credential
entered on the provider pages is Fernet-encrypted into the `credentials` table's
`enc_blob` column (`core/providercfg.py:_put_secret`) and decrypted only when a provider
is built or explicitly revealed. The key comes from `LF_SECRET_KEY` or, when that is
unset, `data_dir/secret.key` — generated once, written atomically, mode 0600 where the
OS supports it, reused on restart.

Pinned by tests rather than claimed: `tests/test_provider_configs.py` reads the row back
and asserts the plaintext is not in `enc_blob` and that a Fernet token (`gAAAAA…`) is,
then decrypts it for the provider; `tests/test_secret_key.py` pins that the generated key
survives a restart, that `LF_SECRET_KEY` wins over the file, and that a corrupt key file
raises SecretKeyUnreadable with actionable guidance instead of a bare cryptography error.

The honest limit: encryption at rest is only as strong as the key's location. With the key
in the same data directory, anyone who can read that directory can read the credentials —
what this stops is a database copy or a backup leaking a plaintext key. `SECURITY.md` at
the repository root states this the same way.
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
