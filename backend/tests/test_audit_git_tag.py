"""The ``git_tag`` audit anchor: a tag signed in the customer's repository, verified by the backend (issue #830).

At sprint close the daemon signs an annotated tag ``fabrique/audit/<seq>``
whose message is the statement, with the SSH key the customer's git config
names (``vscode-daemon/git_audit_tag.py``); the backend recomputes the tag's
id from its bytes and checks the signature with the key the Owner registered
(``services/platform/audit_git_tag.py``). Real git in ``tmp_path`` with a
throwaway repository and an SSH key made by the test; the machine's git
config is not read (``GIT_CONFIG_GLOBAL``) and the identity is passed with
``-c``.
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import secrets
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import audit_signing
import pytest
from models import AuditAnchor, AuditAnchorSettings, Sprint
from services.platform import audit_anchors, audit_git_tag
from services.platform.agent_service import AgentService
from services.release import audit_tag
from services.workspace import daemon_liveness

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_audit_tag

pytestmark = pytest.mark.skipif(
    shutil.which("ssh-keygen") is None or shutil.which("git") is None,
    reason="needs git and ssh-keygen",
)


def _git_version() -> tuple[int, ...]:
    out = subprocess.run(
        ["git", "--version"], capture_output=True, text=True, check=False
    ).stdout
    found = re.search(r"(\d+)\.(\d+)", out)
    return tuple(int(x) for x in found.groups()) if found else (0, 0)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No machine-wide git config, no ssh agent, the factory's audit key set."""
    if _git_version() < (2, 34):
        pytest.skip("SSH signing needs git 2.34 or newer")
    empty = tmp_path / "gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "audit"))
    key = secrets.token_hex(32)
    monkeypatch.setattr(audit_signing, "_configured_key", lambda: key)


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=Ana", "-c", "user.email=ana@example.com", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def ssh_key(folder: Path, kind: str = "ed25519") -> tuple[Path, str]:
    """A fresh SSH key pair: the private key's path and the public line."""
    path = folder / f"audit_{kind}_{secrets.token_hex(3)}"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", kind, "-N", "", "-C", "audit", "-f", str(path)],
        check=True,
        capture_output=True,
    )
    return path, Path(f"{path}.pub").read_text().strip()


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    (root / "README.md").write_text("# App\n")
    git(root, "add", "README.md")
    git(root, "commit", "-q", "-m", "init")
    return root


def company() -> int:
    return 40_000_000 + secrets.randbelow(10_000_000)


def write(session, company_id: int, n: int = 1) -> None:
    for i in range(n):
        AgentService().audit_interaction(
            session=session,
            interaction_id=f"tag-{secrets.token_hex(4)}",
            agent_id="developer",
            action="execute",
            details={"i": i},
            result={"ok": True},
            decision_signature=None,
            cost_tokens=1,
            company_id=company_id,
        )


def register(session, company_id: int, public: str, git_tag: bool = True) -> str:
    fingerprint, pem = audit_anchors.parse_public_key(public)
    session.add(
        AuditAnchorSettings(
            company_id=company_id,
            enabled=True,
            git_tag=git_tag,
            customer_keys=[
                {
                    "fingerprint": fingerprint,
                    "public_key": pem,
                    "added_at": "x",
                    "retired_at": None,
                }
            ],
        )
    )
    session.commit()
    return fingerprint


def take(session, company_id: int, repo: Path, reply_edit=None) -> AuditAnchor:
    """The sprint close's steps without the event: request, daemon, record."""
    at, anchored_at, request = audit_anchors.git_tag_request(
        session, company_id, str(repo)
    )
    reply = git_audit_tag.tag_statement(
        request["workspace_root"], request["tag"], request["statement"]
    )
    if reply_edit:
        reply = reply_edit(reply)
    anchor = audit_anchors.record_git_tag(session, company_id, at, anchored_at, reply)
    session.commit()
    return anchor


class FakeNats:
    """Answers ``workspace.git.tag`` with the real daemon handler's function."""

    def __init__(self):
        self.asked = []

    async def request(self, subject, payload, timeout):
        self.asked.append(subject)
        return git_audit_tag.tag_statement(
            payload["workspace_root"], payload["tag"], payload["statement"]
        )


