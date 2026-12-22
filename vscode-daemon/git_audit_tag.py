"""``workspace.git.tag``: the audit chain's head as a signed tag in the customer's repository (issue #830).

``docs/archive/design/AUDIT_ANCHORS.md``, the ``git_tag`` anchor. When a sprint
closes, the backend asks for an annotated tag ``fabrique/audit/<seq>`` whose
message is the anchor's statement. The daemon signs it with the SSH key the
person named for this, and only for this, in their git config:

    git config --global fabrique.auditSigningKey ~/.ssh/fabrique_audit

(or in the repository's own config; the value is what ``user.signingKey``
takes: a private key file, a public key whose private half the ssh agent
holds, or ``key::`` and the key). The signature is always an SSH one
(``gpg.format=ssh``, made by the person's ``gpg.ssh.program``, ``ssh-keygen``
by default). One key, one purpose (NIST SP 800-57 Part 1 Rev. 5, 5.2): the
person's commit-signing key is used only if they name it here.

What is signed is held, because whoever can send requests could otherwise
use the key for anything:

- the statement must be an anchor statement in its pinned form (the keys
  ``anchored_at``, ``chain_hash``, ``company_id``, ``seq``, ``type``, ``v``,
  sorted, no spaces) whose ``seq`` is the tag's number; anything else is a
  400 and nothing is signed;
- a tag is never moved, replaced, deleted or pushed. The same tag with the
  same message is answered as it is (``existing``); with another message it
  is ``conflict``, and a number below the highest ``fabrique/audit/*`` tag
  the repository holds is ``behind``: what a rewritten or truncated chain
  would ask for, refused with nothing changed;
- the tag points at the repository's ``HEAD`` commit; the tagger is La
  Fabrique.

Without ``fabrique.auditSigningKey`` the answer is ``not_configured`` and
nothing is changed. A signing that fails (no ``ssh-keygen``, a passphrase
nobody can type: git never prompts, ``git_env.py``) is ``signing_failed``
with git's words. git 2.34 to 2.4x then still writes the tag, unsigned, and
exits 0: that tag, this request's own, is removed by its id at once (the
only tag the daemon ever removes) and the answer is ``signing_failed``.

The reply carries the tag object's bytes (base64), the id git gave it and the
repository's object format. The backend recomputes the id from the bytes and
checks the signature with the key the Owner registered
(``backend/app/services/platform/audit_git_tag.py``): the daemon's word on
either is a claim.
"""

import asyncio
import base64
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import git_boundary
import git_env
from git_workspace import COMMITTER, GitError, run_git

SIGNING_KEY = "fabrique.auditSigningKey"
TAG_PREFIX = "fabrique/audit/"
STATEMENT_TYPE = "la-fabrique.audit-anchor"
STATEMENT_KEYS = frozenset({"anchored_at", "chain_hash", "company_id", "seq", "type", "v"})
MAX_STATEMENT_CHARS = 1024
MAX_TAG_BYTES = 16 * 1024
SIGN_TIMEOUT_SECONDS = 60.0
_TAG = re.compile(r"^fabrique/audit/([1-9][0-9]{0,17})$")
_CHAIN_HASH = re.compile(r"^(hmac-sha256|unsigned):[0-9a-f]{64}$")
_WHEN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_SIGNATURE_LINE = b"-----BEGIN "
_SSH_SIGNATURE = b"\n-----BEGIN SSH SIGNATURE-----\n"


class Refused(ValueError):
    """A request that cannot be served; ``status`` follows HTTP (PROTOCOL.md §4)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def check_statement(tag: Any, statement: Any) -> int:
    """The tag's number, once *statement* is an anchor statement for it in its pinned form."""
    match = _TAG.match(tag) if isinstance(tag, str) else None
    if match is None:
        raise Refused(400, "tag: must be fabrique/audit/<number>")
    if not isinstance(statement, str) or not 0 < len(statement) <= MAX_STATEMENT_CHARS:
        raise Refused(400, "statement: required, at most 1024 characters")
    try:
        body = json.loads(statement)
    except ValueError as exc:
        raise Refused(400, "statement: not JSON") from exc
    if not isinstance(body, dict) or set(body) != STATEMENT_KEYS:
        raise Refused(400, "statement: not an audit anchor statement")
    seq = int(match.group(1))
    if (
        body["type"] != STATEMENT_TYPE
        or body["v"] != 1
        or not _count(body["company_id"])
        or body["seq"] != seq
        or not _count(body["seq"])
        or not isinstance(body["chain_hash"], str)
        or not _CHAIN_HASH.match(body["chain_hash"])
        or not isinstance(body["anchored_at"], str)
        or not _WHEN.match(body["anchored_at"])
    ):
        raise Refused(400, "statement: not an audit anchor statement for this tag")
    if json.dumps(body, sort_keys=True, separators=(",", ":")) != statement:
        raise Refused(400, "statement: not in its pinned form")
    return seq


def _git_bytes(args: list, cwd: Path, stdin: Optional[bytes] = None, timeout: float = 30.0):
    """``git <args>`` with bytes in and out: a tag object is hashed byte for byte."""
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, no shell.
            git_boundary.argv(args, cwd), cwd=str(cwd), env=git_env.env_for(args, cwd), input=stdin,
            capture_output=True, timeout=timeout, check=False,
        )
    except FileNotFoundError as e:
        raise GitError("git is not installed on this machine") from e
    except subprocess.TimeoutExpired as e:
        raise GitError(f"git {args[-1] if args else ''} took more than {timeout:g} s") from e


