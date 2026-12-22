"""Who observed the evidence of a verification: the platform, or its caller.

The Verifier's evidence normally comes from the platform: the workspace
daemon's replies and what the backend computed. ``POST
/v1/agent_runs/{id}/verify`` also takes evidence from whoever calls it, which
is that caller's claim (POSITIONING rules 1 and 2). The origin is computed by
the backend from the authenticated caller, never read from the request, and
kept on the verification (``Verification.evidence_origin``) and in its audit
entry:

- ``{"kind": "platform"}``, with ``asked_by`` when a caller or GitHub's
  webhook asked for the check and the platform observed it (the CI reading of
  a pull request, ``producers/ci_observation.py``);
- ``{"kind": "user", "id": 3, "supplied": true}``, ``{"kind": "api_token",
  "id": 4, ...}`` or, with authentication off, ``{"kind": "anonymous", "id":
  null, ...}``. ``supplied`` says whether the caller sent any evidence.

What a caller supplied is stored under ``evidence["supplied"]``, never beside
the platform's own keys, so no reader of a daemon report (the files changed,
a snapshot to undo, a branch to publish, a log to open) finds it there.

A verification from before the column has no origin: unknown, and shown as
such (rule 7). ``holds_reports`` says when its evidence still reads as the
daemon's.
"""

from __future__ import annotations

from typing import Any

from models.agent_run import IN_HOUSE_PRODUCERS, AgentRun, Verification

PLATFORM_KIND = "platform"
USER = "user"
API_TOKEN = "api_token"
ANONYMOUS = "anonymous"
GITHUB_WEBHOOK = "github_webhook"
PLATFORM: dict[str, Any] = {"kind": PLATFORM_KIND}
SUPPLIED = "supplied"

IN_HOUSE_RUN = (
    "This run is the factory's own: the platform verifies it from what it "
    "observed, and takes no evidence from a caller"
)


def of_caller(user: Any, evidence: dict[str, Any] | None) -> dict[str, Any]:
    """The origin of what *user* (the authenticated caller, ``None`` with
    authentication off) sent. An API token acts as a synthetic user whose id
    is the token's, negated (``auth_deps``)."""
    supplied = {SUPPLIED: bool(evidence)}
    if user is None:
        return {"kind": ANONYMOUS, "id": None, **supplied}
    if getattr(user, "_api_token_company_id", None) is not None:
        return {"kind": API_TOKEN, "id": -(user.id or 0) or None, **supplied}
    return {"kind": USER, "id": user.id, **supplied}


def asked_by(who_asked: dict[str, Any]) -> dict[str, Any]:
    """The origin of what the platform observed because *who_asked* asked."""
    return {**PLATFORM, "asked_by": who_asked}


def is_platform(origin: dict[str, Any]) -> bool:
    return origin.get("kind") == PLATFORM_KIND


def who(origin: dict[str, Any]) -> str:
    """The origin in words, for a check's observation."""
    kind, number = origin.get("kind"), origin.get("id")
    if kind == API_TOKEN:
        return f"API token #{number}"
    if kind == USER:
        return f"user #{number}"
    return "an unauthenticated caller"


def is_in_house(producer: str | None) -> bool:
    """Whether *producer* names one of the factory's own, however it is
    spaced or cased."""
    return (producer or "").strip().casefold() in IN_HOUSE_PRODUCERS


def holds_reports(run: AgentRun, verification: Verification) -> bool:
    """Whether *verification*'s evidence reads as the platform's reports.

    With no recorded origin (a row from before the column) only the factory's
    own runs do: the loop verified those, and the verify route was the only
    way to verify another producer's."""
    origin = verification.evidence_origin
    if origin is None:
        return run.producer in IN_HOUSE_PRODUCERS
    return is_platform(origin)


def stored(
    evidence: dict[str, Any] | None, origin: dict[str, Any], policy: dict[str, Any]
) -> dict[str, Any]:
    """The evidence as the verification keeps it: a caller's under its own key."""
    if is_platform(origin):
        kept = dict(evidence) if evidence else {}
    else:
        kept = {SUPPLIED: dict(evidence)} if evidence else {}
    kept["verdict_policy"] = policy
    return kept
