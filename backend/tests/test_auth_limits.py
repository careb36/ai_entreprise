"""Password sign-in and registration against guessing and enumeration
(issue #541).

- WSTG-v42-ATHN-03: login and registration are limited per client address
  (slowapi), and login per account with a backoff that doubles after
  repeated failures; a locked account is refused before its password is
  checked, and a success clears the record.
- WSTG-v42-IDNT-04: registration answers the same for a new and an existing
  email and leaves the existing account alone; login answers the same for an
  unknown email, a password-less account and a wrong password, after the
  same bcrypt work.
- Issue #836 (OWASP ASVS 5.0 V16.3, NIST SP 800-92): a refused sign-in
  raises ``fabrique_login_failures_total{reason}`` with one reason for an
  unknown email and a wrong password; a lock is counted, logged once without
  the password or the email, and audited for an existing account.
"""

import logging
import secrets

import auth_tokens
import pytest
import routers.auth as auth_router
from config import settings
from models import AuditLog, Company, CompanyMember, User
from passwords import hash_password
from prometheus_client import REGISTRY
from services.platform import login_signals, login_throttle
from sqlmodel import select

PASSWORD = "correct-horse-battery"


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    key = secrets.token_urlsafe(48)
    monkeypatch.setattr(auth_tokens, "_configured_key", lambda: key)
    # Several people register: the mode is chosen here, not the default.
    monkeypatch.setattr(settings, "REGISTRATION_MODE", "open")


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(login_throttle, "time", clock)
    return clock


def _email():
    return f"limits-{secrets.token_hex(6)}@example.com"


def _user(session, email, password=PASSWORD):
    user = User(email=email, full_name="Limits", password_hash=hash_password(password))
    session.add(user)
    session.commit()
    return user


def _login(client, email, password):
    return client.post(
        "/v1/auth/login",
        json={"email": email, "password": password, "token_delivery": "bearer"},
    )


def _register(client, email, password=PASSWORD):
    return client.post(
        "/v1/auth/register",
        json={"email": email, "full_name": "Someone", "password": password},
    )


# -- per client address ----------------------------------------------------


def test_login_is_limited_per_client_address(test_client, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", "3/minute")
    codes = [_login(test_client, _email(), "wrong").status_code for _ in range(4)]
    assert codes[:3] == [401, 401, 401]
    assert codes[3] == 429


def test_registration_is_limited_per_client_address(test_client, monkeypatch):
    monkeypatch.setattr(settings, "REGISTER_RATE_LIMIT", "2/minute")
    codes = [_register(test_client, _email()).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


# -- per account -----------------------------------------------------------


def test_repeated_failures_lock_the_account_with_a_doubling_backoff(
    test_client, sqlite_session, monkeypatch, clock
):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 2)
    email = _email()
    _user(sqlite_session, email)
    assert _login(test_client, email, "wrong").status_code == 401
    assert _login(test_client, email, "wrong").status_code == 401
    assert _login(test_client, email, "wrong").status_code == 401  # locks 2 s

    locked = _login(test_client, email, PASSWORD)
    assert locked.status_code == 429
    assert locked.headers["retry-after"] == "2"
    # Locked before the password is checked: the right one does not get in.
    assert "access_token" not in locked.text

    clock.now += 2
    assert _login(test_client, email, "wrong").status_code == 401  # locks 4 s
    assert _login(test_client, email, PASSWORD).headers["retry-after"] == "4"

    clock.now += 4
    assert _login(test_client, email, PASSWORD).status_code == 200
    # The success cleared the record.
    assert login_throttle.retry_after(email) == 0
    assert _login(test_client, email, "wrong").status_code == 401


def test_the_backoff_is_capped(monkeypatch, clock):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    monkeypatch.setattr(settings, "LOGIN_BACKOFF_MAX_SECONDS", 60)
    email = _email()
    locks = [login_throttle.failure(email) for _ in range(12)]
    assert locks[:4] == [0, 2, 4, 8]
    assert max(locks) == 60


def test_failures_age_out_of_the_window(monkeypatch, clock):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 2)
    monkeypatch.setattr(settings, "LOGIN_FAILURE_WINDOW_SECONDS", 60)
    email = _email()
    login_throttle.failure(email)
    login_throttle.failure(email)
    clock.now += 61
    assert login_throttle.failure(email) == 0


