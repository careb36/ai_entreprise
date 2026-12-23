import json
from datetime import datetime
from typing import Any, Literal

from auth_policy import current_user_if_required, require_company_role
from crypto import CredentialCryptoError, decrypt_value, encrypt_value
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from models import User
from models.github import GitHubRepoBinding
from pydantic import Field
from schemas import RequestModel
from services.contracts import refusals
from services.evidence.agent_run_service import ArtifactTooLargeError, ingest_agent_run
from services.platform import forge_policy_setting
from services.producers import ci_observation, github_adapter, github_token
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

router = APIRouter(prefix="/v1/integrations/github", tags=["GitHub"])


class GitHubBindingRequest(RequestModel):
    company_id: int
    owner: str = Field(min_length=1)
    repo: str = Field(min_length=1)
    webhook_secret: str = Field(min_length=1)
    inclusion_rule: Literal["all", "bots_only", "non_bots"] = "all"


class GitHubBackfillRequest(RequestModel):
    company_id: int
    owner: str
    repo: str
    since: datetime | None = None


def _repository_binding(
    session: Session, company_id: int, owner: str, repo: str
) -> GitHubRepoBinding | None:
    """The company's own binding of the repository. Binding reserves nothing:
    another company may bind the same name, with its own secret."""
    return session.exec(
        select(GitHubRepoBinding).where(
            GitHubRepoBinding.company_id == company_id,
            GitHubRepoBinding.owner == owner.casefold(),
            GitHubRepoBinding.repo == repo.casefold(),
        )
    ).first()


def _signed_bindings(
    session: Session, body: bytes, signature: str
) -> list[GitHubRepoBinding]:
    """The bindings whose secret signed *body*, the oldest first."""
    signed = []
    for candidate in session.exec(
        select(GitHubRepoBinding).order_by(GitHubRepoBinding.id)
    ).all():
        try:
            secret = decrypt_value(candidate.webhook_secret_encrypted)
        except CredentialCryptoError:
            continue
        if github_adapter.verify_webhook_signature(secret, body, signature):
            signed.append(candidate)
    return signed


def _rate_limited(exc: github_adapter.GitHubRateLimited) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail=refusals.body(
            refusals.say("github_rate_limited"), reset_at=exc.reset_at
        ),
    )


def _not_readable(
    exc: github_adapter.GitHubNotReadable, token: str | None
) -> HTTPException:
    return HTTPException(
        status_code=502,
        detail=github_token.not_readable(exc.status, with_token=bool(token)),
    )


def _require_readable(session: Session, binding: GitHubRepoBinding) -> None:
    """409 ``forge_disabled`` unless the company's policy lets GitHub be read."""
    try:
        forge_policy_setting.require_fetch(
            session, binding.company_id, "read pull requests from GitHub"
        )
    except forge_policy_setting.ForgePolicyRefused as refused:
        raise HTTPException(refused.status, refused.detail) from refused


def _ingest_pr(
    session: Session, binding: GitHubRepoBinding, pr: dict, token: str | None = None
):
    user = pr.get("user") or {}
    commits = github_adapter.fetch_pr_commits(
        binding.owner, binding.repo, pr["number"], token=token
    )
    producer, _ = github_adapter.infer_producer(
        user.get("login") or "unknown",
        user.get("type"),
        [commit["commit"]["message"] for commit in commits],
    )
    if not github_adapter.should_include(producer, binding.inclusion_rule):
        return None, False
    diff_text = github_adapter.fetch_pr_diff(
        binding.owner, binding.repo, pr["number"], token=token
    )
    payload = github_adapter.pr_to_agent_run_payload(
        company_id=binding.company_id,
        owner=binding.owner,
        repo=binding.repo,
        pr=pr,
        commits=commits,
        diff_text=diff_text,
    )
    return ingest_agent_run(session, payload)


def _finished(event: str, body: dict) -> Any:
    """The commit whose checks the event says have ended, else ``None``. Only
    the commit is taken from the body: the checks are read from GitHub."""
    if event == "status":
        return body.get("sha") if body.get("state") != "pending" else None
    suite = body.get("check_suite")
    if body.get("action") != "completed" or not isinstance(suite, dict):
        return None
    return suite.get("head_sha")


