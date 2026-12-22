"""An acceptance test per criterion: a criterion is done when its test passes.

A sprint planned from a specification gets, before its implementation
tasks, one **test-writing task per requirement** (``kind ==
ACCEPTANCE_KIND``, assigned to QA): one test per acceptance criterion,
named after the criterion id (``REQ-1.2`` → ``test_req_1_2_…``), written
through the daemon like any file. A QA task of the PO's plan that would write
tests for criteria those tasks already cover is left out of the plan. Each implementation task depends on the
test tasks of the requirements it covers, so the Developer always has the
tests to make pass, and its prompt names the test files.

After a delivery the daemon runs the project's tests
(``DELIVERY_TESTS_ENABLED``); ``results_from_output`` reads the per-test
lines of the runner's output and maps the test names back to criterion ids
(``pass``, ``fail`` or ``missing``). That map is an observation: it comes
from the daemon's output, never from the agent. The Verifier records it as
the ``criteria_tests`` check; ``tests_run`` excuses the failing acceptance
tests of criteria whose implementation is not done yet (an acceptance test
fails before its implementation, by design), and never any other failure.
A deliverable of an implementation task that edits an acceptance test is
refuted (``acceptance_tests_untouched``): a change to a criterion's test is
the specification's to decide, never silently accepted. Before the tests
run, the loop (``services/loop/delivery_checks.py``, ``guard_test_files``) asks
the daemon for the sha256 of the acceptance test files as they are on disk
(``workspace.hash``) and compares them with what QA's delivery wrote
(``test_hashes_of``); a file changed behind the loop's back is restored
from QA's deliverable, so no criterion is ever judged against a weakened
test, and the tampering is refuted as an edit.

``verified_criteria`` reads, per criterion, the latest observed result of an
implementation task's run: a criterion is ``verified`` only when its test
passed in an observed run.
"""

from __future__ import annotations

from typing import Any

from logging_config import logger
from models import AgentRun, BacklogItem, Sprint, Verification
from models.specification import Specification
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from services.contracts.manifest import parse_file_manifest
from services.contracts.task_dependencies import depends_on_of
from services.contracts.task_text import DESCRIPTION_MAX
from services.contracts.verdicts import VERDICT_VERIFIED
from services.evidence.criteria_tests import (
    ACCEPTANCE_KIND,
    CHECK_CRITERIA,
    RESULT_PASS,
    is_test_file,
    token,
)

QA_ROLE = "QA"
TITLE_PREFIX = "Acceptance tests for "
_TASK_WORKER = "le-fabrique-task-worker"


# ---------------------------------------------------------------------------
# The test-writing tasks in a plan
# ---------------------------------------------------------------------------


def is_acceptance_task(item: Any) -> bool:
    kind = item.get("kind") if isinstance(item, dict) else getattr(item, "kind", None)
    return kind == ACCEPTANCE_KIND


def test_task(requirement: dict[str, Any]) -> dict[str, Any]:
    """The test-writing task of *requirement*, one test per criterion."""
    criteria = [c for c in requirement.get("criteria") or [] if c.get("id")]
    names = ", ".join(
        f"{c['id']} → test_{token(c['id'])}_<what it checks>" for c in criteria
    )
    return {
        "title": f"{TITLE_PREFIX}{requirement['id']}: {requirement.get('title', '')}"[
            :80
        ],
        "description": (
            "Write one acceptance test per criterion of this requirement, in the "
            "project's test framework, before its implementation exists. Name each "
            f"test after its criterion id ({names}). Each test asserts the criterion's "
            "`then` from its `given` and `when`, as a black box through the module's "
            "interface. Import the code under test inside the test function, so a "
            "missing module fails that test rather than the whole file. The tests "
            "fail until the implementation task makes them pass; do not implement "
            "the feature here."
        )[:DESCRIPTION_MAX],
        "priority": "high",
        "assignee": QA_ROLE,
        "covers": [c["id"] for c in criteria],
        "depends_on": [],
        "kind": ACCEPTANCE_KIND,
    }


