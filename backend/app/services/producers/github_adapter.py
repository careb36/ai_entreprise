import hashlib
import hmac
import os
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import wraps
from typing import Any, TypeVar
from urllib.parse import quote, urlsplit

import httpx
from schemas import AgentRunCreate

GITHUB_API_URL = "https://api.github.com"
_CLAUDE_TRAILER = re.compile(r"Co-Authored-By:\s*Claude", re.IGNORECASE)
_DIFF_FILE = re.compile(r"^diff --git a/(.*?) b/(.*)$", re.MULTILINE)


class GitHubRateLimited(Exception):
    def __init__(self, reset_at: str | None = None):
        self.reset_at = reset_at
        super().__init__(
            f"GitHub API rate limit exceeded; reset at {reset_at or 'unknown'}"
        )


class GitHubApiError(Exception):
    """GitHub refused or could not be reached; ``status`` is GitHub's, or None."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GitHubNotReadable(GitHubApiError):
    """GitHub answered 401, 403 or 404: this caller may not read it, or it is not there."""


def verify_webhook_signature(
    secret: str, body: bytes, signature_header: str | None
) -> bool:
    if not isinstance(signature_header, str) or not signature_header.startswith(
        "sha256="
    ):
        return False
    supplied = signature_header[len("sha256=") :]
    if len(supplied) != hashlib.sha256().digest_size * 2:
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied)


def infer_producer(
    author_login: str, author_type: str | None, commit_messages: list[str]
) -> tuple[str, str]:
    login = author_login or "unknown"
    normalized_login = login.casefold()
    if normalized_login == "copilot" or normalized_login.endswith(
        "copilot-swe-agent[bot]"
    ):
        producer = "copilot"
    elif any(_CLAUDE_TRAILER.search(message) for message in commit_messages):
        producer = "claude-code"
    elif normalized_login.endswith("[bot]") or author_type == "Bot":
        producer = f"bot:{login}"
    else:
        producer = f"human:{login}"
    return producer, login


def _changed_files(diff_text: str) -> list[str]:
    return [match.group(2) for match in _DIFF_FILE.finditer(diff_text)]


def pr_to_agent_run_payload(
    *,
    company_id: int,
    owner: str,
    repo: str,
    pr: dict,
    commits: list[dict],
    diff_text: str,
) -> AgentRunCreate:
    commit_messages = [commit["commit"]["message"] for commit in commits]
    user = pr.get("user") or {}
    producer, raw_author = infer_producer(
        user.get("login") or "unknown",
        user.get("type"),
        commit_messages,
    )
    head = pr.get("head") or {}
    base = pr.get("base") or {}
    return AgentRunCreate(
        company_id=company_id,
        external_ref=f"github:{owner}/{repo}#{pr['number']}",
        producer=producer,
        model=None,
        subject={
            "repository": f"{owner}/{repo}",
            "base_branch": (base.get("ref") or ""),
            "head_branch": (head.get("ref") or ""),
            "head_sha": head.get("sha"),
            "pr_url": pr.get("html_url"),
            "changed_files": _changed_files(diff_text),
            "raw_author": raw_author,
            "inferred_producer": producer,
        },
        claims={
            "title": pr["title"],
            "body": pr.get("body") or "",
            "commit_messages": commit_messages,
        },
        artifact=diff_text,
        started_at=pr.get("created_at"),
        finished_at=pr.get("merged_at") or pr.get("closed_at"),
    )


def should_include(producer: str, inclusion_rule: str) -> bool:
    if inclusion_rule == "all":
        return True
    is_bot = producer in {"copilot", "claude-code"} or producer.startswith("bot:")
    if inclusion_rule == "bots_only":
        return is_bot
    if inclusion_rule == "non_bots":
        return not is_bot
    raise ValueError(f"unsupported GitHub inclusion rule: {inclusion_rule}")


def _headers(token: str | None, accept: str) -> dict[str, str]:
    """A token goes only where the caller passes one; there is no default."""
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


def _next_link(response: httpx.Response) -> str | None:
    for link in response.headers.get("Link", "").split(","):
        match = re.match(r'\s*<([^>]+)>;\s*rel="([^"]+)"', link)
        if match and match.group(2) == "next":
            return match.group(1)
    return None


_Read = TypeVar("_Read", bound=Callable[..., Any])


def _named_errors(read: _Read) -> _Read:
    """*read* raising ``GitHubRateLimited`` or ``GitHubApiError``, never a
    transport exception or a parsing one."""

    @wraps(read)
    def reading(*args: Any, **kwargs: Any) -> Any:
        try:
            return read(*args, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubApiError(
                f"GitHub could not be read: {type(exc).__name__}"
            ) from exc
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise GitHubApiError(
                "GitHub returned a response that is not understood"
            ) from exc

    return reading  # type: ignore[return-value]


def _raise_when_rate_limited(response: httpx.Response) -> None:
    """GitHub's primary limit (no request left) or a secondary one (429, or a
    ``Retry-After``), which it also answers with 403."""
    if response.status_code not in (403, 429):
        return
    if response.headers.get("X-RateLimit-Remaining") == "0":
        raise GitHubRateLimited(response.headers.get("X-RateLimit-Reset"))
    if response.status_code == 429 or "Retry-After" in response.headers:
        raise GitHubRateLimited()


def _get(
    url: str, *, token: str | None, accept: str, params: dict | None = None
) -> httpx.Response:
    response = httpx.get(
        url, headers=_headers(token, accept), params=params, timeout=30.0
    )
    _raise_when_rate_limited(response)
    if response.status_code in (401, 403, 404):
        raise GitHubNotReadable(
            f"GitHub answered {response.status_code} to GET {urlsplit(url).path}",
            response.status_code,
        )
    response.raise_for_status()
    return response


def _pages(url: str, *, token: str | None, params: dict | None = None) -> Iterator[Any]:
    """The body of each page, following ``Link: rel="next"`` on the same origin."""
    visited = set()
    next_url: str | None = url
    origin = urlsplit(url)[:2]
    while next_url and next_url not in visited:
        if urlsplit(next_url)[:2] != origin:
            raise ValueError("GitHub pagination link changed API origin")
        visited.add(next_url)
        response = _get(
            next_url,
            token=token,
            accept="application/vnd.github+json",
            params=params if len(visited) == 1 else None,
        )
        yield response.json()
        next_url = _next_link(response)


def _paged_json(url: str, *, token: str | None, params: dict | None = None):
    results = []
    for data in _pages(url, token=token, params=params):
        if not isinstance(data, list):
            raise ValueError("GitHub API returned an unexpected paginated response")  # noqa: TRY004 - Preserve the adapter's response-value error contract.
        results.extend(data)
    return results


def _parse_datetime(value) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed


def fetch_pull_requests(
    owner: str,
    repo: str,
    *,
    token: str | None = None,
    state: str = "all",
    since: str | None = None,
    base_url: str = GITHUB_API_URL,
) -> list[dict]:
    url = (
        f"{base_url.rstrip('/')}/repos/{quote(owner, safe='')}/"
        f"{quote(repo, safe='')}/pulls"
    )
    pulls = _paged_json(
        url,
        token=token,
        params={
            "state": state,
            "per_page": 100,
            "sort": "created",
            "direction": "asc",
        },
    )
    since_dt = _parse_datetime(since)
    if since_dt is None:
        return pulls
    filtered = []
    for pr in pulls:
        created_at = _parse_datetime(pr.get("created_at"))
        if created_at is None:
            continue
        comparable_created = (
            created_at.replace(tzinfo=UTC) if created_at.tzinfo is None else created_at
        )
        comparable_since = (
            since_dt.replace(tzinfo=UTC) if since_dt.tzinfo is None else since_dt
        )
        if comparable_created >= comparable_since:
            filtered.append(pr)
    return filtered


def fetch_pr_commits(
    owner: str,
    repo: str,
    number: int,
    *,
    token: str | None = None,
    base_url: str = GITHUB_API_URL,
) -> list[dict]:
    url = (
        f"{base_url.rstrip('/')}/repos/{quote(owner, safe='')}/"
        f"{quote(repo, safe='')}/pulls/{number}/commits"
    )
    return _paged_json(url, token=token, params={"per_page": 100})


@_named_errors
def fetch_pr_diff(
    owner: str,
    repo: str,
    number: int,
    *,
    token: str | None = None,
    base_url: str = GITHUB_API_URL,
) -> str:
    url = (
        f"{base_url.rstrip('/')}/repos/{quote(owner, safe='')}/"
        f"{quote(repo, safe='')}/pulls/{number}"
    )
    return _get(url, token=token, accept="application/vnd.github.v3.diff").text


# -- The checks of a commit, for the CI reading (``ci_observation``) ----------------

# GitHub serves 100 entries a page; a commit with more pages than this is not
# read in part, it is not read.
MAX_CHECK_PAGES = 10
_ACTIONS_APP = "github-actions"
_NAME_CHARS = 120


def _repo_url(base_url: str, owner: str, repo: str, path: str) -> str:
    return (
        f"{base_url.rstrip('/')}/repos/{quote(owner, safe='')}/"
        f"{quote(repo, safe='')}/{path}"
    )


@_named_errors
def fetch_pull_request(
    owner: str,
    repo: str,
    number: int,
    *,
    token: str | None = None,
    base_url: str = GITHUB_API_URL,
) -> dict:
    """The pull request as GitHub has it now."""
    pr = _get(
        _repo_url(base_url, owner, repo, f"pulls/{int(number)}"),
        token=token,
        accept="application/vnd.github+json",
    ).json()
    if not isinstance(pr, dict):
        raise GitHubApiError("GitHub returned an unexpected pull request")
    return pr


def _listed(
    url: str, key: str, *, token: str | None, page_is_ours: Callable[[dict], bool]
) -> list[dict]:
    """Every item under *key* over all the pages; an error when any is missing."""
    items: list[dict] = []
    for number, page in enumerate(_pages(url, token=token, params={"per_page": 100})):
        if number >= MAX_CHECK_PAGES:
            raise GitHubApiError("the commit has more checks than are read")
        if not page_is_ours(page):
            raise GitHubApiError("GitHub answered about another commit or repository")
        items.extend(page[key])
        total = page["total_count"]
    if len(items) < total:
        raise GitHubApiError("GitHub listed fewer checks than it counted")
    return items


def _entry(kind: str, name: Any, app: dict | None, item: dict) -> dict[str, Any]:
    printable = "".join(c if c.isprintable() else " " for c in str(name or ""))
    return {
        "kind": kind,
        "name": printable[:_NAME_CHARS],
        "app": (app or {}).get("slug"),
        "status": item.get("status"),
        "conclusion": item.get("conclusion"),
    }


def _suite_says_more(suite: dict) -> bool:
    """Whether a check suite holds something its check runs do not show: work
    not finished, or an end with no run (a workflow waiting for approval). An
    app that was offered the commit and never started one is not work."""
    if suite.get("status") != "completed":
        started = bool(suite.get("latest_check_runs_count"))
        return started or (suite.get("app") or {}).get("slug") == _ACTIONS_APP
    return suite.get("conclusion") not in ("success", "neutral", "skipped")


@_named_errors
def fetch_commit_checks(
    owner: str,
    repo: str,
    sha: str,
    *,
    token: str | None = None,
    base_url: str = GITHUB_API_URL,
) -> list[dict[str, Any]]:
    """What GitHub holds of *sha* in ``owner/repo``: each check run (the latest
    of a name in its suite), each suite that says more than its runs, and the
    latest commit status of each context, as ``{kind, name, app, status,
    conclusion}``. An entry of another commit or repository is an error, never
    left out in silence.

    REST: "List check runs for a Git reference", "List check suites for a Git
    reference" and "Get the combined status for a specific reference". A pull
    request from a fork has its checks here, in the repository it was opened
    against; the fork's own are another repository's.
    """
    full_name = f"{owner}/{repo}".casefold()

    def ours(body: dict) -> bool:
        repository = (body.get("repository") or {}).get("full_name")
        return repository is None or repository.casefold() == full_name

    def listed(path: str, key: str) -> list[dict]:
        items = _listed(
            _repo_url(base_url, owner, repo, f"commits/{quote(sha, safe='')}/{path}"),
            key,
            token=token,
            page_is_ours=ours,
        )
        if any(item["head_sha"] != sha or not ours(item) for item in items):
            raise GitHubApiError("GitHub answered about another commit or repository")
        return items

    entries = [
        _entry("check_run", run.get("name"), run.get("app"), run)
        for run in listed("check-runs", "check_runs")
    ]
    for suite in listed("check-suites", "check_suites"):
        if _suite_says_more(suite):
            app = suite.get("app") or {}
            entries.append(_entry("check_suite", app.get("name"), app, suite))
    statuses = _listed(
        _repo_url(base_url, owner, repo, f"commits/{quote(sha, safe='')}/status"),
        "statuses",
        token=token,
        page_is_ours=lambda body: body["sha"] == sha and ours(body),
    )
    for status in statuses:
        state = status["state"]
        ended = {
            "status": "pending" if state == "pending" else "completed",
            "conclusion": None if state == "pending" else state,
        }
        entries.append(_entry("status", status.get("context"), None, ended))
    return entries


# -- Issues, for the owner action close_issue (docs/design/owner-actions.md) ---------

_REPOSITORY_URL = re.compile(
    r"^(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$"
)


def configured_token() -> str | None:
    """The backend's configured ``GITHUB_TOKEN`` (closing an issue needs issues:
    write). For a repository a company named, ask ``github_token.token_for``."""
    from config import settings

    return os.getenv("GITHUB_TOKEN") or settings.GITHUB_TOKEN


def repository_of(remote_url: str | None) -> tuple[str, str] | None:
    """``(owner, repo)`` of a github.com remote URL without credentials, else None."""
    match = _REPOSITORY_URL.match((remote_url or "").strip())
    return (match.group(1), match.group(2)) if match else None


def _issue_url(base_url: str, owner: str, repo: str, suffix: str = "") -> str:
    return (
        f"{base_url.rstrip('/')}/repos/{quote(owner, safe='')}/"
        f"{quote(repo, safe='')}/issues{suffix}"
    )


def _send(method: str, url: str, *, token: str | None, body: dict) -> dict:
    try:
        response = httpx.request(
            method,
            url,
            headers=_headers(token, "application/vnd.github+json"),
            json=body,
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        raise GitHubApiError(
            f"GitHub could not be reached: {type(exc).__name__}"
        ) from exc
    _raise_when_rate_limited(response)
    if response.status_code >= 400:
        raise GitHubApiError(
            f"GitHub answered {response.status_code} to {method} {urlsplit(url).path}",
            response.status_code,
        )
    data = response.json()
    if not isinstance(data, dict):
        raise GitHubApiError("GitHub returned an unexpected response")
    return data


def list_open_issues(
    owner: str,
    repo: str,
    *,
    token: str | None = None,
    limit: int = 100,
    base_url: str = GITHUB_API_URL,
) -> list[dict]:
    """The open issues (pull requests left out), newest first: number, title, URL."""
    try:
        response = _get(
            _issue_url(base_url, owner, repo),
            token=token,
            accept="application/vnd.github+json",
            params={"state": "open", "per_page": min(limit, 100), "sort": "created"},
        )
    except httpx.HTTPError as exc:
        raise GitHubApiError(f"GitHub could not list the issues: {exc}") from exc
    data = response.json()
    if not isinstance(data, list):
        raise GitHubApiError("GitHub returned an unexpected issue list")
    return [
        {"number": i["number"], "title": i.get("title") or "", "url": i.get("html_url")}
        for i in data
        if isinstance(i, dict) and "pull_request" not in i and "number" in i
    ][:limit]


def comment_on_issue(
    owner: str,
    repo: str,
    number: int,
    body: str,
    *,
    token: str | None = None,
    base_url: str = GITHUB_API_URL,
) -> dict:
    """Post *body* exactly as given; GitHub's id, URL and the body it stored."""
    data = _send(
        "POST",
        _issue_url(base_url, owner, repo, f"/{int(number)}/comments"),
        token=token,
        body={"body": body},
    )
    return {"id": data.get("id"), "url": data.get("html_url"), "body": data.get("body")}


def close_issue(
    owner: str,
    repo: str,
    number: int,
    *,
    token: str | None = None,
    base_url: str = GITHUB_API_URL,
) -> dict:
    """Close the issue as completed; its URL and the state GitHub answered."""
    data = _send(
        "PATCH",
        _issue_url(base_url, owner, repo, f"/{int(number)}"),
        token=token,
        body={"state": "closed", "state_reason": "completed"},
    )
    return {"url": data.get("html_url"), "state": data.get("state")}