def test_an_unknown_email_is_locked_like_a_real_one(test_client, monkeypatch, clock):
    """The lock does not tell a registered address from an unknown one."""
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    for _ in range(2):
        _login(test_client, "nobody-here@example.com", "wrong")
    response = _login(test_client, "nobody-here@example.com", "wrong")
    assert response.status_code == 429


# -- enumeration -----------------------------------------------------------


def test_registration_answers_the_same_for_a_new_and_an_existing_email(
    test_client, sqlite_session
):
    email = _email()
    first = _register(test_client, email)
    again = _register(test_client, email, password="another-password")
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    assert "user_id" not in first.json()
    # The existing account is untouched: its password still works, the
    # second one does not.
    users = sqlite_session.exec(select(User).where(User.email == email)).all()
    assert len(users) == 1
    assert _login(test_client, email, PASSWORD).status_code == 200
    assert _login(test_client, email, "another-password").status_code == 401


def test_registration_hashes_the_password_even_for_an_existing_email(
    test_client, sqlite_session, monkeypatch
):
    email = _email()
    _user(sqlite_session, email)
    hashed = []
    monkeypatch.setattr(
        auth_router, "hash_password", lambda value: hashed.append(value) or "x"
    )
    assert _register(test_client, email, "chosen-now-passphrase").status_code == 200
    assert hashed == ["chosen-now-passphrase"]


def test_login_answers_alike_for_unknown_email_no_password_and_wrong_password(
    test_client, sqlite_session
):
    known = _email()
    _user(sqlite_session, known)
    sso_only = _email()
    sqlite_session.add(User(email=sso_only, full_name="SSO", password_hash=""))
    sqlite_session.commit()
    answers = [
        _login(test_client, known, "wrong-password"),
        _login(test_client, _email(), "wrong-password"),
        _login(test_client, sso_only, "wrong-password"),
    ]
    assert {a.status_code for a in answers} == {401}
    assert len({a.text for a in answers}) == 1


def test_an_unknown_or_password_less_account_costs_a_bcrypt_check(
    test_client, sqlite_session, monkeypatch
):
    burned = []
    real = auth_router.burn_verify
    monkeypatch.setattr(
        auth_router, "burn_verify", lambda plain: burned.append(plain) or real(plain)
    )
    sso_only = _email()
    sqlite_session.add(User(email=sso_only, full_name="SSO", password_hash=""))
    sqlite_session.commit()
    _login(test_client, _email(), "guess-1")
    _login(test_client, sso_only, "guess-2")
    assert burned == ["guess-1", "guess-2"]


def test_failures_on_other_addresses_do_not_evict_a_lock(monkeypatch, clock):
    """The record is bounded, but a lock is not what makes room: guessing at
    many other addresses must not reset the backoff of the one under attack."""
    monkeypatch.setattr(login_throttle, "MAX_ACCOUNTS", 20)
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    target = _email()
    login_throttle.failure(target)
    assert login_throttle.failure(target) == 2
    for _ in range(100):
        login_throttle.failure(_email())
    assert login_throttle.retry_after(target) == 2
    assert len(login_throttle._records) <= 20


def test_when_every_record_is_locked_the_one_ending_first_goes(monkeypatch, clock):
    monkeypatch.setattr(login_throttle, "MAX_ACCOUNTS", 2)
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    long_lock, short_lock, newest = _email(), _email(), _email()
    for _ in range(4):
        login_throttle.failure(long_lock)  # locked 8 s
    for _ in range(2):
        login_throttle.failure(short_lock)  # locked 2 s
    for _ in range(2):
        login_throttle.failure(newest)
    assert login_throttle.retry_after(long_lock) == 8
    assert login_throttle.retry_after(newest) == 2
    assert login_throttle.retry_after(short_lock) == 0


