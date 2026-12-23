"""Where the backend refuses a request with a bare text, read from the syntax tree.

``test_agent_language.py`` holds the counts to ``uncoded_refusals.json``: a new
refusal is said with a code (``services/contracts/refusals.py``, issue #1010).
"""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# Refusals that carry no code on purpose. Sign-in, registration, invitation,
# password and single sign-on answers keep the words they have, alike for an
# account that exists and one that does not; SCIM's error format is its RFC's
# (7644, section 3.12); the chat platforms call their routes, no person reads them.
UNCODED_ON_PURPOSE = (
    "auth_deps.py",
    "passwords.py",
    "routers/auth.py",
    "routers/chat_interactions.py",
    "routers/invitations.py",
    "routers/scim",
    "routers/sso",
    "routers/team_sso.py",
    "services/integrations/chat_signatures.py",
    "services/platform/oidc",
    "services/platform/password_change.py",
    "services/platform/sso_",
)


@cache
def trees() -> dict[str, ast.Module]:
    return {
        path.relative_to(APP).as_posix(): ast.parse(path.read_text())
        for path in sorted(APP.rglob("*.py"))
    }


def called(node: ast.Call) -> str:
    return getattr(node.func, "id", getattr(node.func, "attr", ""))


# Modules that refuse a person's input with a plain ``ValueError`` or
# ``TypeError``, which the router answers with.
PLAIN_ERRORS = ("services/workspace/stack_", "services/producers/console_clis.py")


def passed_on(handler: ast.ExceptHandler, to: set[str]) -> set[str]:
    """What *handler* catches, when it hands the exception to one of *to*."""
    used = any(
        isinstance(leaf, ast.Name) and leaf.id == handler.name
        for call in ast.walk(handler)
        if isinstance(call, ast.Call) and called(call) in to
        for leaf in ast.walk(call)
    )
    if not used or handler.type is None:
        return set()
    names = {
        getattr(kind, "id", getattr(kind, "attr", ""))
        for kind in ast.walk(handler.type)
        if isinstance(kind, ast.Name | ast.Attribute)
    }
    builtin = {"Exception", "ValueError", "TypeError", "RuntimeError"}
    return {name for name in names if name[:1].isupper()} - builtin


@cache
def answered() -> set[str]:
    """The exceptions whose text becomes a ``detail``: a router answers with
    them (``except X as exc: raise HTTPException(..., detail=exc.detail)``, or a
    helper of its own that does), or a service passes them on to one it does."""
    handlers = {
        where: [h for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler)]
        for where, tree in trees().items()
    }
    names: set[str] = set()
    for where, found in handlers.items():
        if where.startswith("routers/"):
            answers = {"HTTPException"} | {
                function.name
                for function in trees()[where].body
                if isinstance(function, ast.FunctionDef)
                and function.name.startswith("_")
                and any(
                    isinstance(call, ast.Call) and called(call) == "HTTPException"
                    for call in ast.walk(function)
                )
            }
            names |= {n for h in found if h.name for n in passed_on(h, answers)}
    while True:
        more = {
            n
            for found in handlers.values()
            for h in found
            if h.name
            for n in passed_on(h, names)
        }
        if more <= names:
            return names
        names |= more


def is_sentence(node: ast.AST) -> bool:
    """A text written where it is raised: a literal with a space, or an f-string."""
    if isinstance(node, ast.JoinedStr):
        return True
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and " " in node.value
    )


def uncoded() -> dict[str, int]:
    """How many refusals of each file are said with a text that has no code."""
    answers = answered() | {"HTTPException"}
    found: dict[str, int] = {}
    for where, tree in trees().items():
        if where.startswith(UNCODED_ON_PURPOSE):
            continue
        plain = {"ValueError", "TypeError"} if where.startswith(PLAIN_ERRORS) else set()
        refused = answers | plain
        count = sum(
            any(map(is_sentence, [*call.args, *(k.value for k in call.keywords)]))
            for call in ast.walk(tree)
            if isinstance(call, ast.Call) and called(call) in refused
        )
        if count:
            found[where] = count
    return found
