"""Which repositories the deployment's ``GITHUB_TOKEN`` is sent for (issue #955).

The token is the operator's, and a company names the repositories it binds.
So the operator says, in ``GITHUB_TOKEN_REPOSITORIES``, which company may have
which repository read with it: ``<company id>:<owner>/<repo>`` entries, or
``<company id>:<owner>/*``, joined by commas. For any other pair no token is
sent (NIST SP 800-53 AC-3 and AC-6): a public repository is still read, under
GitHub's unauthenticated rate limit.

The owner action ``close_issue`` is apart: its repository is the one the
daemon's own checkout names, never one a company typed.
"""

from __future__ import annotations

import re

from config import settings

from services.producers import github_adapter

_ENTRY = re.compile(
    r"^(?P<company>[1-9][0-9]*):(?P<owner>[A-Za-z0-9-]+)/(?P<repo>\*|[A-Za-z0-9._-]+)$"
)


def _entries() -> tuple[set[tuple[int, str, str]], list[str]]:
    """The listed ``(company, owner, repo)``, folded, and the entries that are none."""
    listed, malformed = set(), []
    for raw in (settings.GITHUB_TOKEN_REPOSITORIES or "").split(","):
        entry = raw.strip()
        if not entry:
            continue
        match = _ENTRY.match(entry)
        if match is None:
            malformed.append(entry)
            continue
        listed.add(
            (int(match["company"]), match["owner"].casefold(), match["repo"].casefold())
        )
    return listed, malformed


def token_for(company_id: int, owner: str, repo: str) -> str | None:
    """The deployment's token when the operator listed this repository for
    this company, else ``None``."""
    listed, _ = _entries()
    owner, repo = owner.casefold(), repo.casefold()
    if (company_id, owner, repo) in listed or (company_id, owner, "*") in listed:
        return github_adapter.configured_token()
    return None


def not_readable(status: int | None, *, with_token: bool) -> dict[str, str]:
    """The named reason GitHub did not let a bound repository be read."""
    if with_token:
        return {
            "code": "github_token_refused",
            "message": f"GitHub answered {status} to the deployment's token: it cannot "
            "read this repository.",
        }
    return {
        "code": "github_not_readable",
        "message": f"GitHub answered {status} without a token: the repository is private "
        "or does not exist. The operator can list it for this company in "
        "GITHUB_TOKEN_REPOSITORIES.",
    }


def startup_warnings() -> list[str]:
    """What an operator should know: a token no repository is listed for, and
    entries that name none."""
    listed, malformed = _entries()
    warnings = [
        f"GITHUB_TOKEN_REPOSITORIES has {entry!r}, which is not "
        "<company id>:<owner>/<repo>: it lists nothing"
        for entry in malformed
    ]
    if github_adapter.configured_token() and not listed:
        warnings.append(
            "GITHUB_TOKEN is set but GITHUB_TOKEN_REPOSITORIES lists no repository: "
            "pull requests are read without it, so private repositories are not "
            "imported (docs/OPERATIONS.md, Upgrade)"
        )
    return warnings
