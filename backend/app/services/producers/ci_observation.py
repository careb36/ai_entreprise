"""The platform's own reading of what CI concluded about a pull request's run.

A pull request made outside the factory is ingested as a run whose artifact
is its diff. Nobody's word makes such a run ``verified``: the backend reads,
from GitHub, the checks of the run's head commit and records them as an
observation (``evidence["ci"]``): which checks, how each ended, the commit,
the repository and when it was read. ``evidence/ci_conclusion.py`` judges it.

It reads only through the run's company: its own binding of the repository,
its forge policy (``fetch`` or ``publish``, capped by the deployment) and the
token the operator listed for that pair, or none (``github_token``).

A run's subject and artifact may have been sent by anyone, so before the
checks count GitHub must still say that this pull request, in this repository,
is at the run's commit and has the run's diff. The diff's digest is computed
here, over the bytes GitHub returned.

It is read when a person or a token asks for the run to be verified without
sending evidence, and again when GitHub's webhook says that checks finished.
The webhook's body is only the signal: what it says about them is not used.

``conclude``: a failed check decides. Otherwise any check still running, or
ended in a way that is neither a pass nor a skip, leaves no conclusion.
``success`` needs at least one successful check run by an app other than the
pull request's author. A skipped or neutral check is no pass, and a commit
status, which whoever may push can post, is not one by itself: it can hold
the run back or refute it. "Could not be read" is its own cause, never a pass.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from logging_config import logger
from models.agent_run import AgentRun, Verification
from models.github import GitHubRepoBinding
from sqlalchemy import func
from sqlmodel import Session, select

from services.contracts import forge_policy
from services.evidence import evidence_origin
from services.evidence.verification import verify_agent_run
from services.platform import forge_policy_setting
from services.producers import github_adapter, github_token

SOURCE = "GitHub"
# Why there is no conclusion, by name.
FORGE_DISABLED = forge_policy.FORGE_DISABLED
NO_COMMIT = "no_commit"
OTHER_REPOSITORY = "other_repository"
OTHER_COMMIT = "other_commit"
OTHER_DIFF = "other_diff"
RATE_LIMITED = "rate_limited"
UNREADABLE = "unreadable"
NO_CHECKS = "no_checks"
PENDING = "pending"
INCONCLUSIVE = "inconclusive"
NOT_INDEPENDENT = "not_independent"
# What a finished check may change on a run: the rest says nothing new.
_SETTLED = (None, INCONCLUSIVE, NOT_INDEPENDENT)

_PULL_REQUEST = re.compile(r"^github:([^/#\s]+)/([^/#\s]+)#([1-9][0-9]{0,9})$")
_COMMIT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_APP_PAGE = re.compile(r"/apps/([A-Za-z0-9-]+)/?$")
_FAILED = ("failure", "timed_out")
_NOT_A_PASS = ("neutral", "skipped")
_KEPT_CHECKS = 100
_MAX_RUNS = 10


def _pull_request_of(run: AgentRun) -> tuple[str, str, int] | None:
    match = _PULL_REQUEST.match((run.external_ref or "").casefold())
    return (match[1], match[2], int(match[3])) if match else None


def _author_apps(pr: dict[str, Any]) -> set[str]:
    """The slugs of the GitHub App that opened the pull request, if one did."""
    author = pr.get("user") or {}
    page = _APP_PAGE.search(str(author.get("html_url") or ""))
    login = str(author.get("login") or "").casefold()
    slugs = {page[1].casefold()} if page else set()
    return slugs | ({login.removesuffix("[bot]")} if login.endswith("[bot]") else set())


def _names(entries: Iterable[dict[str, Any]]) -> str:
    names = list(dict.fromkeys(repr(e["name"]) for e in entries))
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" * (len(names) > 5))


def conclude(checks: list[dict[str, Any]], author_apps: set[str]) -> dict[str, Any]:
    """``{conclusion, cause, reason}`` of a commit's *checks*."""

    def none(cause: str, reason: str) -> dict[str, Any]:
        return {"conclusion": None, "cause": cause, "reason": reason}

    if any(c["conclusion"] in _FAILED for c in checks):
        return {"conclusion": "failure", "cause": None, "reason": None}
    if not checks:
        return none(NO_CHECKS, "the commit has no check")
    if running := [c for c in checks if c["status"] != "completed"]:
        return none(PENDING, f"not finished: {_names(running)}")
    if other := [c for c in checks if c["conclusion"] not in ("success", *_NOT_A_PASS)]:
        ended = ", ".join(sorted({str(c["conclusion"]) for c in other}))
        return none(INCONCLUSIVE, f"{_names(other)} ended as {ended}")
    if any(
        c["kind"] == "check_run"
        and c["conclusion"] == "success"
        and c["app"]
        and c["app"].casefold() not in author_apps
        for c in checks
    ):
        return {"conclusion": "success", "cause": None, "reason": None}
    return none(
        NOT_INDEPENDENT,
        "no check run by an app other than the pull request's author succeeded",
    )


