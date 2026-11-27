"""Webhook authenticity and encrypted, pseudonymous queue identifiers."""

import hashlib
import hmac

from cryptography.fernet import Fernet


class GatewayCrypto:
    def __init__(self, app_secret: str, hash_secret: str, encryption_key: str):
        if len(app_secret) < 32 or len(hash_secret) < 32:
            raise ValueError("Gateway secrets must be at least 32 characters")
        self._app_secret = app_secret.encode()
        self._hash_secret = hash_secret.encode()
        self._fernet = Fernet(encryption_key.encode())

    def valid_webhook(self, body: bytes, signature: str | None) -> bool:
        if not signature or not signature.startswith("sha256="):
            return False
        supplied = signature.removeprefix("sha256=")
        if len(supplied) != 64 or any(char not in "0123456789abcdef" for char in supplied):
            return False
        expected = hmac.new(self._app_secret, body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(supplied, expected)

    def digest(self, value: str) -> str:
        return hmac.new(self._hash_secret, value.encode(), hashlib.sha256).hexdigest()

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        return self._fernet.decrypt(value.encode()).decode()
