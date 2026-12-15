"""Failed sign-ins and backoff locks leave a metric, a log line and an audit
row (issue #836; OWASP ASVS 5.0 V16.3, NIST SP 800-92, WSTG-ATHN-03).

The counter has one reason for an unknown email and a wrong phrase, so it
does not tell them apart (``SECURITY.md`` §3.1); no log line holds the
phrase or the email.
"""

import logging
import secrets

import auth_tokens
import pytest
from config import settings
from models import AuditLog, Company, CompanyMember, User
from passwords import hash_password
from prometheus_client import REGISTRY
from services.platform import login_signals, login_throttle
from sqlmodel import select

RIGHT = "long-enough-phrase-836"
WRONG = "not-the-right-phrase-836"


@pytest.fixture(autouse=True)
def signing_key(monkeypatch, tmp_path):
    key = secrets.token_urlsafe(48)
    monkeypatch.setattr(auth_tokens, "_configured_key", lambda: key)
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path))
    login_throttle.reset()
    yield
    login_throttle.reset()


@pytest.fixture
def own_engine(sqlite_session, monkeypatch):
    """The background audit writes through the tests' SQLite engine."""
    monkeypatch.setattr(login_signals, "_engine", lambda: sqlite_session.get_bind())


def _email():
    return f"signals-{secrets.token_hex(6)}@example.com"


def _count(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


def _failures(reason):
    return _count("fabrique_login_failures_total", reason=reason)


def _lockouts():
    return _count("fabrique_login_lockouts_total")


def _login(client, email, phrase):
    return client.post(
        "/v1/auth/login",
        json={"email": email, "password": phrase, "token_delivery": "bearer"},
    )


def _user(session, email, company=True):
    user = User(email=email, full_name="Signals", password_hash=hash_password(RIGHT))
    session.add(user)
    session.commit()
    if company:
        org = Company(company_name=f"Signals {secrets.token_hex(3)}")
        session.add(org)
        session.commit()
        session.add(
            CompanyMember(company_id=org.id, user_id=user.id, human_role="viewer")
        )
        session.commit()
    return user


def test_every_series_exists_from_zero():
    for reason in login_signals.REASONS:
        assert (
            REGISTRY.get_sample_value(
                "fabrique_login_failures_total", {"reason": reason}
            )
            is not None
        )
    assert REGISTRY.get_sample_value("fabrique_login_lockouts_total") is not None


def test_a_failure_raises_the_counter_alike_for_known_and_unknown_emails(
    test_client, sqlite_session
):
    known = _email()
    _user(sqlite_session, known)
    before = _failures("bad_credentials")
    first = _login(test_client, known, WRONG)
    after_known = _failures("bad_credentials")
    second = _login(test_client, _email(), WRONG)
    assert first.status_code == second.status_code == 401
    assert first.json() == second.json() == {"detail": "Invalid email or password"}
    assert after_known == before + 1
    assert _failures("bad_credentials") == before + 2


def test_a_success_counts_nothing(test_client, sqlite_session):
    email = _email()
    _user(sqlite_session, email)
    before = {r: _failures(r) for r in login_signals.REASONS}
    assert _login(test_client, email, RIGHT).status_code == 200
    assert {r: _failures(r) for r in login_signals.REASONS} == before


def test_a_lock_is_counted_logged_and_audited_without_a_secret(
    test_client, sqlite_session, monkeypatch, caplog, own_engine
):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    caplog.set_level(logging.WARNING, logger="fabrique")
    email = _email()
    user = _user(sqlite_session, email)
    lockouts = _lockouts()
    locked = _failures("locked")

    assert _login(test_client, email, WRONG).status_code == 401
    assert _lockouts() == lockouts
    assert _login(test_client, email, WRONG).status_code == 401  # locks
    assert _lockouts() == lockouts + 1
    refused = _login(test_client, email, RIGHT)
    assert refused.status_code == 429
    assert _failures("locked") == locked + 1

    lines = [
        r.getMessage() for r in caplog.records if "login_backoff" in r.getMessage()
    ]
    assert len(lines) == 1
    assert f"account=user:{user.id}" in lines[0]
    assert "lock_seconds=2" in lines[0]
    for secret in (WRONG, RIGHT, email, email.split("@")[0]):
        assert secret not in caplog.text

    rows = sqlite_session.exec(
        select(AuditLog).where(
            AuditLog.action == login_signals.LOCKED_ACTION,
            AuditLog.interaction_id == f"user:{user.id}",
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].company_id is not None
    assert rows[0].result == {"outcome": "locked", "lock_seconds": 2}
    stored = f"{rows[0].details} {rows[0].result}"
    for secret in (WRONG, RIGHT, email):
        assert secret not in stored


def test_an_unknown_email_is_logged_by_a_hash_and_not_audited(
    test_client, sqlite_session, monkeypatch, caplog, own_engine
):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    caplog.set_level(logging.WARNING, logger="fabrique")
    email = _email()
    rows_before = len(
        sqlite_session.exec(
            select(AuditLog).where(AuditLog.action == login_signals.LOCKED_ACTION)
        ).all()
    )
    for _ in range(2):
        assert _login(test_client, email, WRONG).status_code == 401
    assert login_signals.account_ref(email, None) in caplog.text
    assert email not in caplog.text
    assert WRONG not in caplog.text
    rows_after = len(
        sqlite_session.exec(
            select(AuditLog).where(AuditLog.action == login_signals.LOCKED_ACTION)
        ).all()
    )
    assert rows_after == rows_before


def test_the_per_address_limit_is_counted_on_sign_in_only(test_client, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", "1/minute")
    before = _failures("rate_limited")
    codes = [_login(test_client, _email(), WRONG).status_code for _ in range(2)]
    assert codes == [401, 429]
    assert _failures("rate_limited") == before + 1


def test_account_ref_never_holds_the_email():
    ref = login_signals.account_ref(" Someone@Example.com ", None)
    assert ref == login_signals.account_ref("someone@example.com", None)
    assert "someone" not in ref and "example" not in ref
    assert login_signals.account_ref("someone@example.com", 7) == "user:7"


def test_an_unknown_reason_is_not_a_new_series():
    login_signals.record_failure("someone@example.com")
    assert (
        REGISTRY.get_sample_value(
            "fabrique_login_failures_total", {"reason": "someone@example.com"}
        )
        is None
    )


def test_a_failed_audit_is_logged_not_raised(monkeypatch, caplog):
    def broken():
        raise RuntimeError("no database")

    monkeypatch.setattr(login_signals, "_engine", broken)
    caplog.set_level(logging.ERROR, logger="fabrique")
    login_signals.audit_lock(1, 2)
    assert "audit failed" in caplog.text