def _weight(check: dict[str, Any]) -> int:
    """Failures first, then what is not a pass, so a cut list keeps them."""
    if check["conclusion"] in _FAILED:
        return 0
    return 2 if check["conclusion"] == "success" else 1


def _read(
    owner: str, repo: str, number: int, sha: str, digest: str, token: str | None
) -> dict[str, Any]:
    """What GitHub says of the pull request's checks, once it says that the
    pull request is at *sha* with the diff whose digest is *digest*."""

    def none(cause: str, reason: str) -> dict[str, Any]:
        return {"conclusion": None, "cause": cause, "reason": reason}

    try:
        diff = github_adapter.fetch_pr_diff(owner, repo, number, token=token)
        pr = github_adapter.fetch_pull_request(owner, repo, number, token=token)
        base = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
        if str(base or "").casefold() != f"{owner}/{repo}":
            return none(OTHER_REPOSITORY, "GitHub answered about another repository")
        if (pr.get("head") or {}).get("sha") != sha:
            return none(OTHER_COMMIT, "the pull request is at another commit now")
        if hashlib.sha256(diff.encode("utf-8")).hexdigest() != digest:
            return none(OTHER_DIFF, "the pull request's diff is not the one recorded")
        checks = github_adapter.fetch_commit_checks(owner, repo, sha, token=token)
    except github_adapter.GitHubRateLimited as exc:
        return none(
            RATE_LIMITED, f"GitHub's rate limit; resets at {exc.reset_at or 'unknown'}"
        )
    except github_adapter.GitHubNotReadable as exc:
        said = github_token.not_readable(exc.status, with_token=bool(token))
        return none(said["code"], f"{exc}. {said['message']}")
    except github_adapter.GitHubApiError as exc:
        return none(UNREADABLE, str(exc))
    checks.sort(key=lambda c: (_weight(c), c["kind"], c["name"], c["app"] or ""))
    return {
        **conclude(checks, _author_apps(pr)),
        "checks": checks[:_KEPT_CHECKS],
        "checks_total": len(checks),
    }


