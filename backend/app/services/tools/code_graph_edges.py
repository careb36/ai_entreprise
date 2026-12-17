"""The code graph's edges from records (issue #438, fourth slice).

The parse gives ``defines`` and ``references`` (``code_graph_store``). The
other edges of the graph come from records the factory already keeps, and
each is stored with its ``source`` and the record it was copied from
(``source_ref``), so an edge one source claims and one another observed are
never the same row or the same field (``models/code_graph.EDGE_SOURCES``
names which sources are claims and which observations):

- ``architecture`` (claims a person approved): ``implements``, a module to
  each requirement it covers and to its path; ``depends_on``, a module to
  the modules it names.
- ``plan`` (claims of the sprint plan, the PO's or a person's): ``implements``,
  a task to each criterion it covers; ``depends_on``, a task to each task it
  waits for (``BacklogItem.depends_on``, what dispatch reads).
- ``task_relations`` (claims a person or a deterministic rule confirmed):
  ``depends_on``, a task to the task a confirmed ``blocked_by`` names, across
  sprints too. Who confirmed it is kept as ``person`` or the rule's name,
  never a person's address.
- ``workspace`` (observations): ``touched``, a run to each file its latest
  daemon report says it wrote, with the sha256 the daemon read back.
- ``verification`` (observations): ``verified`` and ``refuted``, a file to
  each run whose latest verdict is that one and whose daemon report wrote
  the file, with that report's sha256, so a reader can tell whether the
  verdict was about the content stored now. An ``unverifiable`` run gives
  no verdict edge: nothing was observed either way.

``record_edges`` replaces each source's edges for a folder with what its
records say now (the task worker calls it after each background sync,
``code_graph.persist``). ``around`` reads the edges that start or end at
given refs, each labelled ``claim`` or ``observation`` by its source. The
edges are context for a reader, never a verdict: the Verifier reads none of
them, and a verdict edge copies the Verifier's record, it does not make one.
"""

from __future__ import annotations

from typing import Any

from models import BacklogItem, Sprint, TaskRelation
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from models.code_graph import EDGE_SOURCES
from sqlmodel import Session, col, select

from services.contracts.task_dependencies import depends_on_of
from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_VERIFIED
from services.evidence import touched
from services.tools.code_graph_store import normalize

# The latest tasks and confirmed relations of a company read per recording.
MAX_TASKS = 1000
MAX_RELATIONS = 1000
# The verdicts that give an edge; ``unverifiable`` observed nothing either way.
VERDICT_KINDS = (VERDICT_VERIFIED, VERDICT_REFUTED)
_BLOCKED_BY = "blocked_by"
_CONFIRMED = "confirmed"
_RULE = "rule:"
_TASK_REF = "task-"


def _edge(
    kind: str, frm: str, to: str, source_ref: str, detail: dict[str, Any] | None
) -> dict[str, Any]:
    return {
        "kind": kind,
        "from_ref": frm,
        "to_ref": to,
        "source_ref": source_ref,
        "detail": detail,
    }


def architecture_edges(
    arch: dict[str, Any] | None, architecture_id: Any
) -> list[dict[str, Any]]:
    """``implements`` (a module to each requirement it covers and to its
    path) and ``depends_on`` (a module to the modules it names), as the
    approved architecture states them: claims, with their source."""
    modules = [m for m in (arch or {}).get("modules") or [] if isinstance(m, dict)]
    ids: dict[str, str] = {}
    for module in modules:
        key = str(module.get("id") or module.get("name") or "").strip()
        for alias in (module.get("id"), module.get("name")):
            if isinstance(alias, str) and alias.strip() and key:
                ids.setdefault(alias.strip(), key)
    ref = f"architecture:{architecture_id}"
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add(kind: str, frm: str, to: str) -> None:
        edges.setdefault((kind, frm, to), _edge(kind, frm, to, ref, None))

    for module in modules:
        key = str(module.get("id") or module.get("name") or "").strip()
        if not key:
            continue
        for req in module.get("covers") or []:
            if isinstance(req, str) and req.strip():
                add("implements", f"module:{key}", f"requirement:{req.strip()}")
        path = normalize(module.get("path"))
        if path:
            add("implements", f"module:{key}", f"file:{path}")
        for dep in module.get("depends_on") or []:
            if isinstance(dep, str) and dep.strip():
                target = ids.get(dep.strip(), dep.strip())
                if target != key:
                    add("depends_on", f"module:{key}", f"module:{target}")
    return list(edges.values())


