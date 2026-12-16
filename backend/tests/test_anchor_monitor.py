"""The coverage monitor: an alert when a company's anchors stop covering its chain (issue #830).

``services/integrations/anchor_monitor.py``. Leaving ``covered`` (an anchor
that no longer matches, or rows uncovered past the cadence and the grace)
notifies the Owners and, when anchors go to the webhook, posts a signed event
through the outbox; a tail the next cadence anchor covers alerts nobody.
Also the ECDSA P-256 customer keys and the ``git_tag`` setting.
"""

import base64
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import audit_signing
import crypto
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from egress_fakes import FakeResolver
from models import AuditAnchor, AuditLog, CompanyMember, OutboxEvent
from models.notification import PersonalNotification
from services.integrations import anchor_monitor, anchor_settings, anchoring, webhooks
from services.platform import anchor_keys, audit_anchors, egress
from sqlmodel import select
from test_audit_anchors import company, write


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path, sqlite_session):
    fernet = Fernet.generate_key().decode()
    monkeypatch.setattr(crypto, "_configured_key", lambda: fernet)
    monkeypatch.setattr(egress, "RESOLVER", FakeResolver())
    key = secrets.token_hex(32)
    monkeypatch.setattr(audit_signing, "_configured_key", lambda: key)
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path))
    yield
    sqlite_session.rollback()
    for row in sqlite_session.exec(select(OutboxEvent)).all():
        if row.aggregate_type in ("audit_anchor", "company_webhook", "person"):
            sqlite_session.delete(row)
    sqlite_session.commit()


def setup_company(session, *, webhook=True):
    cid = company()
    owner = 900_000 + secrets.randbelow(90_000)
    session.add(CompanyMember(company_id=cid, user_id=owner, human_role="Owner"))
    session.add(CompanyMember(company_id=cid, user_id=owner + 1, human_role="Viewer"))
    session.commit()
    if webhook:
        webhooks.save(
            session,
            cid,
            url="https://hooks.example.com/a",
            secret=secrets.token_urlsafe(24),
        )
    settings = anchor_settings.save(
        session,
        cid,
        {"enabled": True, "publish_webhook": webhook, "cadence_minutes": 60},
        updated_by="human:owner",
    )
    return cid, owner, settings


def anchor_head(session, cid, status="delivered"):
    at = audit_anchors.head(session, cid)
    anchor = audit_anchors.create(
        session, cid, "webhook", at, reason="cadence", status=status
    )
    session.commit()
    return anchor


def notices(session, cid):
    return session.exec(
        select(PersonalNotification)
        .where(PersonalNotification.company_id == cid)
        .where(PersonalNotification.kind == anchor_monitor.KIND)
    ).all()


def events(session, cid):
    hook = webhooks.get(session, cid)
    return [
        e.payload["body"]
        for e in session.exec(
            select(OutboxEvent).where(OutboxEvent.aggregate_type == "company_webhook")
        ).all()
        if hook is not None and e.payload.get("webhook_id") == hook.id
    ]


def age_rows(session, cid, minutes):
    for row in session.exec(select(AuditLog).where(AuditLog.company_id == cid)).all():
        row.created_at = row.created_at - timedelta(minutes=minutes)
        session.add(row)
    session.commit()


def test_leaving_covered_alerts_the_owners_once_and_the_way_back_is_posted(
    sqlite_session,
):
    cid, owner, settings = setup_company(sqlite_session)
    write(sqlite_session, cid, 2)
    anchor_head(sqlite_session, cid)
    now = datetime.now(UTC)
    assert anchor_monitor.check(sqlite_session, settings, now) == "covered"
    sqlite_session.commit()

    write(sqlite_session, cid)  # a new row: young, the next cadence covers it
    assert anchor_monitor.check(sqlite_session, settings, now) == "covered"
    sqlite_session.commit()
    assert notices(sqlite_session, cid) == []

    age_rows(sqlite_session, cid, 90)  # ...and nothing did, past cadence and grace
    assert anchor_monitor.check(sqlite_session, settings, now) == "stale"
    sqlite_session.commit()
    sent = notices(sqlite_session, cid)
    assert [n.user_id for n in sent] == [owner]  # the Owners, not the Viewer
    assert events(sqlite_session, cid)[-1]["status"] == "stale"
    assert events(sqlite_session, cid)[-1]["event"] == anchor_monitor.EVENT
    alerts = sqlite_session.exec(
        select(AuditLog)
        .where(AuditLog.company_id == cid)
        .where(AuditLog.action == "audit_anchor_coverage_changed")
    ).all()
    assert [a.result["status"] for a in alerts] == ["stale"]

    assert anchor_monitor.check(sqlite_session, settings, now) == "stale"
    sqlite_session.commit()
    assert len(notices(sqlite_session, cid)) == 1  # once, not every check

    anchor_head(sqlite_session, cid)
    assert anchor_monitor.check(sqlite_session, settings, now) == "covered"
    sqlite_session.commit()
    assert events(sqlite_session, cid)[-1]["status"] == "covered"
    assert len(notices(sqlite_session, cid)) == 1


def test_a_mismatch_alerts_even_at_the_first_check(sqlite_session):
    cid, owner, settings = setup_company(sqlite_session, webhook=False)
    write(sqlite_session, cid, 2)
    anchor = anchor_head(sqlite_session, cid)
    anchor.chain_hash = "hmac-sha256:" + "0" * 64  # the chain no longer has it
    sqlite_session.add(anchor)
    sqlite_session.commit()
    assert (
        anchor_monitor.check(sqlite_session, settings, datetime.now(UTC)) == "mismatch"
    )
    sqlite_session.commit()
    assert [n.user_id for n in notices(sqlite_session, cid)] == [owner]
    assert notices(sqlite_session, cid)[0].context == {}