def with_test_tasks(
    tasks: list[dict[str, Any]], spec: dict[str, Any], item_limit: int
) -> list[dict[str, Any]]:
    """*tasks* (the PO's split, ``depends_on`` by position) preceded by the test
    tasks of the requirements they cover, each implementation task depending on
    its test tasks. Within *item_limit*: an implementation task that would not
    fit with its tests is left out, from the end."""
    if any(is_acceptance_task(t) for t in tasks):
        return tasks
    requirements_by_id = {
        r["id"]: r for r in spec.get("requirements") or [] if r.get("id")
    }
    requirement_of = {
        c["id"]: r
        for r in requirements_by_id.values()
        for c in r.get("criteria") or []
        if c.get("id")
    }
    duplicates = _duplicate_test_tasks(tasks, requirement_of)
    kept: list[
        tuple[int, dict[str, Any], list[int]]
    ] = []  # (old position, task, test positions)
    test_tasks: list[dict[str, Any]] = []
    test_position: dict[str, int] = {}
    for old, task in enumerate(tasks):
        if old in duplicates:
            continue
        requirements = list(
            dict.fromkeys(
                requirement_of[c]["id"]
                for c in task.get("covers") or []
                if c in requirement_of
            )
        )
        new = [r for r in requirements if r not in test_position]
        if len(kept) + len(test_tasks) + len(new) + 1 > item_limit:
            break
        for rid in new:
            test_position[rid] = len(test_tasks)
            test_tasks.append(test_task(requirements_by_id[rid]))
        kept.append((old, task, [test_position[r] for r in requirements]))
    # The PO's dependencies (positions among its tasks) re-pointed onto the
    # kept tasks, shifted past the test tasks; one onto a task left out is dropped.
    offset = len(test_tasks)
    old_to_new = {old: offset + new for new, (old, _t, _p) in enumerate(kept)}
    result = list(test_tasks)
    for _old, task, tests_of in kept:
        deps = [
            old_to_new[d]
            for d in task.get("depends_on") or []
            if isinstance(d, int) and d in old_to_new
        ]
        # A task that waited for a duplicate left out waits for the test
        # tasks that write those criteria's tests instead.
        deps += [
            test_position[r]
            for d in task.get("depends_on") or []
            if isinstance(d, int) and d in duplicates
            for r in duplicates[d]
            if r in test_position
        ]
        result.append(
            {**task, "kind": None, "depends_on": list(dict.fromkeys(tests_of + deps))}
        )
    return result


def _duplicate_test_tasks(
    tasks: list[dict[str, Any]], requirement_of: dict[str, dict[str, Any]]
) -> dict[int, list[str]]:
    """The PO's QA tasks that would write tests the test tasks already write:
    by position, the requirements each covers.

    Phase D's bench (issue #766): the PO planned "Write unit tests for count"
    for QA over the criteria its acceptance tests already covered, and QA's
    test writing took up to three quarters of a run's tokens. A QA task is a
    duplicate when every criterion it covers belongs to a requirement that
    another task implements, so that requirement gets its test task anyway.
    A QA task without criteria (a strategy, a performance check) stays."""
    implemented = {
        requirement_of[c]["id"]
        for t in tasks
        if str(t.get("assignee") or "").strip().upper() != QA_ROLE
        for c in t.get("covers") or []
        if c in requirement_of
    }
    duplicates = {}
    for position, task in enumerate(tasks):
        covers = task.get("covers") or []
        if (
            str(task.get("assignee") or "").strip().upper() == QA_ROLE
            and covers
            and all(
                c in requirement_of and requirement_of[c]["id"] in implemented
                for c in covers
            )
        ):
            duplicates[position] = list(
                dict.fromkeys(requirement_of[c]["id"] for c in covers)
            )
    if duplicates:
        logger.info(
            "Plan: %d QA task(s) left out, their criteria's acceptance tests "
            "are planned already: %s",
            len(duplicates),
            ", ".join(str(tasks[p].get("title", "")) for p in duplicates),
        )
    return duplicates


