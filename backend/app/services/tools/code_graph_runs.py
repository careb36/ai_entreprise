"""The recent runs on the related files, from the stored edges (issue #438,
sixth slice).

The ``### Recent runs that touched these files`` part of ``## Related code``
(``code_graph.render``) named, since the first slice, the latest task-worker
runs whose daemon report wrote one of the section's files, found by scanning
the company's latest runs (``touched.runs_touching``). The fourth slice
stores the same observations as edges (``code_graph_edges``): ``touched``, a
run to each file its latest daemon report says it wrote, with the sha256 the
daemon read back; ``verified`` / ``refuted``, a file to each run whose latest
verdict is that one. This module reads those edges by file instead:

- the runs come from the stored ``touched`` edges of the section's files
  (source ``workspace``), newest run first, at most ``code_graph.RUNS_SHOWN``;
- each run's verdict from its ``verified`` or ``refuted`` edge (source
  ``verification``); a run with neither (``unverifiable``, or no verdict
  when the edges were recorded) says so, since no verdict edge is stored
  for it;
- a file whose sha256 the daemon reports now differs from the one it read
  back after that run is marked ``changed since``: both are the daemon's
  observations, so the reader can tell whether the verdict was about the
  content on disk now.

When the store is off, cannot be read, or holds no ``touched`` edge for any
of the files (nothing synced yet, or no run wrote them), the scan reads the
records now, as before; the part's note says which source was used. The
edges lag the records by one sync: a run finished since is named only by
the scan.

It is context, never evidence: the Verifier reads none of it, the verdicts
are copied from its records, never made here, and no edge is written from
what a producer reported. With ``CODE_GRAPH_TASK_EDGES`` off the scan is
used and its note is what it was, so the section is byte-identical to the
fourth slice's.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from config import settings
from sqlmodel import Session

from services.evidence import touched
from services.tools import code_graph_edges, code_graph_store, code_graph_tasks

logger = logging.getLogger("fabrique-task-worker")

STORED = code_graph_tasks.STORED
RECORDS = code_graph_tasks.RECORDS
NO_VERDICT_EDGE = "neither verified nor refuted"
CHANGED = " (changed since)"
_FILE = "file:"
_RUN = "run:"
_VERDICTS = ("verified", "refuted")


def _run_id(ref: Any) -> int | None:
    if not isinstance(ref, str) or not ref.startswith(_RUN):
        return None
    try:
        return int(ref[len(_RUN) :])
    except ValueError:
        return None


def from_edges(
    store: Any, company_id: int, root: str, now: dict[str, Any], limit: int
) -> dict[str, Any] | None:
    """The runs the stored edges say wrote one of the files of *now* (path →
    the sha256 the daemon reports now, or None), newest first, at most
    *limit*: ``runs`` (``{run_id, backlog_item_id, verdict, written}``), how
    many were ``found`` before the cap, and when the edges were
    ``recorded``. None when no ``touched`` edge is stored for any file."""
    refs = [f"{_FILE}{path}" for path in now]
    edges = code_graph_edges.around(
        store, company_id, root, refs, ("touched", *_VERDICTS)
    )
    runs: dict[int, dict[str, Any]] = {}
    verdicts: dict[int, str] = {}
    stamps = []
    for edge in edges:
        if edge["kind"] == "touched" and edge.get("source") == "workspace":
            run, path = _run_id(edge["from_ref"]), edge["to_ref"][len(_FILE) :]
            if run is None or path not in now:
                continue
            detail = edge.get("detail") or {}
            row = runs.setdefault(
                run, {"backlog_item_id": detail.get("backlog_item_id"), "files": {}}
            )
            row["files"][path] = detail.get("sha256")
            if edge.get("recorded_at") is not None:
                stamps.append(edge["recorded_at"])
        elif edge["kind"] in _VERDICTS and edge.get("source") == "verification":
            run = _run_id(edge["to_ref"])
            if run is not None:
                verdicts[run] = edge["kind"]
    if not runs:
        return None
    out = []
    for run in sorted(runs, reverse=True)[:limit]:
        written = [
            path + (CHANGED if then and now[path] and then != now[path] else "")
            for path, then in sorted(runs[run]["files"].items())
        ]
        out.append(
            {
                "run_id": run,
                "backlog_item_id": runs[run]["backlog_item_id"],
                "verdict": verdicts.get(run, NO_VERDICT_EDGE),
                "written": written,
            }
        )
    return {
        "runs": out,
        "found": len(runs),
        "recorded": max(stamps) if stamps else None,
    }


def _named(session: Session, company_id: int, runs: list[dict[str, Any]]) -> None:
    """Give each run its task's title; another company's task stays unnamed."""
    ids = [r["backlog_item_id"] for r in runs if isinstance(r["backlog_item_id"], int)]
    names = code_graph_tasks.titles(session, company_id, ids)
    for run in runs:
        run["title"] = names.get(run["backlog_item_id"]) or None


def _note(source: str, stamp: Any) -> str:
    if source != STORED:
        return " Read from the latest runs' records now."
    at = f" ({stamp:%Y-%m-%d %H:%M} UTC)" if isinstance(stamp, datetime) else ""
    return (
        f" Read from the edges stored at the last sync{at}; a run finished "
        "since is not named."
    )


def _stored(
    engine: Any, company_id: int, root: str | None, now: dict[str, Any], limit: int
) -> dict[str, Any] | None:
    if not root:
        return None
    try:
        store = code_graph_store.store_for(engine)
        if store is None:
            return None
        return from_edges(store, company_id, root, now, limit)
    except Exception as exc:  # noqa: BLE001 - The scan.
        logger.info("Could not read the stored run edges of %s: %s", root, exc)
        return None


def recent(
    reply: dict[str, Any],
    company_id: int | None,
    engine: Any,
    root: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], str, dict[str, Any] | None]:
    """The recent runs on the files of *reply*, the sentence the part's note
    ends with (``""`` with ``CODE_GRAPH_TASK_EDGES`` off) and what was found:
    ``source`` (``stored`` or ``records``) and how many runs before the cap
    (None when off or nothing was asked). *root* is the folder whose edges
    are read (the project folder)."""
    now = {
        f["path"]: f.get("sha256") if isinstance(f.get("sha256"), str) else None
        for f in reply.get("files") or []
        if isinstance(f, dict) and isinstance(f.get("path"), str)
    }
    if not now or engine is None or company_id is None:
        return [], "", None
    on = settings.CODE_GRAPH_TASK_EDGES
    found = _stored(engine, company_id, root, now, limit) if on else None
    try:
        with Session(engine) as session:
            if found is not None:
                _named(session, company_id, found["runs"])
                runs = found["runs"]
            else:
                runs = touched.runs_touching(session, company_id, list(now), limit)
    except Exception as exc:  # noqa: BLE001 - The graph alone.
        logger.info("Could not read the runs that touched the files: %s", exc)
        return [], "", None
    if not on:
        return runs, "", None
    if found is not None:
        return (
            runs,
            _note(STORED, found["recorded"]),
            {
                "source": STORED,
                "found": found["found"],
            },
        )
    return runs, _note(RECORDS, None), {"source": RECORDS, "found": len(runs)}
