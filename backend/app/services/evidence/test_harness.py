"""The Verifier's ``test_harness_changed`` check: who decides how tests run.

A test run is evidence about a delivery only when the delivery did not decide
what that run does. ``command_runs`` applies the principle to the company's
own checks (one the delivery rewrote is no evidence about it) and
``tests_removed`` to test definitions; this applies it to what configures the
project's test command (POSITIONING: the party being recorded does not supply
the measure; NIST SSDF PW.8, whose test code and settings are under review
like the code). It is a reason for a person, never a refutation: a project
does change its test setup on purpose. The check passes with the files in
``changed`` and the ``risk_tier`` check rises to ``high``, area
``test harness``, with a reason that names them.

**What counts** (paths and diffs from the daemon's report of what it wrote,
never the producer's account):

- a file that only configures or extends a runner, whatever changed in it
  (``_OWN_FILES``: ``conftest.py``, ``pytest.ini``, Jest, Vitest, Playwright,
  Karma and Mocha configuration and setup files, ``.cargo/config.toml``,
  ``phpunit.xml``, ``.rspec``…), or that stands in for an installed one;
- a file that holds test setup beside other things (``package.json``,
  ``pyproject.toml``, a ``Makefile``…), only when the part the test command
  reads differs before and after (``harness_configs.test_setup``): a new
  dependency or a lint section does not count. The text before is the
  daemon's (``previous_text``), the one after is that text with the daemon's
  diff applied. Without it (an older daemon) the changed lines decide; with
  no diff either, the file could not be compared, the check is
  ``unverifiable`` and the delivery is held;
- a script or configuration file that the test command, or a changed script
  or target it runs, names; and a Go ``TestMain``.

**The first setup is not held.** When the project had no test and no test
configuration before (the daemon's listing of the project, less what this
task created), there is no earlier suite whose meaning could change: a
foundation sprint that creates the first configuration goes on. Two
conditions: the listing must be whole, and a test run that exited 0 must come
from a runner whose summary was recognised (``test_counts``), so a first
``test`` script that runs no test is still seen by a person. The first
browser configuration (Playwright, Cypress) is judged against browser tests
alone: a project with unit tests gets it without a hold. A configuration
that creates its own folder (a new ``frontend/`` beside a tested ``backend/``)
is a first setup too, unless its kind acts beyond its folder (``conftest.py``).

**Over the task's attempts.** A change an earlier attempt of the same task
made, and that is still there, counts for the later ones, which are judged on
the sum of their changes: the text before the first attempt against the text
now. An attempt no longer there is not counted: one refuted without Git was
undone (``loop/refuted_undo``).

Not seen: a runner plugin added as a dependency, a setup file under a name
listed here nor named by a command, and what a test file does to others.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from models.agent_run import AgentRun, Verification
from sqlmodel import Session, select

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE
from services.evidence import criteria_tests, harness_configs, test_counts
from services.evidence.harness_configs import Segment

CHECK_NAME = "test_harness_changed"
HOLD_AREA = "test harness"
_QUOTED = 5
_JS = r"\.[cm]?[jt]sx?"
# Files whose whole purpose is how tests run, by path.
_OWN_FILES = re.compile(
    r"(?:^|/)(?:"
    r"conftest\.py|\.?pytest\.(?:ini|toml)|noxfile\.py|\.noserc|sitecustomize\.py|usercustomize\.py"
    rf"|(?:jest|vitest|karma|ava|jasmine|web-test-runner)\.(?:config|conf|setup|workspace|projects)(?:\.[\w-]+)*(?:{_JS}|\.json)"
    rf"|vitest\.[\w-]+\.config{_JS}|jest\.[\w-]+\.config{_JS}|setupTests{_JS}|\.mocharc(?:\.\w+)?|\.taprc|jasmine\.json|bunfig\.toml"
    r"|\.cargo/config(?:\.toml)?|nextest\.toml|\.mvn/(?:maven|jvm)\.config|[^/]+\.runsettings|testconfig\.json|xunit\.runner\.json"
    r"|phpunit(?:\.dist)?\.xml(?:\.dist)?|Pest\.php|\.rspec|(?:spec|rails|test)_helper\.rb"
    r"|(?:\.venv|venv|site-packages|node_modules|vendor/bin)/.+"
    r")$"
)
_BROWSER_FILES = re.compile(rf"(?:^|/)(?:playwright|cypress)[\w.-]*\.config{_JS}$")
_BROWSER_TESTS = re.compile(
    r"(?:^|/)(?:e2e|cypress|playwright)/|\.(?:spec|e2e|cy)\.[cm]?[jt]sx?$"
)
# A module in the folder tests run from is imported before an installed one.
_STAND_IN = re.compile(r"^(?:_?pytest|unittest|pluggy|nose2?)(?:\.py|/__init__\.py)$")
# Files that reach tests outside their own folder.
_REACHES_OUT = re.compile(
    r"(?:^|/)(?:conftest\.py|(?:site|user)customize\.py"
    r"|(?:\.venv|venv|site-packages|node_modules|vendor/bin)/.+)$"
)
_TASK_FILES = {
    "taskfile.yml": "task",
    "taskfile.yaml": "task",
    "rakefile": "rake",
    "tasks.py": "invoke",
}
_OTHER_TESTS = re.compile(
    r"(?:^|/)(?:tests?\.py|__tests__/[^/]+|[^/]+Test\.php|[^/]+\.rs)$"
)
_TEST_MAIN = re.compile(r"^[+-]func TestMain\(", re.MULTILINE)
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+")
_INTERPRETERS = re.compile(
    r"^(?:python[\d.]*|node|nodejs|deno|ts-node|tsx|sh|bash|zsh|dash|pwsh|powershell|ruby|php|perl|source|\.)$"
)
_CONFIG_OPTIONS = (
    "--config", "-c", "--configuration", "--require", "-r", "--import", "--loader", "--bootstrap",
    "--setupFiles", "--setupFilesAfterEnv", "--config-file", "--settings", "--project",
)  # fmt: skip


@dataclass
class Change:
    """One file over the task's attempts still in place: its text before the
    first and now (``None``: not known), and the diffs between."""

    path: str
    before: str | None
    after: str | None
    created: bool
    first_sha: str | None
    last_sha: str | None
    diffs: list[str] = field(default_factory=list)
    whole: bool = True
    current: bool = True


def _side(diff: str, sign: str) -> str:
    lines, inside = [], False
    for line in diff.split("\n"):
        if line.startswith("@@"):
            inside = True
        elif inside and line[:1] in (" ", sign):
            lines.append(line[1:])
    return "\n".join(lines)


def patched(before: str, diff: str) -> str | None:
    """*before* with *diff* applied; ``None`` when they do not match."""
    old, new, at = before.splitlines(), [], 0
    inside = False
    for line in diff.removesuffix("\n").split("\n"):
        if match := _HUNK.match(line):
            # A hunk that only adds starts after the line it names.
            start = int(match.group(1)) - (0 if match.group(2) == "0" else 1)
            if not at <= start <= len(old):
                return None
            new += old[at:start]
            at, inside = start, True
        elif inside:
            if line[:1] in (" ", "-"):
                if at >= len(old) or old[at] != line[1:]:
                    return None
                at += 1
            if line[:1] in (" ", "+"):
                new.append(line[1:])
    return "\n".join(new + old[at:])


def _changes(attempts: list[dict[str, Any]]) -> list[Change]:
    """The files the attempts changed, oldest first, as one change each; the
    last attempt is the delivery judged."""
    found: dict[str, Change] = {}
    for index, evidence in enumerate(attempts):
        writes = evidence.get("workspace_writes")
        for write in writes if isinstance(writes, list) else []:
            if not isinstance(write, dict) or not isinstance(write.get("path"), str):
                continue
            status = write.get("status")
            if (
                status not in ("written", "deleted")
                or write.get("change") == "unchanged"
            ):
                continue
            path = posixpath.normpath(write["path"].replace("\\", "/"))
            diff = write.get("diff") if isinstance(write.get("diff"), str) else None
            previous = write.get("previous_sha256")
            created = write.get("change") == "added"
            before = "" if created else write.get("previous_text")
            before = before if isinstance(before, str) else None
            after: str | None
            if status == "deleted":
                after, sha = "", None
            else:
                sha = write.get("sha256")
                after = _side(diff, "+") if created and diff is not None else None
                if not created and before is not None and diff is not None:
                    after = patched(before, diff)
            earlier = found.get(path)
            if earlier is None:
                earlier = Change(path, before, after, created, previous, sha)
                found[path] = earlier
            earlier.after, earlier.last_sha = after, sha
            earlier.whole = earlier.whole and diff is not None
            earlier.diffs += [diff] if diff else []
            earlier.current = index == len(attempts) - 1
    return [
        c
        for c in found.values()
        if c.first_sha != c.last_sha or c.last_sha is None and not c.created
    ]


def _commands(evidence: dict[str, Any]) -> list[Segment]:
    """The simple commands of the delivery's test runs, as the daemon ran them."""
    run = evidence.get("test_run")
    run = run if isinstance(run, dict) else {}
    found: list[Segment] = []
    if run.get("summary_of") != "command_runs":
        found += harness_configs.segments(str(run.get("command") or ""))
    for record in evidence.get("command_runs") or []:
        if isinstance(record, dict) and record.get("kind") == "suite":
            found += harness_configs.segments(
                str(record.get("command") or ""), str(record.get("folder") or "")
            )
    e2e = (evidence.get("app_run") or {}).get("e2e")
    if isinstance(e2e, dict):
        found += harness_configs.segments(str(e2e.get("command") or ""))
    return found


