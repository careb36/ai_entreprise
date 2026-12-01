"""Standards drafts nobody typed into the repository: the ScrumMaster's
proposal and the every-delivery migration (issue #700, part 3;
``docs/archive/design/COMPANY_STANDARDS.md`` §7, §12 decisions 6 and 9).

Pure: text in, bytes out, every refusal named. The bytes are then read by
``company_standards.parse`` exactly like a file a person committed, so a
draft written here obeys every rule of the file (the closed list of kinds,
no ``STD-`` id, globs and patterns checked).

**The ScrumMaster's proposal** (decision 9). At a retrospective it may answer
with a block in this form, which ``parse_proposals`` reads::

    STANDARD
    id = "ACME-TEST-1"
    title = "..."
    ...                      # the fields of one [[standard]] table, in TOML
    WHY: <which problem of this sprint it prevents>
    END

``compose`` appends the table to the bytes of the version in force (or to an
empty file), so the draft is that version plus one standard. An agent may
propose only the kinds the backend evaluates itself: a ``command`` standard
runs code on the company's machine, and its author would be the party whose
deliveries it judges, so it comes only from a file a person reviewed
(least privilege: NIST SP 800-53 AC-6, CM-5). ``WHY`` is the agent's claim;
the draft cites the retrospective's numbers the platform computed beside it.

**The every-delivery migration** (decision 6). ``every_delivery_file`` writes
the company's every-delivery commands as ``command`` standards
(``ED-CMD-<n>``, blocking, every delivery, every role). Each one's guards
are the files its command line names (``guard_candidates``) that exist at the
default branch's head; a command whose guards cannot be found keeps none,
and the parser refuses it (``command_without_guards``), so the Owner adds
them in ``.fabrique/standards.toml`` and imports it instead.
"""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from typing import Any

from services.contracts import company_standards as schema

MAX_PROPOSALS = 2
WHY_LIMIT = 1000
BODY_LIMIT = 4000
AGENT_KINDS = schema.IN_BACKEND_KINDS
EVERY_DELIVERY_PREFIX = "ED-CMD"
# A command line's token that names a file in the repository.
_FILE_SUFFIXES = (
    ".py", ".sh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1",
    ".json", ".toml", ".cfg", ".ini", ".yaml", ".yml",
)  # fmt: skip
# The manifests whose content decides what a folder's tools do.
MANIFESTS = ("pyproject.toml", "package.json", "setup.cfg", "tox.ini", "Makefile")

_PROPOSAL = re.compile(
    r"^STANDARD\s*$(?P<body>.*?)^WHY:\s*(?P<why>.+?)\s*$\s*^END\s*$",
    re.MULTILINE | re.DOTALL,
)


def proposal_format() -> str:
    """The answer format the ScrumMaster is asked for."""
    return (
        "You may also propose at most "
        f"{MAX_PROPOSALS} company standards: checks the Verifier runs without a "
        "model on every delivery whose paths they name. Propose one only when a "
        "deterministic check would have caught a problem of this sprint. Allowed "
        f"kinds: {', '.join(AGENT_KINDS)} (never command). Each exactly in this "
        "form, the middle lines being the TOML fields of one standard (id, title, "
        "rule, binds, kind, severity, owner and the kind's own fields; the id "
        "matches LETTERS-AREA-NUMBER and never starts with STD-):\n\n"
        "STANDARD\n"
        'id = "<COMPANY>-<AREA>-<n>"\n'
        "...\n"
        "WHY: <which problem of this sprint it prevents>\n"
        "END\n"
        "A standard is a proposal: an Owner decides whether it is put in force."
    )


def parse_proposals(text: str) -> list[dict[str, str]]:
    """The blocks in the expected form, at most ``MAX_PROPOSALS``; anything
    else is ignored."""
    out: list[dict[str, str]] = []
    for match in _PROPOSAL.finditer(text or ""):
        body = match["body"].strip()
        why = match["why"].strip()[:WHY_LIMIT]
        if body and why and len(body) <= BODY_LIMIT:
            out.append({"body": body, "why": why})
        if len(out) == MAX_PROPOSALS:
            break
    return out


