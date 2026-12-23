"""The customer's public keys for audit anchors: Ed25519 and ECDSA P-256 (issues #542, #830).

``docs/archive/design/AUDIT_ANCHORS.md``, The customer's key. The Owner registers
the public half of a key the customer holds; the backend checks with it the
signatures the customer's own job, the company's webhook or the customer's
git (``audit_git_tag``) bring back. The private half never reaches the
factory.

Accepted keys, the two a cloud KMS and ``ssh-keygen`` both make:

- **Ed25519**: PEM (SubjectPublicKeyInfo), base64 of its 32 bytes, or an
  OpenSSH line (``ssh-ed25519 AAAA…``). A signature is its 64 bytes.
- **ECDSA P-256**: PEM or an OpenSSH line (``ecdsa-sha2-nistp256 AAAA…``),
  over SHA-256. A signature is DER (``openssl pkeyutl``, AWS KMS, Google
  Cloud KMS) or the raw ``r || s`` of IEEE P1363 (Azure Key Vault), 64 bytes.

A fingerprint is computed here from the key's own bytes, never taken from
the request: ``ed25519:`` and the SHA-256 of the 32 bytes, or
``ecdsa-p256:`` and the SHA-256 of the uncompressed point (X9.62).
"""

from __future__ import annotations

import base64
import binascii
import hashlib

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_public_key,
    load_ssh_public_key,
)

from services.contracts import refusals

PublicKey = Ed25519PublicKey | ec.EllipticCurvePublicKey
SSH_PREFIXES = ("ssh-ed25519 ", "ecdsa-sha2-nistp256 ")
# A DER ECDSA P-256 signature is at most 72 bytes; raw r || s and Ed25519 are 64.
MIN_SIGNATURE_BYTES, MAX_SIGNATURE_BYTES = 8, 72


class InvalidKey(ValueError):
    """Not a key this module accepts; the message says why."""


def supported(key: object) -> bool:
    """Whether *key* is an Ed25519 or an ECDSA P-256 public key."""
    if isinstance(key, Ed25519PublicKey):
        return True
    return isinstance(key, ec.EllipticCurvePublicKey) and isinstance(
        key.curve, ec.SECP256R1
    )


def load(text: str) -> PublicKey:
    """The public key in *text* (PEM, an OpenSSH line, or base64 of Ed25519's 32 bytes)."""
    text = (text or "").strip()
    try:
        if text.startswith("-----BEGIN"):
            key = load_pem_public_key(text.encode())
        elif text.startswith(SSH_PREFIXES):
            key = load_ssh_public_key(text.encode())
        else:
            key = Ed25519PublicKey.from_public_bytes(
                base64.b64decode(text, validate=True)
            )
    except (ValueError, TypeError, binascii.Error, UnsupportedAlgorithm) as exc:
        raise InvalidKey(refusals.say("key_unreadable")) from exc
    if not supported(key):
        raise InvalidKey(refusals.say("key_type"))
    return key  # type: ignore[return-value]


def fingerprint(key: PublicKey) -> str:
    if isinstance(key, Ed25519PublicKey):
        raw = key.public_bytes(Encoding.Raw, PublicFormat.Raw)
        return "ed25519:" + hashlib.sha256(raw).hexdigest()
    point = key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return "ecdsa-p256:" + hashlib.sha256(point).hexdigest()


def pem(key: PublicKey) -> str:
    return key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()


def ssh_wire(key: PublicKey) -> bytes:
    """The key as SSH writes it on the wire (RFC 4253 6.6, RFC 5656 3.1)."""
    line = key.public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH).decode()
    return base64.b64decode(line.split()[1])


def _ecdsa(key: ec.EllipticCurvePublicKey, data: bytes, der: bytes) -> bool:
    try:
        key.verify(der, data, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError):
        return False
    return True


def verify(key: PublicKey, data: bytes, signature: bytes) -> bool:
    """Whether *signature* over *data* verifies with *key*; never raises for a bad one."""
    if isinstance(key, Ed25519PublicKey):
        try:
            key.verify(signature, data)
        except (InvalidSignature, ValueError):
            return False
        return len(signature) == 64
    if len(signature) == 64:  # IEEE P1363: r || s, 32 bytes each.
        raw = encode_dss_signature(
            int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
        )
        if _ecdsa(key, data, raw):
            return True
    return _ecdsa(key, data, signature)
