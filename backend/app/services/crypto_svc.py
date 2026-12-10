"""Encrypt and mask user-supplied provider credentials at rest.

The Fernet key is derived from ``settings.secret_key`` with HKDF-SHA256, so a
database dump never yields usable third-party API keys. Rotating
``SECRET_KEY`` invalidates every stored credential; users must re-enter their
keys after a rotation.
"""

from __future__ import annotations

import base64
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import DEFAULT_SECRET_KEY, settings

_KDF_SALT = b"ai-photo-studio/byok/v1"
_KDF_INFO = b"fernet-key"


@lru_cache(maxsize=4)
def _fernet_for(secret: str) -> Fernet:
    """Derive a Fernet instance from a server secret.

    Args:
        secret: Application ``SECRET_KEY`` value.

    Returns:
        Fernet bound to the derived 256-bit key.
    """
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_KDF_SALT,
        info=_KDF_INFO,
    ).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derived))


def _fernet() -> Fernet:
    """Return the Fernet instance for the active application secret.

    Returns:
        Fernet bound to the current server secret.

    Raises:
        RuntimeError: When production still uses the shipped development key.
    """
    if settings.env == "production" and settings.secret_key == DEFAULT_SECRET_KEY:
        raise RuntimeError(
            "SECRET_KEY must be changed before storing provider credentials; "
            "generate one with `openssl rand -hex 32`."
        )
    return _fernet_for(settings.secret_key)


def encrypt_secret(plaintext: str) -> str:
    """Encrypt one provider API key for database storage.

    Args:
        plaintext: Raw provider API key.

    Returns:
        URL-safe Fernet ciphertext token.

    Raises:
        ValueError: When the plaintext is empty.
    """
    if not plaintext:
        raise ValueError("Provider credential cannot be empty")
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt one stored provider API key.

    Args:
        ciphertext: Fernet token previously produced by `encrypt_secret`.

    Returns:
        Plaintext provider API key.

    Raises:
        ValueError: When the token is malformed or was encrypted with another key.
    """
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise ValueError(
            "Stored provider credential cannot be decrypted; re-enter the API key"
        ) from exc


def mask_secret(secret: str) -> str:
    """Render a credential preview without exposing the full secret.

    Args:
        secret: Plaintext provider API key.

    Returns:
        Masked preview such as ``sk-****1234``.
    """
    if len(secret) <= 4:
        return "****"
    suffix = secret[-4:]
    prefix = secret[:3] if len(secret) >= 8 else ""
    return f"{prefix}****{suffix}"