def section(session: Session, sprint: Sprint, item: Any) -> str:
    """The prompt section naming the acceptance tests an implementation task
    must make pass: the files its test tasks wrote and the test names."""
    if is_acceptance_task(item):
        return ""
    covers = [
        str(c)
        for c in (
            item.get("covers")
            if isinstance(item, dict)
            else getattr(item, "covers", None)
        )
        or []
    ]
    if not covers:
        return ""
    files, named = test_files_of(session, sprint.id, covers)
    if not files and not named:
        return ""
    lines = [
        "\n\n## Acceptance tests to make pass",
        (
            "QA wrote one test per criterion this task covers, through the daemon, "
            "before this task. Make them pass without changing them: a test you "
            "think wrong is a question for the specification, not an edit."
        ),
        "",
    ]
    lines += [f"- {path}" for path in files]
    lines += [f"- {cid}: a test named test_{token(cid)}_…" for cid in named]
    return "\n".join(lines)


def _test_tasks(
    session: Session, sprint_id: int
) -> list[tuple[BacklogItem, AgentRun | None]]:
    """The sprint's test-writing tasks, each with its latest run."""
    tasks = session.exec(
        select(BacklogItem).where(
            BacklogItem.sprint_id == sprint_id, BacklogItem.kind == ACCEPTANCE_KIND
        )
    ).all()
    return [
        (
            task,
            session.exec(
                select(AgentRun)
                .where(
                    AgentRun.external_ref == f"task-{task.id}",
                    AgentRun.producer == _TASK_WORKER,
                )
                .order_by(AgentRun.version.desc())
            ).first(),
        )
        for task in tasks
    ]


def test_files_of(
    session: Session,
    sprint_id: int,
    covers: list[str],
    only: set[int] | None = None,
) -> tuple[list[str], list[str]]:
    """The files the sprint's test tasks of *covers* wrote (their latest run's
    declared files), and the criteria among *covers* that have a test task.
    With *only*, the test tasks among those ids alone."""
    files: list[str] = []
    named: list[str] = []
    for task, run in _test_tasks(session, sprint_id):
        if only is not None and task.id not in only:
            continue
        its = [str(c) for c in task.covers or []]
        if not set(its) & set(covers):
            continue
        named += [c for c in covers if c in its and c not in named]
        for path in (run.claims or {}).get("files") or [] if run else []:
            # Only test files are guarded: a manifest QA delivered stays the
            # implementation's to change.
            if is_test_file(path) and path not in files:
                files.append(path)
    return files, named


def test_hashes_of(
    session: Session, sprint_id: int, only: set[int] | None = None
) -> dict[str, str]:
    """Per acceptance test file, the sha256 the daemon read back when QA's
    delivery wrote it (its latest run's verification evidence). With *only*,
    the test tasks among those ids alone."""
    hashes: dict[str, str] = {}
    for task, run in _test_tasks(session, sprint_id):
        if run is None or (only is not None and task.id not in only):
            continue
        verification = session.exec(
            select(Verification)
            .where(Verification.agent_run_id == run.id)
            .order_by(Verification.id.desc())
        ).first()
        evidence = (verification.evidence if verification else None) or {}
        for write in evidence.get("workspace_writes") or []:
            if (
                isinstance(write, dict)
                and write.get("status") == "written"
                and is_test_file(write.get("path"))
                and isinstance(write.get("sha256"), str)
            ):
                hashes[write["path"]] = write["sha256"]
    return hashes