# -- security signals (issue #836) -------------------------------------------

WRONG = "not-the-right-phrase-836"


@pytest.fixture
def own_engine(sqlite_session, monkeypatch):
    """The background audit writes through the tests' SQLite engine."""
    monkeypatch.setattr(login_signals, "_engine", lambda: sqlite_session.get_bind())


def _failures(reason):
    value = REGISTRY.get_sample_value(
        "fabrique_login_failures_total", {"reason": reason}
    )
    return value or 0.0


def _lockouts():
    return REGISTRY.get_sample_value("fabrique_login_lockouts_total") or 0.0


def _member(session, email):
    user = _user(session, email)
    org = Company(company_name=f"Signals {secrets.token_hex(3)}")
    session.add(org)
    session.commit()
    session.add(CompanyMember(company_id=org.id, user_id=user.id, human_role="viewer"))
    session.commit()
    return user


def _lock_rows(session, user_id=None):
    query = select(AuditLog).where(AuditLog.action == login_signals.LOCKED_ACTION)
    if user_id is not None:
        query = query.where(AuditLog.interaction_id == f"user:{user_id}")
    return session.exec(query).all()


def test_every_signal_series_exists_from_zero():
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


def test_a_success_counts_no_failure(test_client, sqlite_session):
    email = _email()
    _user(sqlite_session, email)
    before = {r: _failures(r) for r in login_signals.REASONS}
    assert _login(test_client, email, PASSWORD).status_code == 200
    assert {r: _failures(r) for r in login_signals.REASONS} == before


def test_a_lock_is_counted_logged_and_audited_without_a_secret(
    test_client, sqlite_session, monkeypatch, caplog, clock, own_engine
):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    caplog.set_level(logging.WARNING, logger="fabrique")
    email = _email()
    user = _member(sqlite_session, email)
    lockouts, locked = _lockouts(), _failures("locked")

    assert _login(test_client, email, WRONG).status_code == 401
    assert _lockouts() == lockouts
    assert _login(test_client, email, WRONG).status_code == 401  # locks 2 s
    assert _lockouts() == lockouts + 1
    assert _login(test_client, email, PASSWORD).status_code == 429
    assert _failures("locked") == locked + 1

    lines = [
        r.getMessage() for r in caplog.records if "login_backoff" in r.getMessage()
    ]
    assert len(lines) == 1
    assert f"account=user:{user.id}" in lines[0]
    assert "lock_seconds=2" in lines[0]
    for secret in (WRONG, PASSWORD, email, email.split("@")[0]):
        assert secret not in caplog.text

    rows = _lock_rows(sqlite_session, user.id)
    assert len(rows) == 1
    assert rows[0].company_id is not None
    assert rows[0].result == {"outcome": "locked", "lock_seconds": 2}
    stored = f"{rows[0].details} {rows[0].result}"
    for secret in (WRONG, PASSWORD, email):
        assert secret not in stored


def test_an_unknown_email_is_logged_by_a_hash_and_not_audited(
    test_client, sqlite_session, monkeypatch, caplog, clock, own_engine
):
    monkeypatch.setattr(settings, "LOGIN_FAILURES_BEFORE_BACKOFF", 1)
    caplog.set_level(logging.WARNING, logger="fabrique")
    email = _email()
    before = len(_lock_rows(sqlite_session))
    for _ in range(2):
        assert _login(test_client, email, WRONG).status_code == 401
    assert login_signals.account_ref(email, None) in caplog.text
    assert email not in caplog.text
    assert WRONG not in caplog.text
    assert len(_lock_rows(sqlite_session)) == before


def test_the_per_address_limit_is_counted_on_sign_in(test_client, monkeypatch):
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


def test_a_failed_lock_audit_is_logged_not_raised(monkeypatch, caplog):
    def broken():
        raise RuntimeError("no database")

    monkeypatch.setattr(login_signals, "_engine", broken)
    caplog.set_level(logging.ERROR, logger="fabrique")
    login_signals.audit_lock(1, 2)
    assert "audit failed" in caplog.text