@router.post("/bindings", status_code=201)
def create_github_binding(
    payload: GitHubBindingRequest,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_company_role(session, user, payload.company_id, "Manager")
    owner, repo = payload.owner.casefold(), payload.repo.casefold()
    if _repository_binding(session, payload.company_id, owner, repo) is not None:
        raise HTTPException(status_code=409, detail=refusals.say("repository_bound"))
    binding = GitHubRepoBinding(
        company_id=payload.company_id,
        owner=owner,
        repo=repo,
        webhook_secret_encrypted=encrypt_value(payload.webhook_secret),
        inclusion_rule=payload.inclusion_rule,
    )
    session.add(binding)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=409, detail=refusals.say("repository_bound")
        ) from exc
    session.refresh(binding)
    return {
        "id": binding.id,
        "company_id": binding.company_id,
        "owner": binding.owner,
        "repo": binding.repo,
        "inclusion_rule": binding.inclusion_rule,
    }


async def _raw_body(request: Request) -> bytes:
    """The signed bytes. Declared before the session: a body that arrives
    slowly holds no database slot (``request_database``)."""
    return await request.body()


@router.post("/webhook", status_code=202)
def github_webhook(
    request: Request,
    raw_body: bytes = Depends(_raw_body),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    signature = request.headers.get("X-Hub-Signature-256")
    if not signature:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    signed = _signed_bindings(session, raw_body, signature)
    if not signed:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        body = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    repository = body.get("repository")
    full_name = repository.get("full_name", "") if isinstance(repository, dict) else ""
    if not isinstance(full_name, str) or "/" not in full_name:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    owner, repo = full_name.casefold().split("/", 1)
    # A delivery belongs to one company: the one whose secret signed it, the
    # earliest binding if two ever hold the same secret.
    binding = next((b for b in signed if (b.owner, b.repo) == (owner, repo)), None)
    if binding is None:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    event = request.headers.get("X-GitHub-Event")
    if event in ("check_suite", "status"):
        verified = ci_observation.checks_finished(
            session, binding, _finished(event, body)
        )
        return {"verified_runs": verified} if verified else Response(status_code=204)
    if event != "pull_request":
        return Response(status_code=204)
    action = body.get("action")
    if action not in {"opened", "synchronize", "reopened", "closed"}:
        return Response(status_code=204)
    pr = body.get("pull_request")
    if not isinstance(pr, dict) or "number" not in pr:
        return Response(status_code=204)

    _require_readable(session, binding)
    token = github_token.token_for(binding.company_id, binding.owner, binding.repo)
    try:
        run, created = _ingest_pr(session, binding, pr, token)
    except github_adapter.GitHubRateLimited as exc:
        raise _rate_limited(exc) from exc
    except github_adapter.GitHubNotReadable as exc:
        raise _not_readable(exc, token) from exc
    except ArtifactTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if run is None:
        return Response(status_code=204)
    return {
        "agent_run_id": run.id,
        "version": run.version,
        "created": created,
    }


@router.post("/backfill")
def backfill_github_repository(
    payload: GitHubBackfillRequest,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_company_role(session, user, payload.company_id, "Manager")
    binding = _repository_binding(
        session, payload.company_id, payload.owner, payload.repo
    )
    if binding is None:
        raise HTTPException(
            status_code=404, detail=refusals.say("repository_not_bound")
        )
    _require_readable(session, binding)
    token = github_token.token_for(binding.company_id, binding.owner, binding.repo)

    try:
        pull_requests = github_adapter.fetch_pull_requests(
            binding.owner,
            binding.repo,
            token=token,
            state="all",
            since=payload.since.isoformat() if payload.since else None,
        )
    except github_adapter.GitHubRateLimited as exc:
        raise _rate_limited(exc) from exc
    except github_adapter.GitHubNotReadable as exc:
        raise _not_readable(exc, token) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=refusals.say("github_failed")
        ) from exc

    ingested = 0
    skipped = 0
    errors = []
    for pr in pull_requests:
        try:
            run, created = _ingest_pr(session, binding, pr, token)
            if run is None or not created:
                skipped += 1
            else:
                ingested += 1
        except github_adapter.GitHubRateLimited as exc:
            raise _rate_limited(exc) from exc
        except ArtifactTooLargeError:
            errors.append(
                {
                    "number": pr.get("number"),
                    "error": "artifact exceeds the 2 MiB limit",
                }
            )
        except Exception:  # noqa: BLE001 - Isolate each PR so backfill can report partial failures.
            errors.append(
                {"number": pr.get("number"), "error": "unable to ingest pull request"}
            )
    return {"ingested": ingested, "skipped": skipped, "errors": errors}