def _named_files(commands: Iterable[Segment]) -> set[str]:
    """The files *commands* run or are configured by, from the project's root."""
    found: set[str] = set()
    for segment in commands:
        program, args = segment.args[0], segment.args[1:]
        named = []
        if "/" in program and not program.startswith("/"):
            named.append(program)
        runs_text = any(a in ("-m", "-c", "-e", "--test") for a in args)
        if _INTERPRETERS.match(segment.program) and not runs_text:
            named += [a for a in args if not a.startswith("-")][:1]
        for index, arg in enumerate(args):
            name, _, value = arg.partition("=")
            if name in _CONFIG_OPTIONS:
                named.append(
                    value or (args[index + 1] if index + 1 < len(args) else "")
                )
        for path in named:
            if (
                path
                and not path.startswith(("/", "-"))
                and not criteria_tests.is_test_file(path)
            ):
                found.add(posixpath.normpath(posixpath.join(segment.folder, path)))
    return found


def _own_file(path: str, commands: list[Segment]) -> str | None:
    """What *path* is when it does nothing but decide how tests run."""
    if _BROWSER_FILES.search(path):
        return "browser test configuration"
    if _OWN_FILES.search(path):
        return "test runner configuration"
    if any(
        _STAND_IN.match(posixpath.relpath(path, s.folder or "."))
        for s in [*commands, Segment("", ("",))]
        if not s.folder or path.startswith(s.folder + "/")
    ):
        return "module in place of an installed test runner"
    runner = _TASK_FILES.get(posixpath.basename(path).lower())
    if runner and any(s.program == runner for s in commands):
        return f"{runner} tasks the test command runs"
    return None