def plan_edges(items: list[Any]) -> list[dict[str, Any]]:
    """``implements`` (a task to each criterion it covers) and ``depends_on``
    (a task to each task it waits for), as the sprint plan states them:
    claims, each copied from its task (``source_ref`` ``task:<id>``)."""
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in items:
        if item.id is None:
            continue
        frm, ref = f"task:{item.id}", f"task:{item.id}"
        covers = item.covers if isinstance(item.covers, list) else []
        for criterion in covers:
            if isinstance(criterion, str) and criterion.strip():
                to = f"requirement:{criterion.strip()}"
                edges.setdefault(
                    ("implements", frm, to), _edge("implements", frm, to, ref, None)
                )
        for dep in depends_on_of(item):
            if dep != item.id:
                to = f"task:{dep}"
                edges.setdefault(
                    ("depends_on", frm, to), _edge("depends_on", frm, to, ref, None)
                )
    return list(edges.values())


def relation_edges(relations: list[Any]) -> list[dict[str, Any]]:
    """``depends_on``, a task to the task each confirmed ``blocked_by`` names:
    claims a person or a rule confirmed. ``detail.confirmed_by`` is
    ``person`` or the rule (``rule:carry_over``), never an address."""
    edges: list[dict[str, Any]] = []
    for rel in relations:
        if rel.kind != _BLOCKED_BY or rel.state != _CONFIRMED:
            continue
        if rel.task_id == rel.related_task_id:
            continue
        by = rel.confirmed_by or ""
        edges.append(
            _edge(
                "depends_on",
                f"task:{rel.task_id}",
                f"task:{rel.related_task_id}",
                f"task_relation:{rel.id}",
                {"confirmed_by": by if by.startswith(_RULE) else "person"},
            )
        )
    return edges


def _write_detail(write: dict[str, Any]) -> dict[str, Any]:
    return {
        "sha256": write.get("sha256"),
        "backlog_item_id": write.get("backlog_item_id"),
    }


