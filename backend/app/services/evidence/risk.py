"""
How much a delivery needs a person: a deterministic risk tier from its paths.

``classify`` reads file paths and returns ``low``, ``medium`` or ``high`` with
the reasons. ``high`` is a delivery that touches authentication, secrets,
payments or the CI pipeline, or, for a company that hosts the factory, a
protected path (the area ``grader``: the graders, the evidence, CI, the rules,
``services/contracts/protected_paths.py``); ``medium`` one that touches shell scripts,
database migrations, dependency manifests or container and infrastructure
files; anything else is ``low``. The tier is the highest any path reaches, so
adding files never lowers it, and size plays no part.

The words (``sso``, ``auth``, ``payment``…) mark only a file that can run or
configure something: prose (``.md``, ``.mdx``, ``.rst``, ``.txt``) changes no
behaviour, and a changelog fragment named after the SSO work it describes was
held for a person as an authentication change (issue #766). A secret's file
name and a CI path are still high whatever the suffix.

The paths come from the workspace daemon's report of what it wrote (an
observation) and from what the producer declared (a claim). Declared paths
can only raise the tier, never lower it, so taking both is safe. A producer
may also raise the tier itself with ``claims["risk"] = {"tier": ..., "reason":
...}``; a lower tier there is ignored. The daemon reports neither file modes
nor deletions, so executable bits and removed files are not classified.

Tool calls raise the tier too (``raise_for_tool_calls``): a call La Fabrique
does not know to be read-only that may have changed something, including one
whose outcome is unknown, makes it at least ``medium``. An MCP server's
``readOnlyHint`` is that server's claim and never keeps the tier down; the
company's list of read-only tools (``mcp_servers.read_only_tools``) does
(issue #934).

A high tier sends an approved task to a person at every autonomy level
(``services/loop/task_worker.py``): autonomy decides how much routine work goes
without a person, and this is not routine.
"""

import re
from collections.abc import Iterable, Sequence
from typing import Any

from services.contracts import protected_paths
from services.evidence import observation_texts

RISK_LOW = "low"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"
_RANK = {RISK_LOW: 0, RISK_MEDIUM: 1, RISK_HIGH: 2}
_MAX_REASONS = 10
GRADER_AREA = "grader"

# Words in a path (split on separators and camelCase) that mark it.
_HIGH_WORDS = {
    "authentication": {
        "auth",
        "authn",
        "authz",
        "authentication",
        "authenticate",
        "authorization",
        "authorize",
        "login",
        "logout",
        "signin",
        "signup",
        "password",
        "passwords",
        "passwd",
        "jwt",
        "oauth",
        "oauth2",
        "sso",
        "saml",
        "rbac",
        "permission",
        "permissions",
    },
    "secrets": {"secret", "secrets", "credential", "credentials"},
    "payments": {
        "payment",
        "payments",
        "billing",
        "stripe",
        "checkout",
        "invoice",
        "invoices",
        "paypal",
    },
}
_SECRET_FILES = {
    ".env",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "id_rsa",
    "id_ecdsa",
    "id_ed25519",
}
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")
CI_AREA = "CI pipeline"
_CI_PREFIXES = (".github/workflows/", ".github/actions/", ".circleci/")
_CI_FILES = {".gitlab-ci.yml", "jenkinsfile", "azure-pipelines.yml"}

_SHELL_SUFFIXES = (".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd")
_MIGRATION_DIRS = {"migrations", "migration", "alembic"}
_DEPENDENCY_FILES = {
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "pyproject.toml",
    "poetry.lock",
    "pipfile",
    "pipfile.lock",
    "setup.py",
    "setup.cfg",
    "go.mod",
    "go.sum",
    "cargo.toml",
    "cargo.lock",
    "gemfile",
    "gemfile.lock",
}
_INFRA_SUFFIXES = (".tf", ".tfvars")
# Prose: no behaviour, so the area words do not mark it.
_PROSE_SUFFIXES = (".md", ".mdx", ".rst", ".txt")