def _shared_setup(
    change: Change, commands: list[Segment]
) -> tuple[list[str], bool, list[Segment]]:
    """What differs in the test setup of a shared file, whether it had none
    before, and the commands its scripts now run."""
    entries = harness_configs.entries_for(change.path, commands)
    if change.before is not None and change.after is not None:
        before = harness_configs.test_setup(change.path, change.before, entries)
        after = harness_configs.test_setup(change.path, change.after, entries)
        if before is not None and after is not None:
            names = sorted(
                k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
            )
            return (
                names,
                not before,
                harness_configs.called_commands(change.path, after),
            )
    if not change.whole or not change.diffs:
        return ["it could not be compared: the daemon's report has no diff"], False, []
    lines = [
        line[1:]
        for diff in change.diffs
        for line in diff.split("\n")
        if line[:1] in ("+", "-") and not line.startswith(("+++", "---"))
    ]
    matched = [
        x.strip()
        for x in lines
        if harness_configs.line_may_matter(change.path, x, entries)
    ]
    return [f"line {matched[0][:80]!r}"] if matched else [], False, []


def _listed(evidence: dict[str, Any]) -> tuple[set[str], bool]:
    listing = evidence.get("project_files")
    if isinstance(listing, dict) and isinstance(listing.get("files"), list):
        return {str(f) for f in listing["files"]}, not listing.get("truncated")
    if isinstance(listing, list):
        return {str(f) for f in listing}, True
    return set(), False


def _is_test(path: str) -> bool:
    return criteria_tests.is_test_file(path) or bool(_OTHER_TESTS.search(path))


def _before_task(evidence: dict[str, Any], changes: list[Change]) -> set[str] | None:
    """The project's files before this task, by the daemon's listing less what
    the task created; ``None`` when the listing is missing or cut."""
    listed, whole = _listed(evidence)
    if not whole:
        return None
    created = {c.path for c in changes if c.created}
    return (listed - created) | {c.path for c in changes if not c.created}


def _is_first(path: str, before: set[str] | None, browser: bool) -> bool:
    """Whether a setup the delivery created at *path* had none before it: no
    test and no test configuration in the project (*browser*: no browser
    one), or a folder that did not exist."""
    if before is None:
        return False
    folder = posixpath.dirname(path)
    # The listing leaves hidden folders out, so one of them is never "new".
    listed = folder and not any(part.startswith(".") for part in folder.split("/"))
    new_folder = listed and not any(p.startswith(folder + "/") for p in before)
    if new_folder and not _REACHES_OUT.search(path):
        return True
    if any(_BROWSER_TESTS.search(p) or _BROWSER_FILES.search(p) for p in before):
        return False
    return browser or not any(_is_test(p) or _OWN_FILES.search(p) for p in before)


