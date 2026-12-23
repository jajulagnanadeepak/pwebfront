"""Encryption at rest for environment variable values.

Values are sealed with AES-256-GCM. The row's identity is passed as associated
data, so a ciphertext copied onto another row fails to decrypt.
"""

from __future__ import annotations

import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import Settings, decode_key

NONCE_BYTES = 12


class DecryptionError(Exception):
    pass


def key_id(key: bytes) -> str:
    return hashlib.sha256(b"pweb-key-id:" + key).hexdigest()[:12]


class SecretBox:
    def __init__(self, primary: bytes, previous: list[bytes] | None = None) -> None:
        self.primary_id = key_id(primary)
        self._keys = {key_id(key): AESGCM(key) for key in [*(previous or []), primary]}

    @classmethod
    def from_settings(cls, settings: Settings) -> SecretBox:
        return cls(
            decode_key(settings.encryption_key.get_secret_value()),
            [decode_key(key.get_secret_value()) for key in settings.encryption_keys_previous],
        )

    def encrypt(self, plaintext: str, context: str) -> tuple[bytes, str]:
        """Return (nonce + ciphertext, id of the key used)."""
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._keys[self.primary_id].encrypt(nonce, plaintext.encode(), context.encode())
        return nonce + sealed, self.primary_id

    def decrypt(self, blob: bytes, used_key_id: str, context: str) -> str:
        cipher = self._keys.get(used_key_id)
        if cipher is None:
            raise DecryptionError(f"No key with id {used_key_id} is configured")
        try:
            opened = cipher.decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], context.encode())
        except InvalidTag as exc:
            raise DecryptionError("Value failed authentication") from exc
        return opened.decode()