def _words(path: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", path)
    return {word for word in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if word}


def _classify_path(path: str) -> tuple[str, str] | None:
    """``(tier, area)`` for one path, or ``None`` when nothing marks it."""
    normalized = path.replace("\\", "/").lower().lstrip("/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    name = normalized.rsplit("/", 1)[-1]
    segments = set(normalized.split("/")[:-1])
    words = _words(path)

    if name in _SECRET_FILES or (
        name.startswith(".env.") and name not in {".env.example", ".env.sample"}
    ):
        return RISK_HIGH, "secrets"
    if name.endswith(_SECRET_SUFFIXES):
        return RISK_HIGH, "secrets"
    if normalized.startswith(_CI_PREFIXES) or name in _CI_FILES:
        return RISK_HIGH, CI_AREA
    prose = name.endswith(_PROSE_SUFFIXES) and not name.startswith("requirements")
    for area, marks in _HIGH_WORDS.items():
        if words & marks and not prose:
            return RISK_HIGH, area

    if name.endswith(_SHELL_SUFFIXES):
        return RISK_MEDIUM, "shell script"
    if segments & _MIGRATION_DIRS or name.endswith(".sql"):
        return RISK_MEDIUM, "database migration"
    if name in _DEPENDENCY_FILES or (
        name.startswith("requirements") and name.endswith(".txt")
    ):
        return RISK_MEDIUM, "dependencies"
    if name.startswith(("dockerfile", "docker-compose", "compose.")) or name.endswith(
        _INFRA_SUFFIXES
    ):
        return RISK_MEDIUM, "containers and infrastructure"
    return None


def ci_paths(paths: Iterable[str]) -> list[str]:
    """The *paths* that define a CI pipeline."""
    return [path for path in paths if _classify_path(path) == (RISK_HIGH, CI_AREA)]


def classify(
    paths: Iterable[str],
    declared_risk: Any = None,
    protected: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The tier of a delivery and the reasons for it.

    *declared_risk* is the producer's own ``{"tier", "reason"}``: it may raise
    the tier (with its reason quoted as the producer's), never lower it.
    *protected* is the protected-path list in force for a company that hosts
    the factory (``services/contracts/protected_paths.py``): a path it matches
    is ``high`` with the area ``grader``, before any other area. ``None`` (any
    other company) leaves those paths to the rest of the classification.
    """
    tier = RISK_LOW
    reasons: list[str] = []
    seen: set[str] = set()
    for path in paths:
        if not isinstance(path, str) or not path or path in seen:
            continue
        seen.add(path)
        found = (
            (RISK_HIGH, GRADER_AREA)
            if protected and protected_paths.matches([path], protected)
            else _classify_path(path)
        )
        if found is None:
            continue
        path_tier, area = found
        if _RANK[path_tier] > _RANK[tier]:
            tier = path_tier
        if len(reasons) < _MAX_REASONS:
            reasons.append(f"{area}: {path}")

    if isinstance(declared_risk, dict):
        declared = str(declared_risk.get("tier") or "").strip().lower()
        reason = str(declared_risk.get("reason") or "").strip()
        if declared in _RANK and reason and _RANK[declared] > _RANK[tier]:
            tier = declared
            reasons.append(f"raised by the producer: {reason[:200]}")
    return {"tier": tier, "reasons": reasons}


def raise_for_unread_changes(
    result: dict[str, Any], context: dict[str, Any] | None
) -> dict[str, Any]:
    """At least ``medium`` when the delivery modified a file the Developer
    never read (``context_read.check_context_read``): a change decided
    without looking at the code it replaces is not routine. Only when the
    workspace tools were in use at all (any call, a listing or a failed read
    included): a producer without them is classified by its paths alone. The
    tier never goes down here."""
    if (
        not context
        or not context.get("workspace_tools_used")
        or not context.get("modified_unread")
    ):
        return result
    tier = result["tier"]
    if _RANK[RISK_MEDIUM] > _RANK[tier]:
        tier = RISK_MEDIUM
    reasons = list(result["reasons"])
    if len(reasons) < _MAX_REASONS:
        unread = [str(p) for p in context["modified_unread"]]
        reasons.append("modified without reading first: " + ", ".join(unread[:5]))
    return {"tier": tier, "reasons": reasons}


# A tool call's ``outcome`` (``services/tools/mcp_outcome.py``): nothing was
# sent, or it was sent and no answer came.
OUTCOME_NOT_RUN = "not_run"
OUTCOME_UNKNOWN = "unknown"


def _may_have_written(call: dict[str, Any]) -> bool:
    """Whether a recorded tool call may have changed something.

    ``read_only`` is La Fabrique's classification (a built-in read, or a tool
    the company lists for its server); a server's ``readOnlyHint`` is kept
    apart as its claim (``server_annotations``) and never counts. A call that
    was not sent (``not_run``) changed nothing; one whose outcome is unknown
    (a timeout) may have; a call the server answered may have, whatever its
    answer says (an error result is the server's word). A record without an
    ``outcome`` (built-in tools, older runs) keeps the earlier rule: an error
    did not write.
    """
    if call.get("read_only"):
        return False
    # The workspace edit tool's changes reach the disk only through the
    # delivery (``services/tools/workspace_edits.py``), classified by its paths.
    if (call.get("server"), call.get("tool")) == ("workspace", "edit"):
        return False
    outcome = call.get("outcome")
    if outcome == OUTCOME_NOT_RUN:
        return False
    if outcome is not None:
        return True
    return not call.get("is_error")


def raise_for_tool_calls(result: dict[str, Any], tool_calls: Any) -> dict[str, Any]:
    """At least ``medium`` when a tool call La Fabrique does not know to be
    read-only may have changed something (``_may_have_written``).

    The backend made the calls (``services/tools/mcp_tools.py``), so they are
    observations; such a tool may have changed something outside the
    project, which is not routine. A call whose outcome is unknown (it timed
    out after it was sent) counts: the change may have happened. The tier
    never goes down here.
    """
    if not isinstance(tool_calls, list):
        return result
    calls = [c for c in tool_calls if isinstance(c, dict) and _may_have_written(c)]
    writers = sorted(
        {
            f"{c.get('server')}.{c.get('tool')}"
            for c in calls
            if c.get("outcome") != OUTCOME_UNKNOWN
        }
    )
    unknown = sorted(
        {
            f"{c.get('server')}.{c.get('tool')}"
            for c in calls
            if c.get("outcome") == OUTCOME_UNKNOWN
        }
    )
    if not writers and not unknown:
        return result
    tier = result["tier"]
    if _RANK[RISK_MEDIUM] > _RANK[tier]:
        tier = RISK_MEDIUM
    reasons = list(result["reasons"])
    if writers and len(reasons) < _MAX_REASONS:
        reasons.append(
            "MCP tools not listed as read-only ran: " + ", ".join(writers[:5])
        )
    if unknown and len(reasons) < _MAX_REASONS:
        reasons.append(
            "MCP calls with an unknown outcome (sent, no answer): "
            + ", ".join(unknown[:5])
        )
    return {"tier": tier, "reasons": reasons}


def held_for_a_person(
    check: dict[str, Any], reason: str, area: str = GRADER_AREA
) -> dict[str, Any]:
    """The ``risk_tier`` check raised to ``high`` for *reason*, never lowered:
    what a guard does when the data it needs cannot be read (fail closed), or
    when what it observed is for a person to decide (``tests_removed``)."""
    reasons = [*check.get("reasons", []), f"{area}: {reason}"][-_MAX_REASONS:]
    return {
        **check,
        "tier": RISK_HIGH,
        "reasons": reasons,
        "observation": observation_texts.risk(RISK_HIGH, reasons),
    }


def is_high(tier: str | None) -> bool:
    return tier == RISK_HIGH