def observe(session: Session, run: AgentRun) -> dict[str, Any] | None:
    """The reading for ``evidence["ci"]``, or ``None`` when *run* is not the
    pull request of a repository its company connected. Without a conclusion it
    says why."""
    named = _pull_request_of(run)
    if named is None:
        return None
    owner, repo, number = named
    company_id, digest = run.company_id, run.artifact_digest
    subject = run.subject if isinstance(run.subject, dict) else {}
    sha = subject.get("head_sha")
    known = isinstance(sha, str) and bool(_COMMIT.match(sha))
    seen: dict[str, Any] = {
        "source": SOURCE,
        "repository": f"{owner}/{repo}",
        "pull_request": number,
        "commit": sha if known else None,
        "ref": f"{owner}/{repo}@{sha}" if known else f"{owner}/{repo}#{number}",
        "read_at": None,
        "conclusion": None,
    }
    bound = session.exec(
        select(GitHubRepoBinding.id).where(
            GitHubRepoBinding.company_id == company_id,
            GitHubRepoBinding.owner == owner,
            GitHubRepoBinding.repo == repo,
        )
    ).first()
    if bound is None:
        return None
    policy = forge_policy_setting.effective(session, company_id)
    if not forge_policy.allows_fetch(policy):
        reason = f"the company's forge policy is {policy!r}: GitHub is not read"
        return {**seen, "cause": FORGE_DISABLED, "reason": reason}
    if not known:
        reason = "the run names no head commit"
        return {**seen, "cause": NO_COMMIT, "reason": reason}
    # No database connection is held while GitHub answers.
    session.commit()
    token = github_token.token_for(company_id, owner, repo)
    read = _read(owner, repo, number, str(sha), digest, token)
    return {**seen, "read_at": datetime.now(UTC).isoformat(timespec="seconds"), **read}


def verify(
    session: Session, run: AgentRun, asked_by: dict[str, Any]
) -> Verification | None:
    """Verify *run* from what GitHub says of its commit; ``None`` when
    there is nothing to read (``observe``): the caller verifies it as before."""
    ci = observe(session, run)
    if ci is None:
        return None
    return verify_agent_run(
        session, run, {"ci": ci}, evidence_origin.asked_by(asked_by)
    )


def _runs_at(session: Session, binding: GitHubRepoBinding, sha: str) -> list[AgentRun]:
    """The newest run of each pull request and producer recorded at *sha* in
    the bound repository."""
    prefix = f"github:{binding.owner}/{binding.repo}#"
    rows = session.exec(
        select(AgentRun)
        .where(
            AgentRun.company_id == binding.company_id,
            func.lower(AgentRun.external_ref).startswith(prefix, autoescape=True),
            AgentRun.subject["head_sha"].as_string() == sha,  # type: ignore[index]
        )
        .order_by(AgentRun.id.desc())  # type: ignore[union-attr]
    ).all()
    newest: dict[tuple[str, str], AgentRun] = {}
    for run in rows:
        newest.setdefault((run.external_ref, run.producer), run)
    return list(newest.values())[:_MAX_RUNS]


def _already_said(session: Session, run: AgentRun, ci: dict[str, Any]) -> bool:
    """Whether the run's latest verification rests on the same reading."""
    latest = session.exec(
        select(Verification)
        .where(
            Verification.agent_run_id == run.id,
            Verification.company_id == run.company_id,
        )
        .order_by(Verification.id.desc())  # type: ignore[union-attr]
    ).first()
    before = ((latest.evidence if latest else None) or {}).get("ci")
    if not isinstance(before, dict):
        return False
    return all(before.get(k) == v for k, v in ci.items() if k != "read_at")


def checks_finished(
    session: Session, binding: GitHubRepoBinding, sha: Any
) -> list[int]:
    """GitHub said that checks of *sha* finished: read them again for the runs
    at that commit, and verify each one the reading says something new of.
    Returns the ids of the verified runs."""
    if not isinstance(sha, str) or not _COMMIT.match(sha):
        return []
    verified = []
    for run in _runs_at(session, binding, sha):
        if evidence_origin.is_in_house(run.producer):
            continue
        if (ci := observe(session, run)) is None:
            continue
        cause = ci.get("cause")
        if cause not in _SETTLED:
            logger.info("CI of agent run %s not concluded: %s", run.id, cause)
            continue
        if _already_said(session, run, ci):
            continue
        origin = evidence_origin.asked_by({"kind": evidence_origin.GITHUB_WEBHOOK})
        verify_agent_run(session, run, {"ci": ci}, origin)
        if run.id is not None:
            verified.append(run.id)
    return verified
