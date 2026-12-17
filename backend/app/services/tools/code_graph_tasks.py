"""The tasks around a task, in its related code (issue #438, fifth slice).

The fourth slice stores the plan's and the confirmed relations' edges
(``code_graph_edges``): a task ``implements`` the criteria it covers and
``depends_on`` the tasks it waits for. This module reads them for one task
and gives the ``### Tasks around this one`` part of the ``## Related code``
section (``code_graph.render``):

- the other tasks that cover one of the same criteria (or the whole
  requirement a criterion belongs to: ``REQ-1`` for ``REQ-1.2``), most
  shared criteria first;
- the tasks this one depends on;
- the tasks that depend on this one (sixth slice): the reverse ``depends_on``
  edges, the tasks a change here could hold up.

Each is named with the verdict the Verifier recorded on its latest
task-worker run, read from the same records the stored ``verified`` and
``refuted`` edges copy (``AgentRun`` and ``Verification``), so the verdict is
the latest one, not the one of the last sync; the stored verdict edges are
keyed by file and run, and no edge ties a task to its runs.

The edges are read from the store (``code_graph_store.store_for``) for the
company's project folder. When the store is off, holds no claim edge for
this task (a task planned after the last sync), or cannot be read, the same
edges are computed from the records now (``from_records``): the same
builders over the same bounded records, so the section reads the same with
or without a store, Neo4j included.

Claims and observations stay apart: which tasks cover what and which wait
for which is the plan's claim (a PO's or a person's), the verdict is the
Verifier's observation of another task's delivery, and the text says which
is which. It is context, never evidence: the Verifier reads none of it, and
nothing a producer reported becomes an edge here. ``CODE_GRAPH_TASK_EDGES``
off leaves the part out and the section is what it was.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from config import settings
from models import BacklogItem, Sprint
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from sqlmodel import Session, col, select

from services.contracts.verdicts import VERDICT_REFUTED
from services.tools import code_graph_edges, code_graph_store

logger = logging.getLogger("fabrique-task-worker")

SAME_SHOWN = 6
DEPENDS_SHOWN = 4
DEPENDENTS_SHOWN = 4
CRITERIA_SHOWN = 4
STORED = "stored"
RECORDS = "records"
HEADING = "### Tasks around this one"
# The sources whose edges between tasks this part reads: claims, both.
_TASK_SOURCES = ("plan", "task_relations")
_TASK = "task:"
_REQ = "requirement:"
_RUN_REF = "task-"
_NOTE = (
    "Which tasks cover the same criteria, which this one waits for and which "
    "wait for it is the plan's claim{when}. Each verdict is the Verifier's "
    "record of that task's latest run, about its own delivery, not about this "
    "task."
)


class RecordEdges:
    """The plan's and the confirmed relations' edges computed from the
    records now, answering ``edges`` as a store does."""

    def __init__(self, by_source: dict[str, list[dict[str, Any]]]) -> None:
        self._rows = [
            {**edge, "source": source}
            for source, edges in by_source.items()
            for edge in edges
        ]

    def edges(self, company_id: int, root: str, refs: list[str]):
        wanted = set(refs)
        return [
            row
            for row in self._rows
            if row["from_ref"] in wanted or row["to_ref"] in wanted
        ]


def from_records(session: Session, company_id: int) -> RecordEdges:
    """The edges ``record_edges`` would store for the plan and the confirmed
    relations, from the same bounded records."""
    return RecordEdges(
        {
            "plan": code_graph_edges.plan_edges(
                code_graph_edges.company_tasks(session, company_id)
            ),
            "task_relations": code_graph_edges.relation_edges(
                code_graph_edges.confirmed_relations(session, company_id)
            ),
        }
    )


def _task_id(ref: Any) -> int | None:
    if not isinstance(ref, str) or not ref.startswith(_TASK):
        return None
    try:
        return int(ref[len(_TASK) :])
    except ValueError:
        return None


def _parents(criteria: list[str]) -> list[str]:
    """``requirement:REQ-1`` for ``requirement:REQ-1.2``, once each."""
    out: list[str] = []
    for ref in criteria:
        name = ref[len(_REQ) :]
        parent = _REQ + name.split(".")[0]
        if "." in name and parent not in criteria and parent not in out:
            out.append(parent)
    return out


def neighbours(
    store: Any, company_id: int, root: str, task_id: int
) -> dict[str, Any] | None:
    """The task's ``criteria``, the tasks covering the ``same`` ones (task id
    → the criteria shared), the tasks it ``depends_on``, the ``dependents``
    that wait for it (newest first) and when its edges were ``recorded``;
    None when *store* holds no claim edge from or to the task."""
    me = f"{_TASK}{task_id}"
    mine = [
        edge
        for edge in code_graph_edges.around(
            store, company_id, root, [me], ("implements", "depends_on")
        )
        if edge.get("source") in _TASK_SOURCES
        and me in (edge["from_ref"], edge["to_ref"])
    ]
    if not mine:
        return None
    own = [edge for edge in mine if edge["from_ref"] == me]
    dependents = sorted(
        {
            other
            for edge in mine
            if edge["kind"] == "depends_on" and edge["to_ref"] == me
            for other in [_task_id(edge["from_ref"])]
            if other is not None and other != task_id
        },
        reverse=True,
    )
    criteria = sorted(
        {
            e["to_ref"]
            for e in own
            if e["kind"] == "implements" and e["to_ref"].startswith(_REQ)
        }
    )
    depends: list[int] = []
    for edge in own:
        other = _task_id(edge["to_ref"]) if edge["kind"] == "depends_on" else None
        if other is not None and other != task_id and other not in depends:
            depends.append(other)
    same: dict[int, list[str]] = {}
    if criteria:
        for edge in code_graph_edges.around(
            store, company_id, root, criteria + _parents(criteria), ("implements",)
        ):
            other = _task_id(edge["from_ref"])
            if edge.get("source") != "plan" or other is None or other == task_id:
                continue
            names = same.setdefault(other, [])
            if edge["to_ref"][len(_REQ) :] not in names:
                names.append(edge["to_ref"][len(_REQ) :])
    stamps = [e.get("recorded_at") for e in mine if e.get("recorded_at") is not None]
    return {
        "criteria": [c[len(_REQ) :] for c in criteria],
        "same": same,
        "depends_on": depends,
        "dependents": dependents,
        "recorded": max(stamps) if stamps else None,
    }


def latest_verdicts(
    session: Session, company_id: int, task_ids: list[int]
) -> dict[int, dict[str, Any]]:
    """Per task, its latest task-worker run and that run's latest recorded
    verdict (``None`` while it has none); a task without a run is absent."""
    refs = {f"{_RUN_REF}{t}": t for t in task_ids}
    if not refs:
        return {}
    latest: dict[int, Any] = {}
    for run in session.exec(
        select(AgentRun)
        .where(
            AgentRun.company_id == company_id,
            AgentRun.producer == TASK_WORKER_PRODUCER,
            col(AgentRun.external_ref).in_(list(refs)),
        )
        .order_by(col(AgentRun.id).desc())
    ).all():
        latest.setdefault(refs[run.external_ref], run)
    verdicts: dict[int, str] = {}
    if latest:
        for row in session.exec(
            select(Verification)
            .where(col(Verification.agent_run_id).in_([r.id for r in latest.values()]))
            .order_by(col(Verification.id).desc())
        ).all():
            verdicts.setdefault(row.agent_run_id, row.verdict)
    return {
        task: {"run_id": run.id, "verdict": verdicts.get(run.id)}
        for task, run in latest.items()
    }


def titles(session: Session, company_id: int, ids: list[int]) -> dict[int, str]:
    """The titles of the company's tasks among *ids*; another company's are absent."""
    if not ids:
        return {}
    rows = session.exec(
        select(BacklogItem.id, BacklogItem.title)
        .join(Sprint, col(BacklogItem.sprint_id) == col(Sprint.id))
        .where(Sprint.company_id == company_id, col(BacklogItem.id).in_(ids))
    ).all()
    return {row[0]: str(row[1] or "") for row in rows}


def _verdict_text(found: dict[str, Any] | None) -> str:
    if found is None:
        return "no run yet"
    verdict = found.get("verdict")
    if not verdict:
        return "latest run has no verdict yet"
    if verdict == VERDICT_REFUTED:
        return "latest run refuted — its delivery did not hold"
    return f"latest run {verdict}"


def _line(
    task: int, titles: dict[int, str], verdicts: dict[int, Any], shared: list[str]
) -> str:
    on = f" ({', '.join(shared[:CRITERIA_SHOWN])})" if shared else ""
    title = titles[task].replace("\n", " ").strip() or f"task {task}"
    return f'- task {task} "{title}"{on}: {_verdict_text(verdicts.get(task))}'


def render(
    found: dict[str, Any], titles: dict[int, str], verdicts: dict[int, Any], when: str
) -> str:
    """The part's text, or ``""`` when no task it names is the company's."""
    same = [
        task
        for task, _shared in sorted(
            found["same"].items(), key=lambda kv: (-len(kv[1]), -kv[0])
        )
        if task in titles
    ][:SAME_SHOWN]
    depends = [t for t in found["depends_on"] if t in titles][:DEPENDS_SHOWN]
    waiting = [t for t in found["dependents"] if t in titles][:DEPENDENTS_SHOWN]
    if not same and not depends and not waiting:
        return ""
    parts = [HEADING + "\n" + _NOTE.format(when=when)]
    if same:
        parts.append(
            "Tasks that cover the same criteria:\n"
            + "\n".join(_line(t, titles, verdicts, found["same"][t]) for t in same)
        )
    if depends:
        parts.append(
            "Tasks this one depends on:\n"
            + "\n".join(_line(t, titles, verdicts, []) for t in depends)
        )
    if waiting:
        parts.append(
            "Tasks that wait for this one (a change here could hold them up):\n"
            + "\n".join(_line(t, titles, verdicts, []) for t in waiting)
        )
    return "\n".join(parts)


def _when(source: str, stamp: Any) -> str:
    if source != STORED:
        return ", as the plan holds it now"
    if isinstance(stamp, datetime):
        return f", as recorded at the last sync ({stamp:%Y-%m-%d %H:%M} UTC)"
    return ", as recorded at the last sync"


def _read(store: Any, company_id: int, root: str | None, task_id: int):
    if store is None or not root:
        return None
    try:
        return neighbours(store, company_id, root, task_id)
    except Exception as exc:  # noqa: BLE001 - The records path.
        logger.info("Could not read the stored task edges of %s: %s", root, exc)
        return None


def section(
    engine: Any, company_id: int | None, root: str | None, task_id: Any
) -> tuple[str, dict[str, Any] | None]:
    """The ``### Tasks around this one`` text for *task_id* (or ``""``) and
    what it found: ``source`` (``stored`` or ``records``), how many tasks
    cover the same criteria, how many it depends on and how many wait for
    it, before the caps.
    ``("", None)`` when the part is off or there is nothing to ask."""
    if not settings.CODE_GRAPH_TASK_EDGES or engine is None or company_id is None:
        return "", None
    if not isinstance(task_id, int):
        return "", None
    try:
        store = code_graph_store.store_for(engine)
    except Exception as exc:  # noqa: BLE001 - The records path.
        logger.info("No code graph store for the task edges: %s", exc)
        store = None
    found, source = _read(store, company_id, root, task_id), STORED
    try:
        with Session(engine) as session:
            if found is None:
                source = RECORDS
                found = neighbours(
                    from_records(session, company_id), company_id, "", task_id
                )
            if found is None:
                return "", {
                    "source": source,
                    "same_criteria": 0,
                    "depends_on": 0,
                    "dependents": 0,
                }
            ids = list(found["same"]) + found["depends_on"] + found["dependents"]
            named = titles(session, company_id, ids)
            verdicts = latest_verdicts(
                session, company_id, [t for t in ids if t in named]
            )
    except Exception as exc:  # noqa: BLE001 - The section without this part.
        logger.info("Could not read the tasks around task %s: %s", task_id, exc)
        return "", None
    text = render(found, named, verdicts, _when(source, found.get("recorded")))
    return text, {
        "source": source,
        "same_criteria": len(found["same"]),
        "depends_on": len(found["depends_on"]),
        "dependents": len(found["dependents"]),
    }