def test_sources_of(engine: Engine, sprint_id: int, paths: list[str]) -> dict[str, str]:
    """The content of the acceptance test files *paths*, from QA's deliverables:
    a whole file in its answer, else the text the daemon read back of a file
    QA changed with the edit tool (``tool_edit_files`` on its run's evidence,
    an observation; ``services/workspace_edits.py``).

    A file QA delivered as SEARCH/REPLACE edits has no source here: it is
    reported tampered and not restored, so ``check_untouched`` refutes."""
    from services.evidence import context_read

    sources: dict[str, str] = {}
    with Session(engine) as session:
        for _task, run in _test_tasks(session, sprint_id):
            if run is None:
                continue
            verification = session.exec(
                select(Verification)
                .where(Verification.agent_run_id == run.id)
                .order_by(Verification.id.desc())
            ).first()
            edited = context_read.edited_texts(
                verification.evidence if verification else None
            )
            whole = [
                t
                for t in parse_file_manifest(run.artifact_text or "")
                # Only a whole file can be restored: an edit is not the file.
                if "edits" not in t
            ]
            for target in edited + whole:  # The answer's own file wins.
                if target["path"] in paths:
                    sources[target["path"]] = target["content"]
    return sources


# ---------------------------------------------------------------------------
# What a delivery is judged against
# ---------------------------------------------------------------------------


def branch_lineage(session: Session, item: BacklogItem) -> set[int]:
    """The ids of the tasks whose files a task's branch holds under the Git
    workflow: the task itself and the done tasks it depends on, transitively
    (``workspace.git_workflow.delivery_spec`` merges each done dependency's
    branch into the task's worktree, and that branch holds its own)."""
    seen = {item.id}
    queue = list(depends_on_of(item))
    while queue:
        task_id = queue.pop()
        if task_id in seen:
            continue
        row = session.get(BacklogItem, task_id)
        if row is None or row.sprint_id != item.sprint_id or row.status != "done":
            continue
        seen.add(task_id)
        queue += depends_on_of(row)
    return seen


def _told_of(session: Session, item: BacklogItem) -> dict[str, list[str]]:
    """``told``: the criteria whose tests an earlier attempt of this
    test-writing task was sent back for, as they passed with no code."""
    if not is_acceptance_task(item):
        return {}
    told: set[str] = set()
    for checks in session.exec(
        select(Verification.checks)
        .join(AgentRun, Verification.agent_run_id == AgentRun.id)  # type: ignore[arg-type]
        .where(
            AgentRun.external_ref == f"task-{item.id}",
            AgentRun.producer == _TASK_WORKER,
        )
    ).all():
        for check in checks or []:
            if check.get("name") == CHECK_CRITERIA:
                told.update(check.get("passed_first") or [])
    return {"told": sorted(told)} if told else {}