def touched_edges(writes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``touched``: a run to each file its latest daemon report says it wrote,
    whatever the verdict, with the sha256 the daemon read back: observations."""
    edges: dict[tuple[str, str], dict[str, Any]] = {}
    for write in writes:
        path = normalize(write.get("path"))
        if not path or path.endswith("/") or write.get("run_id") is None:
            continue
        run = f"run:{write['run_id']}"
        edges.setdefault(
            (run, path),
            _edge(
                "touched",
                run,
                f"file:{path}",
                f"verification:{write.get('verification_id')}",
                _write_detail(write),
            ),
        )
    return list(edges.values())


def verdict_edges(writes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``verified`` / ``refuted``: a file to each run whose latest verdict is
    that one and whose daemon report wrote it, with the sha256 that report
    holds: observations, copied from the Verifier's records. A write without
    a ``verdict`` key is taken as verified (``touched.verified_writes``)."""
    edges: dict[tuple[str, str], dict[str, Any]] = {}
    for write in writes:
        kind = write.get("verdict", VERDICT_VERIFIED)
        path = normalize(write.get("path"))
        if kind not in VERDICT_KINDS or not path or write.get("run_id") is None:
            continue
        edges.setdefault(
            (path, str(write["run_id"])),
            _edge(
                kind,
                f"file:{path}",
                f"run:{write['run_id']}",
                f"verification:{write.get('verification_id')}",
                _write_detail(write),
            ),
        )
    return list(edges.values())


def recorded_writes(session: Session, company_id: int) -> list[dict[str, Any]]:
    """The writes of the company's latest task-worker runs, as each run's
    latest daemon report observed them, with the run's latest recorded
    verdict: ``{run_id, verification_id, backlog_item_id, verdict, path,
    sha256}``, newest run first.

    The same records and bounds as the evidence context's readers
    (``touched.verified_writes``: the latest ``touched.SCAN_RUNS`` task-worker
    runs, a ``task-`` reference, the ``written`` entries of
    ``workspace_writes``), for every verdict rather than ``verified`` only.
    The sha256 is the daemon's and the verdict the Verifier's, copied."""
    runs = [
        run
        for run in session.exec(
            select(AgentRun)
            .where(
                AgentRun.company_id == company_id,
                AgentRun.producer == TASK_WORKER_PRODUCER,
            )
            .order_by(col(AgentRun.id).desc())
            .limit(touched.SCAN_RUNS)
        ).all()
        if (run.external_ref or "").startswith(_TASK_REF)
    ]
    if not runs:
        return []
    rows = session.exec(
        select(Verification)
        .where(col(Verification.agent_run_id).in_([run.id for run in runs]))
        .order_by(col(Verification.id).desc())
    ).all()
    verdicts: dict[int, str] = {}
    reports: dict[int, Verification] = {}
    for row in rows:
        verdicts.setdefault(row.agent_run_id, row.verdict)
        if isinstance((row.evidence or {}).get("workspace_writes"), list):
            reports.setdefault(row.agent_run_id, row)
    out: list[dict[str, Any]] = []
    for run in runs:
        report = reports.get(run.id)
        if report is None:
            continue
        for write in (report.evidence or {}).get("workspace_writes") or []:
            if not (
                isinstance(write, dict)
                and write.get("status") == "written"
                and isinstance(write.get("path"), str)
            ):
                continue
            out.append(
                {
                    "run_id": run.id,
                    "verification_id": report.id,
                    "backlog_item_id": (run.subject or {}).get("backlog_item_id"),
                    "verdict": verdicts.get(run.id),
                    "path": write["path"],
                    "sha256": str(write.get("sha256") or "").lower() or None,
                }
            )
    return out


def company_tasks(session: Session, company_id: int) -> list[Any]:
    """The company's latest ``MAX_TASKS`` tasks, newest first."""
    return list(
        session.exec(
            select(BacklogItem)
            .join(Sprint, col(BacklogItem.sprint_id) == col(Sprint.id))
            .where(Sprint.company_id == company_id)
            .order_by(col(BacklogItem.id).desc())
            .limit(MAX_TASKS)
        ).all()
    )


def confirmed_relations(session: Session, company_id: int) -> list[Any]:
    """The company's latest ``MAX_RELATIONS`` confirmed ``blocked_by`` relations."""
    return list(
        session.exec(
            select(TaskRelation)
            .where(
                TaskRelation.company_id == company_id,
                TaskRelation.kind == _BLOCKED_BY,
                TaskRelation.state == _CONFIRMED,
            )
            .order_by(col(TaskRelation.id).desc())
            .limit(MAX_RELATIONS)
        ).all()
    )


def record_edges(
    store: Any,
    engine: Any,
    company_id: int,
    root: str,
    arch: dict[str, Any] | None,
    *,
    architecture_id: Any = None,
) -> dict[str, int]:
    """Replace this folder's edges of every source with what its records say
    now. Returns how many edges each source has."""
    with Session(engine) as session:
        writes = recorded_writes(session, company_id)
        per_source = {
            "architecture": architecture_edges(arch, architecture_id),
            "plan": plan_edges(company_tasks(session, company_id)),
            "task_relations": relation_edges(confirmed_relations(session, company_id)),
            "workspace": touched_edges(writes),
            "verification": verdict_edges(writes),
        }
    for source, edges in per_source.items():
        store.replace_edges(company_id, root, source, edges)
    return {source: len(edges) for source, edges in per_source.items()}


def around(
    store: Any,
    company_id: int,
    root: str,
    refs: list[str],
    kinds: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """The stored edges that start or end at one of *refs* (``file:src/x.py``,
    ``task:7``, ``run:12``…), of *kinds* when given, each with ``class``:
    ``claim`` or ``observation``, from its source. Ordered by kind, then refs."""
    rows = store.edges(company_id, root, [r for r in refs if isinstance(r, str)])
    out = [
        {**row, "class": EDGE_SOURCES.get(row.get("source"), "claim")}
        for row in rows
        if kinds is None or row.get("kind") in kinds
    ]
    return sorted(
        out,
        key=lambda e: (e["kind"], e["from_ref"], e["to_ref"], e["source"]),
    )
