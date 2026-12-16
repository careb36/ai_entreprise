"""A signed git tag as an audit anchor, checked by the backend (issue #830).

``docs/archive/design/AUDIT_ANCHORS.md``, The kinds. When a sprint closes, the
workspace daemon creates an annotated tag ``fabrique/audit/<seq>`` in the
customer's repository whose message is the anchor's statement, signed by
``ssh-keygen -Y sign`` with the key the customer's git config names
(``vscode-daemon/git_audit_tag.py``), and sends the tag object's bytes back.
Nothing the daemon says about those bytes is taken:

- the object id is recomputed here from the bytes, by git's own rule (the
  hash of ``tag <size>\\0`` and the bytes, SHA-1 or SHA-256 as the
  repository's object format says); an id that differs from the daemon's is
  refused;
- the tag's name must be ``fabrique/audit/<seq>`` and its message the
  statement the backend rebuilds from its own row, then one newline;
- the signature must be an SSH signature (OpenSSH's ``PROTOCOL.sshsig``) in
  git's namespace, checked with a public key the Owner registered
  (``anchor_keys``), never with the key the signature carries: that key
  only says which registered key to try.

An auditor checks the same outside the factory: ``git cat-file tag <id>``
in the customer's repository (or its remote) gives the bytes, and ``git tag
-v`` with an allowed-signers file holding the customer's key verifies them.

Pure functions; ``audit_anchors`` records the anchor and re-checks it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import struct
from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from services.platform import anchor_keys

TAG_PREFIX = "fabrique/audit/"
SUBJECT = "workspace.git.tag"
OBJECT_FORMATS = ("sha1", "sha256")
MAX_TAG_BYTES = 16 * 1024
NAMESPACE = b"git"
# The first line of each signature git appends to a tag (gpg-interface.c).
_SIGNATURE_STARTS = (
    b"-----BEGIN PGP SIGNATURE-----",
    b"-----BEGIN PGP MESSAGE-----",
    b"-----BEGIN SIGNED MESSAGE-----",
    b"-----BEGIN SSH SIGNATURE-----",
)
_SSH_BEGIN, _SSH_END = b"-----BEGIN SSH SIGNATURE-----", b"-----END SSH SIGNATURE-----"
_OBJECT_ID = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")


class GitTagError(ValueError):
    """The tag does not hold what the anchor needs; the message says why."""


@dataclass(frozen=True)
class Tag:
    """An annotated tag object, split as git splits it."""

    target: str
    target_type: str
    name: str
    tagger: str
    message: bytes
    payload: bytes  # Everything before the signature: the signed bytes.
    signature: bytes | None


def tag_name(seq: int) -> str:
    return f"{TAG_PREFIX}{seq}"


def object_id(raw: bytes, object_format: str) -> str:
    """The id git gives a tag object of these bytes in a repository of *object_format*."""
    if object_format not in OBJECT_FORMATS:
        raise GitTagError(f"object format {object_format!r} is not sha1 or sha256")
    header = b"tag %d\x00" % len(raw)
    return hashlib.new(object_format, header + raw).hexdigest()


def _signature_start(raw: bytes) -> int:
    """Where the signature starts: the last line that opens one, as git looks."""
    found, offset = len(raw), 0
    for line in raw.splitlines(keepends=True):
        if line.startswith(_SIGNATURE_STARTS):
            found = offset
        offset += len(line)
    return found


def parse(raw: bytes) -> Tag:
    if len(raw) > MAX_TAG_BYTES:
        raise GitTagError(f"the tag object is over {MAX_TAG_BYTES} bytes")
    head, sep, _body = raw.partition(b"\n\n")
    if not sep:
        raise GitTagError("not a tag object: no message")
    fields: dict[str, str] = {}
    for line in head.decode("utf-8", "replace").split("\n"):
        key, _, value = line.partition(" ")
        fields.setdefault(key, value)
    missing = [k for k in ("object", "type", "tag", "tagger") if k not in fields]
    if missing:
        raise GitTagError(f"not a tag object: no {', '.join(missing)}")
    start = max(_signature_start(raw), len(head) + 2)
    return Tag(
        target=fields["object"],
        target_type=fields["type"],
        name=fields["tag"],
        tagger=fields["tagger"],
        message=raw[len(head) + 2 : start],
        payload=raw[:start],
        signature=raw[start:] or None,
    )


# ---------------------------------------------------------------------------
# SSH signatures (OpenSSH PROTOCOL.sshsig)
# ---------------------------------------------------------------------------


def _strings(blob: bytes) -> list[bytes]:
    """The SSH ``string`` fields of *blob* (RFC 4251 5), in order."""
    out, at = [], 0
    while at < len(blob):
        if at + 4 > len(blob):
            raise GitTagError("signature: truncated")
        (size,) = struct.unpack(">I", blob[at : at + 4])
        at += 4
        if at + size > len(blob):
            raise GitTagError("signature: truncated")
        out.append(blob[at : at + size])
        at += size
    return out


def _string(value: bytes) -> bytes:
    return struct.pack(">I", len(value)) + value


def _unarmor(armored: bytes) -> bytes:
    text = armored.strip()
    if not (text.startswith(_SSH_BEGIN) and text.endswith(_SSH_END)):
        if text.startswith((b"-----BEGIN PGP", b"-----BEGIN SIGNED")):
            raise GitTagError("signature: OpenPGP and X.509 are not checked, only SSH")
        raise GitTagError("signature: not an SSH signature")
    inner = text[len(_SSH_BEGIN) : -len(_SSH_END)]
    try:
        return base64.b64decode(b"".join(inner.split()), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise GitTagError("signature: not base64") from exc


def _signature_der(
    sig_type: bytes, sig_data: bytes, key: anchor_keys.PublicKey
) -> bytes:
    if sig_type == b"ssh-ed25519" and isinstance(key, Ed25519PublicKey):
        return sig_data
    if sig_type == b"ecdsa-sha2-nistp256" and isinstance(
        key, ec.EllipticCurvePublicKey
    ):
        r, s = (int.from_bytes(v, "big") for v in _strings(sig_data)[:2])
        return encode_dss_signature(r, s)
    raise GitTagError(
        f"signature: {sig_type.decode('ascii', 'replace')} with a key of another type"
    )


def ssh_signer(
    armored: bytes, payload: bytes, keys: dict[str, anchor_keys.PublicKey]
) -> str:
    """The fingerprint of the registered key in *keys* that made *armored* over *payload*."""
    blob = _unarmor(armored)
    if not blob.startswith(b"SSHSIG") or blob[6:10] != b"\x00\x00\x00\x01":
        raise GitTagError("signature: not an SSHSIG version 1 blob")
    fields = _strings(blob[10:])
    if len(fields) != 5:
        raise GitTagError("signature: malformed SSHSIG blob")
    public, namespace, reserved, hash_name, signature = fields
    if namespace != NAMESPACE:
        raise GitTagError("signature: not made in git's namespace")
    if hash_name not in (b"sha256", b"sha512"):
        raise GitTagError("signature: hash is not sha256 or sha512")
    match = [fp for fp, key in keys.items() if anchor_keys.ssh_wire(key) == public]
    if not match:
        raise GitTagError("key_unknown: signed by a key the Owner did not register")
    key = keys[match[0]]
    digest = hashlib.new(hash_name.decode(), payload).digest()
    signed = b"SSHSIG" + b"".join(
        map(_string, (namespace, reserved, hash_name, digest))
    )
    parts = _strings(signature)
    if len(parts) != 2:
        raise GitTagError("signature: malformed SSHSIG signature")
    if not anchor_keys.verify(key, signed, _signature_der(parts[0], parts[1], key)):
        raise GitTagError("signature_invalid: does not verify with the registered key")
    return match[0]


def verify(
    raw: bytes,
    object_format: str,
    seq: int,
    statement: bytes,
    keys: dict[str, anchor_keys.PublicKey],
) -> tuple[str, str, Tag]:
    """The tag's object id (recomputed), the signing key's fingerprint and the tag.

    Raises ``GitTagError`` when the bytes are not a tag ``fabrique/audit/<seq>``
    whose message is *statement* and whose SSH signature verifies with a key
    in *keys*.
    """
    oid = object_id(raw, object_format)
    tag = parse(raw)
    if tag.name != tag_name(seq):
        raise GitTagError(f"tag_invalid: named {tag.name!r}, not {tag_name(seq)!r}")
    if tag.message != statement + b"\n":
        raise GitTagError("tag_invalid: its message is not the anchor's statement")
    if not _OBJECT_ID.match(tag.target):
        raise GitTagError("tag_invalid: it does not point at an object id")
    if tag.signature is None:
        raise GitTagError("signature_invalid: the tag is not signed")
    return oid, ssh_signer(tag.signature, tag.payload, keys), tag