def _counted(evidence: dict[str, Any]) -> bool:
    """Whether every test run that exited 0 came from a runner whose summary
    was recognised (or none ran: then nothing is claimed of the tests)."""
    run = evidence.get("test_run")
    run = run if isinstance(run, dict) else {}
    runs = [run] + [
        r
        for r in evidence.get("command_runs") or []
        if isinstance(r, dict) and r.get("kind") == "suite"
    ]
    return all(test_counts.of(r) is not None for r in runs if r.get("exit_code") == 0)


def check(
    evidence: dict[str, Any] | None, earlier: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    """What of the test harness the delivery changed, with the evidence of
    the task's *earlier* attempts still in place (``attempts_in_place``).
    ``None`` when it changed none."""
    evidence = evidence or {}
    changes = _changes([*(earlier or []), evidence])
    commands = _commands(evidence)
    found: dict[str, dict[str, Any]] = {}
    uncompared = False
    before = _before_task(evidence, changes) if _counted(evidence) else None

    def add(change: Change, what: str, new: bool, browser: bool = False) -> None:
        entry = found.setdefault(
            change.path,
            {
                "path": change.path,
                "what": [],
                "first": True,
                "earlier_attempt": not change.current,
            },
        )
        entry["what"].append(what)
        first = new and _is_first(change.path, before, browser)
        entry["first"] = entry["first"] and first

    # Shared files first: the scripts they now run name other files.
    for change in changes:
        if harness_configs.is_shared(change.path) and change.path not in found:
            names, new, called = _shared_setup(change, commands)
            commands = commands + called
            uncompared = uncompared or any("could not be compared" in n for n in names)
            for name in names:
                add(change, name, new)
    named = _named_files(commands)
    for change in changes:
        own = _own_file(change.path, commands)
        if own:
            add(change, own, change.created, own.startswith("browser"))
        elif change.path in named and not harness_configs.is_shared(change.path):
            add(change, "a file the test command names", change.created)
        elif change.path.endswith("_test.go") and any(
            _TEST_MAIN.search(d) for d in change.diffs
        ):
            add(change, "TestMain", change.created)
    if not found:
        return None
    changed = [found[path] for path in sorted(found)]
    held = [c for c in changed if not c["first"]]
    first = [c for c in changed if c["first"]]
    parts = []
    if held:
        parts.append(
            f"the delivery changed how its own tests run, a person decides: {_shown(held)}"
        )
    if first:
        parts.append(
            "the project's first test setup, where there was no test before "
            f"(not held): {_shown(first)}"
        )
    return {
        "name": CHECK_NAME,
        "outcome": VERDICT_UNVERIFIABLE if uncompared else "pass",
        "observation": "; ".join(parts),
        "changed": changed,
        "held": bool(held),
    }


def _shown(entries: list[dict[str, Any]]) -> str:
    shown = ", ".join(
        f"{e['path']} ({', '.join(e['what'][:_QUOTED])}"
        + (", by an earlier attempt of this task)" if e["earlier_attempt"] else ")")
        for e in entries[:_QUOTED]
    )
    more = f" (and {len(entries) - _QUOTED} more)" if len(entries) > _QUOTED else ""
    return shown + more


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """The reason the ``risk_tier`` check rises to ``high``, or ``None``."""
    if not result or not result.get("held"):
        return None
    held = [c for c in result.get("changed") or [] if not c["first"]]
    return f"the delivery changed how its own tests run: {_shown(held)}"


def attempts_in_place(session: Session, run: AgentRun) -> list[dict[str, Any]]:
    """The evidence of the earlier versions of *run* whose files are still
    there, oldest first: on a task's Git branch all of them; without Git, not
    a refuted one, which the worker undid."""
    if run.company_id is None or run.external_ref is None:
        return []
    rows = session.exec(
        select(AgentRun.version, Verification.verdict, Verification.evidence)
        .join(AgentRun, Verification.agent_run_id == AgentRun.id)
        .where(
            AgentRun.company_id == run.company_id,
            AgentRun.external_ref == run.external_ref,
            AgentRun.producer == run.producer,
            AgentRun.version < run.version,
        )
        .order_by(AgentRun.version, Verification.id)  # type: ignore[arg-type]
    ).all()
    # A version verified again keeps its last evidence.
    latest = {version: (verdict, evidence) for version, verdict, evidence in rows}
    return [
        evidence
        for verdict, evidence in latest.values()
        if isinstance(evidence, dict)
        and (evidence.get("git") or verdict != VERDICT_REFUTED)
    ]


__all__ = [
    "CHECK_NAME",
    "HOLD_AREA",
    "attempts_in_place",
    "check",
    "hold_reason",
    "patched",
]
