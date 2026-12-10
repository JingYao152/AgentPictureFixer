"""Unit tests for credential encryption, decryption, and masking."""

from __future__ import annotations

import pytest

from app.services.crypto_svc import decrypt_secret, encrypt_secret, mask_secret


def test_encrypt_decrypt_round_trip() -> None:
    """A stored credential decrypts back to the exact plaintext key."""
    plaintext = "sk-live-0123456789abcdef"

    ciphertext = encrypt_secret(plaintext)

    assert ciphertext != plaintext
    assert plaintext not in ciphertext
    assert decrypt_secret(ciphertext) == plaintext


def test_each_encryption_is_unique() -> None:
    """Fernet uses a fresh nonce, so equal keys never share ciphertext."""
    plaintext = "fal-0123456789abcdef"

    assert encrypt_secret(plaintext) != encrypt_secret(plaintext)


def test_tampered_ciphertext_is_rejected() -> None:
    """A modified token raises instead of returning garbage credentials."""
    ciphertext = encrypt_secret("nvidia-secret")
    tampered = f"{ciphertext[:-1]}A"

    with pytest.raises(ValueError, match="cannot be decrypted"):
        decrypt_secret(tampered)


def test_empty_secret_is_rejected() -> None:
    """Empty provider keys are not persisted as encrypted values."""
    with pytest.raises(ValueError):
        encrypt_secret("")


def test_mask_keeps_only_recognizable_edges() -> None:
    """Masked previews expose at most a short prefix and the last four chars."""
    assert mask_secret("sk-abcdefgh1234") == "sk-****1234"
    assert mask_secret("short") == "****hort"
    assert mask_secret("abc") == "****"