def test_a_first_check_records_its_state_without_alerting(sqlite_session):
    cid, _owner, settings = setup_company(sqlite_session)
    write(sqlite_session, cid, 2)
    age_rows(sqlite_session, cid, 600)
    assert anchor_monitor.check(sqlite_session, settings, datetime.now(UTC)) == "stale"
    sqlite_session.commit()
    assert notices(sqlite_session, cid) == [] and events(sqlite_session, cid) == []
    assert settings.coverage_alert == "stale"


def test_pending_anchors_cover_nothing_but_a_young_tail_waits(sqlite_session):
    cid, _owner, settings = setup_company(sqlite_session, webhook=False)
    write(sqlite_session, cid, 2)
    anchor_head(sqlite_session, cid, status="pending")
    now = datetime.now(UTC)
    assert anchor_monitor.state_of(sqlite_session, settings, now)[0] == "covered"
    later = now + timedelta(minutes=60) + anchor_monitor.GRACE + timedelta(minutes=1)
    state, facts = anchor_monitor.state_of(sqlite_session, settings, later)
    assert (state, facts["coverage"], facts["uncovered_from"]) == (
        "stale",
        "no_anchors",
        1,
    )


def test_the_cadence_loop_checks_each_company_at_most_every_check_interval(
    sqlite_session,
):
    cid, _owner, _settings = setup_company(sqlite_session, webhook=False)
    write(sqlite_session, cid)
    now = datetime.now(UTC)
    anchoring.run_cadence(sqlite_session.get_bind(), now=now)
    sqlite_session.expire_all()
    checked = audit_anchors.settings_for(sqlite_session, cid)
    assert (
        checked.coverage_alert == "covered" and checked.coverage_checked_at is not None
    )
    assert not anchor_monitor.due(checked, now + timedelta(minutes=5))
    assert anchor_monitor.due(
        checked, now + timedelta(minutes=anchor_monitor.CHECK_MINUTES)
    )


# ---------------------------------------------------------------------------
# ECDSA P-256 keys and the git_tag setting
# ---------------------------------------------------------------------------


def test_ecdsa_p256_and_openssh_keys_are_accepted_and_others_refused():
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key()
    point = public.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    pem = public.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    openssh = public.public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ).decode()
    expected = "ecdsa-p256:" + hashlib.sha256(point).hexdigest()
    assert audit_anchors.parse_public_key(pem)[0] == expected
    assert audit_anchors.parse_public_key(openssh + " audit@ci")[0] == expected
    ed = Ed25519PrivateKey.generate().public_key()
    ed_line = ed.public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ).decode()
    assert audit_anchors.parse_public_key(ed_line)[0].startswith("ed25519:")
    for other in (
        ec.generate_private_key(ec.SECP384R1()).public_key(),
        generate_private_key(public_exponent=65537, key_size=2048).public_key(),
    ):
        text = other.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode()
        with pytest.raises(
            audit_anchors.InvalidAnchor, match="only Ed25519 and ECDSA P-256"
        ):
            audit_anchors.parse_public_key(text)


@pytest.mark.parametrize("form", ["der", "raw"])
def test_a_customer_signs_with_an_ecdsa_p256_key(sqlite_session, form):
    cid = company()
    write(sqlite_session, cid, 2)
    private = ec.generate_private_key(ec.SECP256R1())
    pem = (
        private.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    anchor_settings.save(
        sqlite_session, cid, {"add_public_key": pem}, updated_by="human:o"
    )
    seq, chain_hash = audit_anchors.head(sqlite_session, cid)
    now = datetime.now(UTC)
    data = audit_anchors.statement(cid, seq, chain_hash, now)
    der = private.sign(data, ec.ECDSA(hashes.SHA256()))
    if form == "raw":  # IEEE P1363, as Azure Key Vault answers
        r, s = decode_dss_signature(der)
        signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    else:  # DER, as openssl pkeyutl, AWS KMS and Google Cloud KMS answer
        signature = der
    anchor = audit_anchors.record_customer_signature(
        sqlite_session,
        cid,
        seq=seq,
        chain_hash=chain_hash,
        anchored_at=now,
        signature=base64.b64encode(signature).decode(),
    )
    sqlite_session.commit()
    assert anchor.status == "verified" and anchor.key_fingerprint.startswith(
        "ecdsa-p256:"
    )
    assert audit_anchors.coverage(sqlite_session, cid)["status"] == "covered"
    tampered = bytearray(signature)
    tampered[-1] ^= 1
    assert not anchor_keys.verify(anchor_keys.load(pem), data, bytes(tampered))
    stored = sqlite_session.get(AuditAnchor, anchor.id)
    assert stored.receipt["signature"] == base64.b64encode(signature).decode()


def test_the_git_tag_needs_a_registered_key(sqlite_session):
    cid = company()
    with pytest.raises(anchor_settings.InvalidAnchorSettings, match="SSH public key"):
        anchor_settings.save(
            sqlite_session, cid, {"git_tag": True}, updated_by="human:o"
        )
    sqlite_session.rollback()
    line = (
        Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
        )
        .decode()
    )
    anchor_settings.save(
        sqlite_session,
        cid,
        {"git_tag": True, "add_public_key": line},
        updated_by="human:o",
    )
    described = anchor_settings.describe(sqlite_session, cid)
    assert described["git_tag"] is True
    assert "git_tag" in described["kinds"] and described["designed_not_built"] == []