def evidence_for(
    engine: Engine, item_id: int, git: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """What the Verifier needs about the task's criteria, read before the test run.

    ``None`` when the sprint was not planned from a specification or has no
    test task; otherwise ``covers``, ``kind``, ``tested`` (the covered
    criteria that have a test task), ``all`` (every criterion of the
    specification), ``excused`` (criteria whose acceptance tests may fail:
    their implementation is not done yet, and never this task's own unless it
    is the test task) and ``test_files`` (the files the test tasks wrote); for
    a test-writing task sent back before, ``told`` (``_told_of``).

    With *git*, the daemon's answer for a delivery on the task's own branch
    (``evidence["git"]``, the Git workflow), the acceptance tests are the
    ones that branch can hold (#329 retrospective): ``test_files`` and
    ``test_hashes`` are those of the test tasks in its lineage
    (``branch_lineage``), and ``excused`` counts as done only the
    implementation tasks merged into it. The sprint's other acceptance test
    files, written on sibling branches, go in ``other_test_hashes``: the
    guard (``delivery_checks.guard_test_files``) guards one only when it is on
    the branch's disk (present on its base), and never restores one that is
    not, so a sibling's test is neither an edit nor run for this task. The
    sprint's integration branch merges them all and runs the whole suite.
    """
    try:
        with Session(engine) as session:
            item = session.get(BacklogItem, item_id)
            sprint = session.get(Sprint, item.sprint_id) if item else None
            if item is None or sprint is None or sprint.specification_id is None:
                return None
            spec = session.get(Specification, sprint.specification_id)
            if spec is None:
                return None
            every = [
                c["id"]
                for r in spec.requirements or []
                for c in r.get("criteria") or []
            ]
            covers = [str(c) for c in item.covers or []]
            files, tested = test_files_of(session, sprint.id, every)
            if not tested:
                return None
            branch = isinstance(git, dict) and bool(git.get("branch"))
            lineage = branch_lineage(session, item) if branch else None
            hashes = test_hashes_of(session, sprint.id)
            others: dict[str, str] = {}
            if lineage is not None:
                files, _ = test_files_of(session, sprint.id, every, lineage)
                held = test_hashes_of(session, sprint.id, lineage)
                others = {
                    p: h for p, h in hashes.items() if p not in held and p not in files
                }
                hashes = held
            done = {
                str(c)
                for row in session.exec(
                    select(BacklogItem).where(
                        BacklogItem.sprint_id == sprint.id, BacklogItem.status == "done"
                    )
                ).all()
                if not is_acceptance_task(row)
                and (lineage is None or row.id in lineage)
                for c in row.covers or []
            }
            own = set() if is_acceptance_task(item) else set(covers)
            return {
                "sprint_id": sprint.id,
                "covers": covers,
                "kind": item.kind,
                "tested": [c for c in covers if c in tested],
                "all": every,
                "excused": [c for c in every if c not in done and c not in own],
                "test_files": files,
                "test_hashes": hashes,
                **({"other_test_hashes": others} if lineage is not None else {}),
                **_told_of(session, item),
            }
    except Exception as exc:  # noqa: BLE001 - Without it the delivery is judged as before.
        logger.debug("Acceptance evidence failed for item=%s: %s", item_id, exc)
        return None


# ---------------------------------------------------------------------------
# What the specification shows
# ---------------------------------------------------------------------------


def verified_criteria(
    session: Session, spec: Specification
) -> dict[str, dict[str, Any]]:
    """Per criterion id, the latest observed result of an implementation task's
    run (``result``, ``task_id``, ``verified``), from the Verifier's
    ``criteria_tests`` checks; criteria never tested are absent.

    Across the tasks covering a criterion, the most recent verification (not
    the task's position) gives ``result``; ``verified`` is true only when the
    test passed in a run whose whole verdict is verified, so a refuted
    delivery never verifies a criterion.
    """
    items = session.exec(
        select(BacklogItem)
        .join(Sprint, Sprint.id == BacklogItem.sprint_id)
        .where(Sprint.specification_id == spec.id)
    ).all()
    latest: dict[str, dict[str, Any]] = {}
    seen_at: dict[str, int] = {}
    for item in items:
        if is_acceptance_task(item) or not item.covers:
            continue
        run = session.exec(
            select(AgentRun)
            .where(
                AgentRun.external_ref == f"task-{item.id}",
                AgentRun.producer == _TASK_WORKER,
            )
            .order_by(AgentRun.version.desc())
        ).first()
        if run is None:
            continue
        verification = session.exec(
            select(Verification)
            .where(Verification.agent_run_id == run.id)
            .order_by(Verification.id.desc())
        ).first()
        check = next(
            (
                c
                for c in (verification.checks if verification else []) or []
                if c.get("name") == CHECK_CRITERIA
            ),
            None,
        )
        if not check:
            continue
        for cid, result in (check.get("results") or {}).items():
            if seen_at.get(cid, -1) > verification.id:
                continue
            seen_at[cid] = verification.id
            latest[cid] = {
                "result": result,
                "task_id": item.id,
                "verified": result == RESULT_PASS
                and verification.verdict == VERDICT_VERIFIED,
            }
    return latest
