"""SSO re-checks and the directory group sync counted for ``/metrics``
(issues #684 and #716; ``docs/archive/design/SSO.md``,
``docs/design/sso-group-sync.md``).

``fabrique_sso_recheck_failures_total`` is the one series to alert on: each
failure of a periodic SSO re-check, by ``check`` (``domain``, the scheduled
DNS re-check below; ``directory``, a run of the directory group sync), by
``provider`` (the connection's preset) and by ``reason_class``, a fixed
grouping of the reasons below (``record_recheck_failure``). A re-check an
Owner or a conflict started is not periodic and is not in it.

The domain re-check looks up each allowed domain's DNS record
(``sso_domains``), on the schedule (``trigger="recheck"``) and when a newer
proof by another company makes it look the older claim up again
(``trigger="conflict"``). An Owner's own check is not a re-check and is not
counted here. ``record_domain_recheck`` counts each re-check by its
outcome: ``ok`` when the record still holds the token, otherwise ``failed``
with the reason from ``FAILURE_REASONS`` (an outcome outside it is
``other``, so the label set stays bounded). ``record_recheck_cycle`` counts
each cycle of the scheduled loop this replica ran, ``failed`` when it raised.
``record_domain_lapse`` counts each verified domain set unverified without an
Owner asking, by reason: ``definite_negative`` (the record is gone or
wrong) or ``lapsed_unconfirmed`` (``UNCONFIRMED_LAPSE_DAYS`` without a
definite positive answer; ``docs/archive/design/SSO.md``, decision 5).

No label names a company, a domain or a person: which domain failed is in
``sso_domain_checks`` and the audit chain, read by an Owner, not in a
public scrape. Every series exists from zero, so an alert on the rate of
failures has a series to read before the first one.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge

RECHECK_TRIGGERS = ("recheck", "conflict")
FAILURE_REASONS = (
    "not_found",
    "no_match",
    "unavailable",
    "verified_elsewhere",
    "other",
)

DOMAIN_RECHECKS = Counter(
    "fabrique_sso_domain_rechecks_total",
    "SSO domain DNS re-checks, by trigger and outcome",
    ["trigger", "outcome", "reason"],
)

LAPSE_REASONS = ("definite_negative", "lapsed_unconfirmed")

DOMAIN_LAPSES = Counter(
    "fabrique_sso_domain_lapses_total",
    "Verified SSO domains set unverified without an Owner asking, by reason",
    ["reason"],
)

RECHECK_CYCLES = Counter(
    "fabrique_sso_domain_recheck_cycles_total",
    "Cycles of the scheduled SSO domain re-check run by this replica",
    ["outcome"],
)

for _trigger in RECHECK_TRIGGERS:
    DOMAIN_RECHECKS.labels(trigger=_trigger, outcome="ok", reason="verified")
    for _reason in FAILURE_REASONS:
        DOMAIN_RECHECKS.labels(trigger=_trigger, outcome="failed", reason=_reason)
for _outcome in ("ok", "failed"):
    RECHECK_CYCLES.labels(outcome=_outcome)
for _reason in LAPSE_REASONS:
    DOMAIN_LAPSES.labels(reason=_reason)


def record_domain_recheck(trigger: str, check_outcome: str) -> None:
    """Count one domain re-check; a trigger that is not a re-check is ignored."""
    if trigger not in RECHECK_TRIGGERS:
        return
    if check_outcome == "verified":
        DOMAIN_RECHECKS.labels(trigger=trigger, outcome="ok", reason="verified").inc()
        return
    reason = check_outcome if check_outcome in FAILURE_REASONS else "other"
    DOMAIN_RECHECKS.labels(trigger=trigger, outcome="failed", reason=reason).inc()


def record_recheck_cycle(ok: bool) -> None:
    """Count one cycle of the scheduled re-check that this replica ran."""
    RECHECK_CYCLES.labels(outcome="ok" if ok else "failed").inc()


def record_domain_lapse(reason: str | None) -> None:
    """Count one lapse of a verified domain; an unknown reason is not counted."""
    if reason in LAPSE_REASONS:
        DOMAIN_LAPSES.labels(reason=reason).inc()


# The directory group sync (issue #716; docs/design/sso-group-sync.md). Each
# run of a connection is counted by provider, outcome and a reason from a
# fixed set (an unknown reason is ``other``); each request to a directory by
# its outcome; each membership the sync changed; each cycle of the loop; and
# the connections with no successful run for too long, as a gauge set each
# cycle. No label names a company, a connection or a person.
SYNC_PROVIDERS = ("entra", "google")
SYNC_REASONS = {
    "ok": ("applied",),
    "held": ("removal_guard",),
    "skipped": (
        "connection_disabled",
        "provider_mismatch",
        "groups_disabled",
        "claim_not_groups",
        "no_mappings",
    ),
    "failed": (
        "credential_unreadable",
        "token_refused",
        "unauthorized",
        "forbidden",
        "throttled",
        "unreachable",
        "bad_answer",
        "error",
        "other",
    ),
}
SYNC_REQUEST_OUTCOMES = ("ok", "throttled", "failed")

SYNC_RUNS = Counter(
    "fabrique_sso_group_sync_runs_total",
    "Directory group sync runs, by provider, outcome and reason",
    ["provider", "outcome", "reason"],
)
SYNC_REQUESTS = Counter(
    "fabrique_sso_group_sync_requests_total",
    "Requests the directory group sync sent, by provider and outcome",
    ["provider", "outcome"],
)
SYNC_MEMBERSHIPS = Counter(
    "fabrique_sso_group_sync_memberships_total",
    "Team memberships the directory group sync added or removed",
    ["action"],
)
SYNC_CYCLES = Counter(
    "fabrique_sso_group_sync_cycles_total",
    "Cycles of the directory group sync run by this replica",
    ["outcome"],
)
SYNC_STALE = Gauge(
    "fabrique_sso_group_sync_stale_connections",
    "Enabled directory syncs with no successful run for too long, at the last cycle",
)

for _provider in SYNC_PROVIDERS:
    for _outcome, _reasons in SYNC_REASONS.items():
        for _reason in _reasons:
            SYNC_RUNS.labels(provider=_provider, outcome=_outcome, reason=_reason)
    for _outcome in SYNC_REQUEST_OUTCOMES:
        SYNC_REQUESTS.labels(provider=_provider, outcome=_outcome)
for _action in ("added", "removed"):
    SYNC_MEMBERSHIPS.labels(action=_action)
for _outcome in ("ok", "failed"):
    SYNC_CYCLES.labels(outcome=_outcome)


def record_sync_run(provider: str, outcome: str, reason: str) -> None:
    """Count one run; an unknown provider or outcome is not counted."""
    if provider not in SYNC_PROVIDERS or outcome not in SYNC_REASONS:
        return
    known = SYNC_REASONS[outcome]
    if reason not in known:
        if outcome != "failed":
            return
        reason = "other"
    SYNC_RUNS.labels(provider=provider, outcome=outcome, reason=reason).inc()


def record_sync_request(provider: str, outcome: str) -> None:
    if provider in SYNC_PROVIDERS and outcome in SYNC_REQUEST_OUTCOMES:
        SYNC_REQUESTS.labels(provider=provider, outcome=outcome).inc()


def record_sync_memberships(added: int, removed: int) -> None:
    if added > 0:
        SYNC_MEMBERSHIPS.labels(action="added").inc(added)
    if removed > 0:
        SYNC_MEMBERSHIPS.labels(action="removed").inc(removed)


def record_sync_cycle(ok: bool) -> None:
    SYNC_CYCLES.labels(outcome="ok" if ok else "failed").inc()


def set_stale_connections(count: int) -> None:
    SYNC_STALE.set(max(0, count))


# Periodic SSO re-check failures (issue #684): one counter across the two
# periodic re-checks, by provider and a reason class. A class says who acts:
# ``definite_negative`` (the source answered no: an Owner fixes the record),
# ``transient`` (DNS or the directory did not answer, or throttled: wait, or
# check the network), ``configuration`` (the connection's credential or its
# permissions: an Owner fixes the connection), ``bad_answer`` (an answer the
# backend could not read) and ``internal`` (anything else, including a reason
# this table does not know yet).
RECHECK_CHECKS = ("domain", "directory")
RECHECK_PROVIDERS = ("entra", "google", "generic", "unknown")
REASON_CLASSES = (
    "definite_negative",
    "transient",
    "configuration",
    "bad_answer",
    "internal",
)
_CLASS_OF = {
    "domain": {
        "not_found": "definite_negative",
        "no_match": "definite_negative",
        "verified_elsewhere": "definite_negative",
        "unavailable": "transient",
    },
    "directory": {
        "throttled": "transient",
        "unreachable": "transient",
        "credential_unreadable": "configuration",
        "token_refused": "configuration",
        "unauthorized": "configuration",
        "forbidden": "configuration",
        "bad_answer": "bad_answer",
    },
}

RECHECK_FAILURES = Counter(
    "fabrique_sso_recheck_failures_total",
    "Failures of periodic SSO re-checks, by check, provider and reason class",
    ["check", "provider", "reason_class"],
)


def reason_class(check: str, reason: str) -> str:
    """Pure: the class of a failure *reason* of *check*; unknown is ``internal``."""
    return _CLASS_OF.get(check, {}).get(reason, "internal")


def _providers(check: str) -> tuple[str, ...]:
    if check == "directory":
        return (*SYNC_PROVIDERS, "unknown")
    return RECHECK_PROVIDERS


def recheck_series() -> list[tuple[str, str, str]]:
    """Pure: every ``(check, provider, reason_class)`` that can be counted."""
    series = []
    for check in RECHECK_CHECKS:
        classes = sorted({*_CLASS_OF[check].values(), "internal"})
        series += [(check, p, c) for p in _providers(check) for c in classes]
    return series


for _check, _provider, _class in recheck_series():
    RECHECK_FAILURES.labels(check=_check, provider=_provider, reason_class=_class)


def record_recheck_failure(check: str, provider: str | None, reason: str) -> None:
    """Count one failed periodic re-check; an unknown check is not counted and
    an unknown provider is ``unknown``, so the label set stays bounded."""
    if check not in RECHECK_CHECKS:
        return
    label = provider if provider in _providers(check) else "unknown"
    RECHECK_FAILURES.labels(
        check=check, provider=label, reason_class=reason_class(check, reason)
    ).inc()