@pytest.mark.parametrize("kind", ["ed25519", "ecdsa"])
def test_a_sprint_close_signs_a_tag_the_backend_verifies(
    sqlite_session, repo, tmp_path, monkeypatch, kind
):
    private, public = ssh_key(tmp_path, kind)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    cid = company()
    write(sqlite_session, cid, 3)
    fingerprint = register(sqlite_session, cid, public)
    sprint = Sprint(company_id=cid, sprint_name="S", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    monkeypatch.setattr(audit_tag, "_project_path", lambda _s, _c: str(repo))
    monkeypatch.setattr(daemon_liveness, "announces", lambda *_a, **_k: None)
    nats = FakeNats()

    anchor = asyncio.run(
        audit_tag.tag_after_close(nats, sqlite_session.get_bind(), sprint.id)
    )

    assert nats.asked == ["workspace.git.tag"]
    assert (anchor.kind, anchor.status, anchor.error) == ("git_tag", "verified", None)
    assert anchor.key_fingerprint == fingerprint
    seq = audit_anchors.head(sqlite_session, cid)[0]
    assert anchor.chain_seq == seq
    # The tag is in the customer's repository, with the id the backend recomputed.
    oid = git(repo, "rev-parse", f"refs/tags/fabrique/audit/{seq}")
    assert anchor.external_ref == f"git-tag:{oid}"
    assert git(repo, "cat-file", "-t", oid) == "tag"
    message = git(repo, "cat-file", "tag", oid).split("\n\n", 1)[1]
    assert message.startswith(audit_anchors.anchor_statement(anchor).decode() + "\n")
    report = audit_anchors.coverage(sqlite_session, cid)
    assert report["status"] == "covered" and report["verified_through"] == seq
    # A second close at the same head takes nothing more.
    assert (
        asyncio.run(
            audit_tag.tag_after_close(nats, sqlite_session.get_bind(), sprint.id)
        )
        is None
    )


def test_git_verifies_the_tag_with_the_customers_key_outside_the_factory(
    sqlite_session, repo, tmp_path
):
    private, public = ssh_key(tmp_path)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    cid = company()
    write(sqlite_session, cid)
    register(sqlite_session, cid, public)
    anchor = take(sqlite_session, cid, repo)
    signers = tmp_path / "allowed_signers"
    signers.write_text(f"fabrique@localhost {public}\n")
    done = subprocess.run(
        [
            "git",
            "-c",
            f"gpg.ssh.allowedSignersFile={signers}",
            "tag",
            "-v",
            audit_git_tag.tag_name(anchor.chain_seq),
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert 'Good "git" signature' in done.stderr


def test_a_rewrite_or_a_rewritten_tag_fails_the_coverage(
    sqlite_session, repo, tmp_path
):
    private, public = ssh_key(tmp_path)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    cid = company()
    write(sqlite_session, cid, 2)
    register(sqlite_session, cid, public)
    anchor = take(sqlite_session, cid, repo)
    assert anchor.status == "verified"

    receipt = dict(anchor.receipt)
    raw = base64.b64decode(receipt["raw_b64"])
    forged = raw.replace(b'"seq":', b'"seq": ', 1)
    anchor.receipt = {**receipt, "raw_b64": base64.b64encode(forged).decode()}
    sqlite_session.add(anchor)
    sqlite_session.commit()
    report = audit_anchors.coverage(sqlite_session, cid)
    assert report["status"] == "anchor_mismatch"
    assert report["failures"][0]["reason"].startswith("tag_invalid")

    anchor.receipt = receipt
    anchor.chain_hash = "hmac-sha256:" + "0" * 64
    sqlite_session.add(anchor)
    sqlite_session.commit()
    assert (
        audit_anchors.coverage(sqlite_session, cid)["failures"][0]["reason"]
        == "hash_mismatch"
    )


def test_a_tag_the_repository_holds_for_another_head_is_a_mismatch(
    sqlite_session, repo, tmp_path
):
    private, public = ssh_key(tmp_path)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    cid = company()
    write(sqlite_session, cid, 2)
    register(sqlite_session, cid, public)
    seq, _ = audit_anchors.head(sqlite_session, cid)
    # Signed earlier for this number, over a chain hash the chain no longer has.
    earlier = audit_anchors.statement(
        cid, seq, "hmac-sha256:" + "ef" * 32, audit_anchors.as_utc(datetime.now(UTC))
    ).decode()
    assert git_audit_tag.tag_statement(str(repo), f"fabrique/audit/{seq}", earlier)[
        "ok"
    ]
    anchor = take(sqlite_session, cid, repo)
    assert anchor.status == "failed" and anchor.error.startswith("conflict:")
    assert anchor.receipt["raw_b64"]  # the tag the repository holds, kept
    report = audit_anchors.coverage(sqlite_session, cid)
    assert report["status"] == "anchor_mismatch"
    assert report["failures"][0]["reason"].startswith("conflict:")


def test_without_a_signing_key_nothing_is_signed_and_the_anchor_covers_nothing(
    sqlite_session, repo, tmp_path
):
    _, public = ssh_key(tmp_path)
    cid = company()
    write(sqlite_session, cid)
    register(sqlite_session, cid, public)
    anchor = take(sqlite_session, cid, repo)
    assert anchor.status == "failed"
    assert anchor.error.startswith("not_configured: no audit signing key")
    assert git(repo, "tag", "--list") == ""
    report = audit_anchors.coverage(sqlite_session, cid)
    assert report["status"] == "no_anchors"
    assert report["anchors"][0]["state"] == "undelivered"


def test_a_tag_signed_by_a_key_the_owner_did_not_register_is_not_verified(
    sqlite_session, repo, tmp_path
):
    private, _ = ssh_key(tmp_path)
    _, other_public = ssh_key(tmp_path)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    cid = company()
    write(sqlite_session, cid)
    register(sqlite_session, cid, other_public)
    anchor = take(sqlite_session, cid, repo)
    assert anchor.status == "failed"
    assert anchor.error.startswith("key_unknown")


def test_the_daemons_word_on_the_object_id_is_not_taken(sqlite_session, repo, tmp_path):
    private, public = ssh_key(tmp_path)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    cid = company()
    write(sqlite_session, cid)
    register(sqlite_session, cid, public)
    anchor = take(sqlite_session, cid, repo, lambda r: {**r, "object_id": "a" * 40})
    assert anchor.status == "failed"
    assert "object id" in anchor.error


def _statement(seq: int, chain_hash: str = "hmac-sha256:" + "ab" * 32) -> str:
    return audit_anchors.statement(
        7, seq, chain_hash, datetime(2026, 12, 8, tzinfo=UTC)
    ).decode()


@pytest.mark.parametrize(
    "tag,statement",
    [
        ("fabrique/audit/5", _statement(6)),  # another number
        ("fabrique/audit/5", _statement(5).replace(",", ", ")),  # not the pinned form
        ("fabrique/audit/5", _statement(5)[:-1] + ',"extra":1}'),  # another key
        ("fabrique/audit/5", _statement(5, "sha256:" + "ab" * 32)),  # not a chain hash
        ("fabrique/audit/5", '{"release":"v2.0.0"}'),  # not a statement
        ("v2.0.0", _statement(5)),  # not an audit tag
        ("fabrique/audit/05", _statement(5)),
    ],
)
def test_the_key_signs_only_a_statement_for_its_tag(repo, tmp_path, tag, statement):
    private, _ = ssh_key(tmp_path)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    with pytest.raises(git_audit_tag.Refused) as refused:
        git_audit_tag.tag_statement(str(repo), tag, statement)
    assert refused.value.status == 400
    assert git(repo, "tag", "--list") == ""


def test_a_tag_is_never_moved_and_a_lower_number_is_behind(repo, tmp_path):
    private, _ = ssh_key(tmp_path)
    git(repo, "config", "fabrique.auditSigningKey", str(private))
    made = git_audit_tag.tag_statement(str(repo), "fabrique/audit/5", _statement(5))
    assert (made["ok"], made["outcome"]) == (True, "created")
    oid = made["object_id"]
    assert oid == git(repo, "rev-parse", "refs/tags/fabrique/audit/5")
    assert made["target"] == git(repo, "rev-parse", "HEAD")
    assert made["object_format"] == "sha1"

    again = git_audit_tag.tag_statement(str(repo), "fabrique/audit/5", _statement(5))
    assert (again["ok"], again["outcome"], again["object_id"]) == (
        True,
        "existing",
        oid,
    )

    other = git_audit_tag.tag_statement(
        str(repo), "fabrique/audit/5", _statement(5, "hmac-sha256:" + "cd" * 32)
    )
    assert (other["ok"], other["outcome"]) == (False, "conflict")
    assert git(repo, "rev-parse", "refs/tags/fabrique/audit/5") == oid

    behind = git_audit_tag.tag_statement(str(repo), "fabrique/audit/3", _statement(3))
    assert (behind["ok"], behind["outcome"]) == (False, "behind")
    assert behind["highest"] == "fabrique/audit/5"
    assert git(repo, "tag", "--list") == "fabrique/audit/5"

    git(repo, "tag", "fabrique/audit/9")  # a lightweight tag of that name
    with pytest.raises(git_audit_tag.Refused) as refused:
        git_audit_tag.tag_statement(str(repo), "fabrique/audit/9", _statement(9))
    assert refused.value.status == 409


def test_a_signing_that_fails_says_so_and_leaves_no_tag(repo, tmp_path):
    git(repo, "config", "fabrique.auditSigningKey", str(tmp_path / "no-such-key"))
    reply = git_audit_tag.tag_statement(str(repo), "fabrique/audit/2", _statement(2))
    assert (reply["ok"], reply["outcome"]) == (False, "signing_failed")
    assert reply["reason"]
    assert git(repo, "tag", "--list") == ""


def test_a_folder_that_is_not_a_repository_or_has_no_commit_is_refused(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(git_audit_tag.Refused) as refused:
        git_audit_tag.tag_statement(str(plain), "fabrique/audit/2", _statement(2))
    assert refused.value.status == 409
    with pytest.raises(git_audit_tag.Refused) as refused:
        git_audit_tag.tag_statement(
            str(tmp_path / "gone"), "fabrique/audit/2", _statement(2)
        )
    assert refused.value.status == 404
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    private, _ = ssh_key(tmp_path)
    git(empty, "config", "fabrique.auditSigningKey", str(private))
    with pytest.raises(git_audit_tag.Refused, match="no commit"):
        git_audit_tag.tag_statement(str(empty), "fabrique/audit/2", _statement(2))


def test_the_daemon_is_not_asked_when_it_does_not_announce_the_subject(
    sqlite_session, monkeypatch, tmp_path
):
    _, public = ssh_key(tmp_path)
    cid = company()
    write(sqlite_session, cid)
    register(sqlite_session, cid, public)
    sprint = Sprint(company_id=cid, sprint_name="S", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    monkeypatch.setattr(audit_tag, "_project_path", lambda _s, _c: os.fspath(tmp_path))
    monkeypatch.setattr(daemon_liveness, "announces", lambda *_a, **_k: False)
    nats = FakeNats()
    anchor = asyncio.run(
        audit_tag.tag_after_close(nats, sqlite_session.get_bind(), sprint.id)
    )
    assert nats.asked == []
    assert anchor.status == "failed" and "does not announce" in anchor.error


def test_nothing_is_asked_unless_the_owner_turned_the_tag_on(sqlite_session, tmp_path):
    _, public = ssh_key(tmp_path)
    cid = company()
    write(sqlite_session, cid)
    register(sqlite_session, cid, public, git_tag=False)
    sprint = Sprint(company_id=cid, sprint_name="S", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    nats = FakeNats()
    assert (
        asyncio.run(
            audit_tag.tag_after_close(nats, sqlite_session.get_bind(), sprint.id)
        )
        is None
    )
    assert nats.asked == []


def test_the_tag_object_parser_refuses_what_git_would_not_write():
    with pytest.raises(audit_git_tag.GitTagError):
        audit_git_tag.parse(b"object abc\ntype commit\n")
    with pytest.raises(audit_git_tag.GitTagError):
        audit_git_tag.parse(b"object abc\n\nmessage\n")
    with pytest.raises(audit_git_tag.GitTagError):
        audit_git_tag.object_id(b"x", "md5")
    with pytest.raises(audit_git_tag.GitTagError, match="only SSH"):
        audit_git_tag.ssh_signer(
            b"-----BEGIN PGP SIGNATURE-----\nabc\n-----END PGP SIGNATURE-----\n",
            b"",
            {},
        )
