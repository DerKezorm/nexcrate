"""A message only one iPhone can read.

X25519 with a fresh key pair per message against the device's public key, HKDF-SHA256 over the shared secret with an
empty salt and ``INFO`` to 32 bytes, ChaCha20-Poly1305 with a 12 byte nonce. ``enc`` is the base64 of the ephemeral
public key (32), the nonce (12) and the ciphertext with its tag. The relay and Apple pass it on unread; the app opens it
in its notification extension.
"""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

INFO = b"nexcrate-push-v1"
#: The relay takes ``enc`` up to this length.
MAX_ENC = 3000

_RAW = serialization.Encoding.Raw
_PUBLIC = serialization.PublicFormat.Raw


def _key(shared: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=INFO).derive(shared)


def key_valid(value: str) -> bool:
    """A public X25519 key one can agree with: base64 of 32 bytes, and no point of small order."""
    try:
        raw = base64.b64decode(value, validate=True)
        X25519PrivateKey.generate().exchange(X25519PublicKey.from_public_bytes(raw))
    except (binascii.Error, ValueError):
        return False
    return True


def seal(plaintext: bytes, device_key: str) -> str:
    """``enc`` for the device with this public key. ValueError when the relay would not take it."""
    ephemeral = X25519PrivateKey.generate()
    nonce = os.urandom(12)
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(base64.b64decode(device_key)))
    sealed = ChaCha20Poly1305(_key(shared)).encrypt(nonce, plaintext, None)
    enc = base64.b64encode(ephemeral.public_key().public_bytes(_RAW, _PUBLIC) + nonce + sealed).decode()
    if len(enc) > MAX_ENC:
        raise ValueError("the sealed message is longer than the relay takes")
    return enc


def unseal(enc: str, private_key: bytes) -> bytes:
    """What the app does with ``enc``; the tests open messages with it."""
    raw = base64.b64decode(enc, validate=True)
    shared = X25519PrivateKey.from_private_bytes(private_key).exchange(X25519PublicKey.from_public_bytes(raw[:32]))
    return ChaCha20Poly1305(_key(shared)).decrypt(raw[32:44], raw[44:], None)