def compose(base: bytes | None, body: str, note: str) -> bytes:
    """Pure: *base* (the version in force, or nothing) with *body* appended
    as one more ``[[standard]]`` table under a comment *note*."""
    head = bytes(base or b"").decode("utf-8", errors="strict").rstrip()
    if not head:
        head = f"format = {schema.FORMAT}"
    comment = " ".join(note.split())[:200]
    return f"{head}\n\n# {comment}\n[[standard]]\n{body.strip()}\n".encode()


def proposal_refusal(parsed: schema.Parsed, base_ids: set[str]) -> str | None:
    """Why a composed proposal is dropped, or None: the file refused, a
    standard refused, no new standard, more than one, or a kind an agent may
    not propose."""
    if parsed.file_refusals or parsed.refusals:
        first = (parsed.file_refusals or parsed.refusals)[0]
        return f"{first.get('code')}: {first.get('message')}"
    added = [s for s in parsed.standards if s.get("id") not in base_ids]
    if len(added) != 1:
        return "the proposal adds no standard, or more than one"
    if added[0].get("kind") not in AGENT_KINDS:
        return (
            f"agent_command: an agent proposes only {', '.join(AGENT_KINDS)}; "
            "a command standard comes from a file a person reviewed"
        )
    return None


def _inside(path: str) -> str | None:
    clean = posixpath.normpath(path)
    if clean in ("..", ".") or clean.startswith(("../", "/")):
        return None
    return clean


def guard_candidates(command: str, folder: str | None) -> tuple[list[str], list[str]]:
    """Pure: ``(named, manifests)``, the repository paths a command's verdict
    may depend on: the files its command line names (resolved from
    *folder*), and the folder's manifests. The caller keeps those present
    at the default branch."""
    try:
        tokens = shlex.split(command or "")
    except ValueError:
        tokens = (command or "").split()
    named: list[str] = []
    for token in tokens:
        token = token.strip("'\"")
        if token.startswith(("-", "/")) or not token.lower().endswith(_FILE_SUFFIXES):
            continue
        path = _inside(posixpath.join(folder, token) if folder else token)
        if path and path not in named:
            named.append(path)
    manifests = [
        p
        for p in (
            _inside(posixpath.join(folder, m) if folder else m) for m in MANIFESTS
        )
        if p and p not in named
    ]
    return named, manifests


def _string(value: str) -> str:
    # A TOML basic string: JSON's escapes are TOML's (\\, \", \n, \uXXXX).
    return json.dumps(value, ensure_ascii=True)


def every_delivery_file(
    commands: list[dict[str, Any]], guards: list[list[str]]
) -> bytes:
    """Pure: the every-delivery *commands* (``{"command", "folder"}``) as a
    standards file, the *n*-th with ``guards[n]`` (possibly empty)."""
    lines = [
        "# Written by La Fabrique from stack_profile.every_delivery (issue #700).",
        "# Review each command and its guards before an Owner activates it.",
        f"format = {schema.FORMAT}",
    ]
    for index, entry in enumerate(commands, start=1):
        command = str(entry.get("command") or "")
        folder = entry.get("folder")
        table = [
            "",
            "[[standard]]",
            f'id = "{EVERY_DELIVERY_PREFIX}-{index}"',
            f"title = {_string(f'Every-delivery command {index}')}",
            f"rule = {_string(f'Runs on every delivery and exits 0: {command}')}",
            'binds = ["*"]',
            'kind = "command"',
            f"command = {_string(command)}",
        ]
        if folder:
            table.append(f"folder = {_string(str(folder))}")
        if index - 1 < len(guards) and guards[index - 1]:
            # Guards are repository paths; the parser joins none of them.
            listed = ", ".join(_string(g) for g in guards[index - 1])
            table.append(f"guards = [{listed}]")
        table += ['severity = "blocking"', 'owner = "Owner"']
        lines += table
    return ("\n".join(lines) + "\n").encode()
