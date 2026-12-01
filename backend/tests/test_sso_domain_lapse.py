"""A verified SSO domain whose checks never get a definite answer lapses after
14 days, and the legacy grace is off for a new deployment (issue #684;
``docs/archive/design/SSO.md``, decisions 4 and 5; ISO/IEC 27001:2022 A.8.16).

A fake DNS and a fake clock, no network: ``FakeDns`` answers the lookups and
``sso_domains._now`` is moved by hand. A transient failure changes nothing on
the day, nor for thirteen days; on the fourteenth without a definite positive
answer the domain is set unverified (``lapsed_unconfirmed``), audited, the
Owners are notified and the lapse is counted in ``/metrics``."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta

import pytest
from config import Settings, settings
from models import AuditLog, CompanyMember, SsoDomain, User
from models.notification import PersonalNotification
from prometheus_client import REGISTRY
from services.platform import dns_client, sso_domains
from sqlmodel import select
from sso_fake_dns import FakeDns
from sso_fake_idp import company

T0 = datetime(2026, 11, 1, 9, 0)
LAPSES = "fabrique_sso_domain_lapses_total"


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch) -> Clock:
    fake = Clock(T0)
    monkeypatch.setattr(sso_domains, "_now", fake)
    return fake


@pytest.fixture
def fake_dns(monkeypatch) -> FakeDns:
    return FakeDns().install(monkeypatch)


def member(session, company_id: int, role: str):
    """A member with no credential: these tests sign no one in."""
    user = User(
        email=f"{role.lower()}-{secrets.token_hex(4)}@acme.test",
        full_name=role,
        password_hash="",
    )
    session.add(user)
    session.commit()
    session.add(CompanyMember(company_id=company_id, user_id=user.id, human_role=role))
    session.commit()
    return user, None


def _verified(session, company_id: int) -> SsoDomain:
    row = SsoDomain(
        company_id=company_id,
        domain=f"d{secrets.token_hex(4)}.test",
        token=sso_domains.new_token(),
        status="verified",
        verified_at=T0,
        last_checked_at=T0,
        last_outcome="verified",
    )
    session.add(row)
    session.commit()
    return row


def _down(fake_dns: FakeDns, row: SsoDomain) -> None:
    name = sso_domains.record_name(row.domain)
    fake_dns.answers[name] = dns_client.DnsUnavailable("SERVFAIL")


def _unverified_audits(session, row: SsoDomain) -> list[AuditLog]:
    return list(
        session.exec(
            select(AuditLog).where(
                AuditLog.company_id == row.company_id,
                AuditLog.action == "sso_domain_unverified",
                AuditLog.interaction_id == f"sso-domain:{row.company_id}:{row.domain}",
            )
        ).all()
    )


def _notices(session, row: SsoDomain) -> list[PersonalNotification]:
    return list(
        session.exec(
            select(PersonalNotification).where(
                PersonalNotification.kind == "sso_domain_lapsed",
                PersonalNotification.subject_id == row.id,
            )
        ).all()
    )


def _lapses(reason: str) -> float:
    return REGISTRY.get_sample_value(LAPSES, {"reason": reason}) or 0.0


def test_a_transient_failure_changes_nothing_until_the_fourteenth_day(
    sqlite_session, clock, fake_dns
):
    acme = company(sqlite_session)
    alba, _ = member(sqlite_session, acme.id, "Owner")
    beto, _ = member(sqlite_session, acme.id, "Owner")
    member(sqlite_session, acme.id, "Manager")
    row = _verified(sqlite_session, acme.id)
    _down(fake_dns, row)
    counted = _lapses("lapsed_unconfirmed")

    for day in (1, 7, 13):
        clock.now = T0 + timedelta(days=day, hours=23)
        sso_domains.check(sqlite_session, row, trigger="recheck")
        sqlite_session.refresh(row)
        assert row.status == "verified", day
        assert row.last_outcome == "unavailable"
    assert _unverified_audits(sqlite_session, row) == []
    assert _notices(sqlite_session, row) == []

    clock.now = T0 + timedelta(days=14)
    sso_domains.check(sqlite_session, row, trigger="recheck")
    sqlite_session.refresh(row)

    assert row.status == "unverified"
    assert row.last_outcome == "unavailable"  # the observation, not the decision
    assert row.verified_at == T0  # the last definite positive answer
    (audit,) = _unverified_audits(sqlite_session, row)
    assert audit.result["reason"] == "lapsed_unconfirmed"
    assert audit.agent_id == "system:sso-domain-recheck"
    notices = _notices(sqlite_session, row)
    assert sorted(n.user_id for n in notices) == sorted([alba.id, beto.id])
    assert all(n.context == {} for n in notices)  # never the domain's name
    assert _lapses("lapsed_unconfirmed") - counted == 1
    assert not sso_domains.usable(sqlite_session, acme.id, row.domain)


def test_a_positive_answer_restarts_the_fourteen_days(sqlite_session, clock, fake_dns):
    acme = company(sqlite_session)
    member(sqlite_session, acme.id, "Owner")
    row = _verified(sqlite_session, acme.id)

    clock.now = T0 + timedelta(days=10)
    fake_dns.publish(row)
    sso_domains.check(sqlite_session, row, trigger="recheck")
    _down(fake_dns, row)
    clock.now = T0 + timedelta(days=20)  # 10 days after the last positive answer
    sso_domains.check(sqlite_session, row, trigger="recheck")
    sqlite_session.refresh(row)
    assert row.status == "verified"

    clock.now = T0 + timedelta(days=24)
    sso_domains.check(sqlite_session, row, trigger="recheck")
    sqlite_session.refresh(row)
    assert row.status == "unverified"


def test_the_scheduled_recheck_applies_the_rule(
    sqlite_session, clock, fake_dns, monkeypatch
):
    monkeypatch.setattr(settings, "SSO_DOMAIN_RECHECK_HOURS", 24)
    acme = company(sqlite_session)
    member(sqlite_session, acme.id, "Owner")
    row = _verified(sqlite_session, acme.id)
    _down(fake_dns, row)
    clock.now = T0 + timedelta(days=15)

    assert sso_domains.recheck_due(sqlite_session, now=clock.now) >= 1
    sqlite_session.refresh(row)
    assert row.status == "unverified"
    (audit,) = _unverified_audits(sqlite_session, row)
    assert audit.result == {
        "domain": row.domain,
        "trigger": "recheck",
        "outcome": "unavailable",
        "reason": "lapsed_unconfirmed",
    }


def test_a_definite_negative_is_audited_with_its_reason(
    sqlite_session, clock, fake_dns
):
    acme = company(sqlite_session)
    member(sqlite_session, acme.id, "Owner")
    row = _verified(sqlite_session, acme.id)
    counted = _lapses("definite_negative")
    clock.now = T0 + timedelta(days=1)

    sso_domains.check(sqlite_session, row, trigger="recheck")  # no such name

    (audit,) = _unverified_audits(sqlite_session, row)
    assert audit.result["reason"] == "definite_negative"
    assert _lapses("definite_negative") - counted == 1


def test_an_owner_check_lapses_too_but_notifies_no_one(sqlite_session, clock, fake_dns):
    acme = company(sqlite_session)
    member(sqlite_session, acme.id, "Owner")
    row = _verified(sqlite_session, acme.id)
    _down(fake_dns, row)
    clock.now = T0 + timedelta(days=14)

    sso_domains.check(sqlite_session, row, trigger="owner", requested_by="ana")

    sqlite_session.refresh(row)
    assert row.status == "unverified"
    (audit,) = _unverified_audits(sqlite_session, row)
    assert audit.result["reason"] == "lapsed_unconfirmed"
    assert _notices(sqlite_session, row) == []  # the Owner who asked saw it


def test_the_lapse_rule_is_pure():
    row = SsoDomain(company_id=1, domain="x.test", token="t", status="verified")
    row.verified_at = T0
    assert not sso_domains.unconfirmed_too_long(row, T0 + timedelta(days=13.9))
    assert sso_domains.unconfirmed_too_long(row, T0 + timedelta(days=14))
    row.status = "unverified"
    assert not sso_domains.unconfirmed_too_long(row, T0 + timedelta(days=30))


# -- The legacy grace (decision 4) -------------------------------------------


def test_the_grace_defaults_off_for_a_new_deployment_and_to_14_days():
    fields = Settings.model_fields
    assert fields["SSO_LEGACY_DOMAIN_GRACE"].default is None
    assert fields["SSO_LEGACY_DOMAIN_GRACE_DAYS"].default == 14


@pytest.mark.parametrize(
    ("configured", "has_legacy", "on"),
    [
        (None, False, False),  # a new deployment: off
        (None, True, True),  # an upgraded one with legacy domains: on
        (False, True, False),
        (True, False, True),
    ],
)
def test_the_grace_switch(monkeypatch, configured, has_legacy, on):
    monkeypatch.setattr(settings, "SSO_LEGACY_DOMAIN_GRACE", configured)
    assert sso_domains.legacy_grace(has_legacy) is on


def test_a_legacy_domain_has_14_days_by_default(monkeypatch):
    monkeypatch.setattr(settings, "SSO_LEGACY_DOMAIN_GRACE", None)
    monkeypatch.setattr(settings, "SSO_LEGACY_DOMAIN_GRACE_DAYS", 14)
    row = SsoDomain(company_id=1, domain="x.test", token="t", legacy=True)
    row.created_at = T0
    assert sso_domains.grace_until(row) == T0 + timedelta(days=14)
    row.legacy = False
    assert sso_domains.grace_until(row) is None
    monkeypatch.setattr(settings, "SSO_LEGACY_DOMAIN_GRACE", False)
    row.legacy = True
    assert sso_domains.grace_until(row) is None