def _repository(root: Any) -> Path:
    if not isinstance(root, str) or not root:
        raise Refused(400, "workspace_root is required.")
    folder = Path(root).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise Refused(404, f"no such folder on this machine: {root}")
    if run_git(["rev-parse", "--git-dir"], folder, check=False).returncode != 0:
        raise Refused(409, f"not a git repository: {root}")
    return folder


def _read(folder: Path, tag: str) -> Optional[Tuple[str, bytes]]:
    """The annotated tag's object id and bytes, or None when there is no such tag."""
    found = run_git(["rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"], folder, check=False)
    oid = found.stdout.strip()
    if found.returncode != 0 or not oid:
        return None
    if run_git(["cat-file", "-t", oid], folder, check=False).stdout.strip() != "tag":
        raise Refused(409, f"{tag} exists and is not an annotated tag")
    raw = _git_bytes(["cat-file", "tag", oid], folder)
    if raw.returncode != 0 or len(raw.stdout) > MAX_TAG_BYTES:
        raise Refused(409, f"{tag} could not be read back")
    return oid, raw.stdout


def _carries(raw: bytes, statement: str) -> bool:
    """Whether the tag's message is *statement* and one newline, before any signature."""
    body = raw.partition(b"\n\n")[2]
    message = (statement + "\n").encode()
    return body == message or body.startswith(message + _SIGNATURE_LINE)


def _highest(folder: Path) -> Optional[int]:
    listed = run_git(["for-each-ref", "--format=%(refname)", "refs/tags/" + TAG_PREFIX], folder, check=False)
    numbers = [int(m.group(1)) for line in listed.stdout.splitlines()
               if (m := _TAG.match(line.strip()[len("refs/tags/"):]))]
    return max(numbers, default=None)


def _answer(folder: Path, tag: str, found: Tuple[str, bytes], outcome: str, ok: bool) -> Dict[str, Any]:
    oid, raw = found
    object_format = run_git(["rev-parse", "--show-object-format"], folder, check=False).stdout.strip()
    target = raw.split(b"\n", 1)[0].partition(b" ")[2].decode("ascii", "replace")
    return {
        "ok": ok, "outcome": outcome, "tag": tag, "object_id": oid,
        "object_format": object_format or "sha1", "target": target,
        "raw_b64": base64.b64encode(raw).decode("ascii"),
    }


def tag_statement(root: Any, tag: Any, statement: Any) -> Dict[str, Any]:
    """Create (or find) the signed tag *tag* whose message is *statement*; the observation."""
    seq = check_statement(tag, statement)
    folder = _repository(root)
    found = _read(folder, tag)
    if found is not None:
        same = _carries(found[1], statement)
        return _answer(folder, tag, found, "existing" if same else "conflict", same)
    highest = _highest(folder)
    if highest is not None and highest > seq:
        return {"ok": False, "outcome": "behind", "tag": tag, "highest": f"{TAG_PREFIX}{highest}",
                "reason": f"the repository already holds {TAG_PREFIX}{highest}"}
    key = run_git(["config", "--path", "--get", SIGNING_KEY], folder, check=False).stdout.strip()
    if not key:
        return {"ok": False, "outcome": "not_configured", "tag": tag,
                "reason": f"no audit signing key: set git config {SIGNING_KEY} to the SSH key that signs audit tags"}
    head = run_git(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], folder, check=False).stdout.strip()
    if not head:
        raise Refused(409, "the repository has no commit to tag")
    name, email = COMMITTER
    signed = _git_bytes(
        ["-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "gpg.format=ssh",
         "-c", f"user.signingKey={key}", "tag", "-s", "--cleanup=verbatim", "-F", "-", tag, head],
        folder, stdin=(statement + "\n").encode(), timeout=SIGN_TIMEOUT_SECONDS,
    )
    found = _read(folder, tag)
    reason = signed.stderr.decode("utf-8", "replace").strip()[-500:]
    if signed.returncode == 0 and found is not None and _SSH_SIGNATURE not in found[1]:
        # git 2.34 to 2.4x writes the tag unsigned and exits 0 when ssh-keygen
        # fails: this request's own tag, removed by its id, never kept.
        run_git(["update-ref", "-d", f"refs/tags/{tag}", found[0]], folder, check=False)
        return _signing_failed(tag, reason or "git wrote the tag without a signature")
    if signed.returncode != 0 or found is None:
        if found is not None:  # Another request made it meanwhile.
            same = _carries(found[1], statement)
            return _answer(folder, tag, found, "existing" if same else "conflict", same)
        return _signing_failed(tag, reason or "git tag failed")
    return _answer(folder, tag, found, "created", True)


def _signing_failed(tag: str, reason: str) -> Dict[str, Any]:
    return {"ok": False, "outcome": "signing_failed", "tag": tag, "reason": reason,
            "needs_interaction": git_env.needs_interaction(reason)}


async def handle_tag(nc, msg, reply, request_body) -> None:
    """``workspace.git.tag`` → the tag and its bytes, an outcome, or ``{"error": {status, message}}``."""
    data = request_body(msg)
    try:
        body = await asyncio.to_thread(tag_statement, data.get("workspace_root"), data.get("tag"), data.get("statement"))
    except Refused as e:
        body = {"error": {"status": e.status, "message": str(e)}}
    except GitError as e:
        body = {"error": {"status": 409, "message": str(e)}}
    await reply(nc, msg, body)


HANDLERS = (("workspace.git.tag", handle_tag),)
