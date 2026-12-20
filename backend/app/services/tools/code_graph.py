"""The related code in the Developer's prompt (issue #438, first slice).

From a task's seeds (the paths of the approved-architecture modules its
requirements map to, and the files its earlier runs wrote;
``services/loop/worker/related.py``) the daemon's ``workspace.related``
(``vscode-daemon/code_graph.py``) walks the project's reference graph, the
repository map's, computed on demand from its parse cache: which files the
seeds use and which use them, with the names that tie them. The section names
the files a change could break, and the recent runs the daemon reports wrote
any of these files, with the verdict the Verifier recorded
(``services/evidence/touched.py``), refuted ones marked.

It is context, never evidence: the graph is a parse of the files as they are
now (a name used is not a call proven), and the runs are past observations
about other deliveries. The section is cut at ``CODE_GRAPH_MAX_CHARS`` (``0``
leaves it out). The wait is bounded (``TIMEOUT_SECONDS``); no seeds, or a
reply in which no seed is a file the parse reads, leave the section out
(``""``), and the prompt is what it was before. A daemon that cannot be read
(none answering, an older one without the subject, a timeout, an error)
leaves one line that names the cause (third slice, below).

Second slice: when the company's graph is stored (``code_graph_store``,
``CODE_GRAPH_STORE``), the section reads it instead of asking the daemon to
walk, and says it is the graph as the daemon last reported it; with nothing
stored, or no seed in it, it asks the daemon on demand as above. ``persist``
brings the stored graph up to date from the daemon's ``workspace.graph``
(only the files whose sha256 changed) and records the edges from the
architecture and the verifications. The task worker starts it with
``persist_soon``, in the background and for the company's project folder
only (``services/loop/worker/related.py``): on a project the size of this
repository the first sync parses and stores every file, and a task never
waits for that; a task's worktree, read by nobody once merged, is never
stored. At most one sync per company and folder runs in this process, and
while one is part way through (pages stored, more to come) the folder's
half-written graph is not read: the section asks the daemon on demand. A daemon without the subject, or any failure,
leaves the store as it was and the on-demand path in place.

Third slice (``docs/design/code-graph-context.md``): the files that use the
starting files come first, then the tests to run, each test file named by
the repository map's own rule (``is_test_path``): those that use a starting
file, then those that use a file that uses one, read from the same reply
(the daemon lists every reached file's edges, so no second walk). And the
section says why it is absent: ``related_outcome`` returns the text with an
``outcome`` (``included``, or ``omitted`` with one named ``reason``) that the
task worker keeps on the run's prompt measure
(``prompt_sections.section_outcomes.related_code``), the backend's own
record of what it put in the prompt. When the task had starting files but
the daemon could not be read (none answering, a timeout, an error, a reply
not understood), the prompt carries one line naming the cause instead of
nothing, so the model looks for itself; when the graph answered and nothing
was found, the prompt stays as it was.

Fifth slice (``docs/design/code-graph-tasks.md``): given the task, the section
ends with the tasks that cover the same criteria and the tasks it depends on,
each with the verdict of its latest run (``code_graph_tasks``), read from the
stored edges or, with none stored for the task, from the records now.

Sixth slice (``docs/design/code-graph-tasks.md``): the tasks that wait for
this one join that part, and the recent runs come from the stored
``touched`` and verdict edges (``code_graph_runs``), with the scan of the
latest runs when none is stored; the note says which.

Seventh slice: ``name_seeds`` turns the names the task mentions into seeds
through the stored graph (``code_graph_names``).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from config import settings

from services.contracts.verdicts import VERDICT_REFUTED
from services.evidence.context_read import redact_secrets
from services.tools import (
    code_graph_edges,
    code_graph_names,
    code_graph_runs,
    code_graph_store,
    code_graph_tasks,
)
from services.workspace.workspace_daemon import no_responders

logger = logging.getLogger("fabrique-task-worker")

SUBJECT = "workspace.related"
TIMEOUT_SECONDS = 10.0
MAX_SEEDS = 50
HOPS = 1
MAX_FILES = 30
RUNS_SHOWN = 5
NAMES_SHOWN = 8
TESTS_SHOWN = 10
VIA_SHOWN = 3

Requester = Callable[[str, dict[str, Any], float], dict[str, Any]]

# What became of the section (``outcome``): included, or omitted for one cause.
INCLUDED = "included"
OMITTED = "omitted"
DISABLED = "disabled"  # CODE_GRAPH_MAX_CHARS is 0
NOT_OFFERED = "role_without_workspace_tools"
NO_DAEMON = "no_daemon_connection"  # the worker has no NATS bridge
SEEDS_UNREADABLE = "seeds_unreadable"
NO_SEEDS = "no_seeds"
NO_ROOT = "no_project_folder"
DAEMON_ABSENT = "daemon_absent"
DAEMON_TIMEOUT = "daemon_timeout"
DAEMON_ERROR = "daemon_error"
UNREADABLE_REPLY = "reply_not_understood"
NOT_IN_PROJECT = "seeds_not_in_project"
# The causes the prompt names: the graph could have answered and was not read.
_UNAVAILABLE = {
    DAEMON_ABSENT: "no workspace daemon answered (none running, or one too old to walk the project)",
    DAEMON_TIMEOUT: "the workspace daemon did not answer in time",
    DAEMON_ERROR: "the workspace daemon could not walk the project",
    UNREADABLE_REPLY: "the workspace daemon's reply could not be read",
}
_UNAVAILABLE_NOTE = (
    "\n\n## Related code\nNot available for this task: {why}. The files that "
    "use what you change are not listed here; find them with your workspace "
    "tools before you change a name others use."
)

_NOTE = (
    "Context from the workspace daemon's parse of the project as it is on disk "
    "now, not evidence: the files this task starts from, the files they use and "
    "the files that use them, each with the names that tie them. A change to a "
    "starting file can break the files that use it; read them before you change "
    "a name they use."
)
_STORED_NOTE = (
    "Context from the stored graph of the workspace daemon's parse, as the "
    "daemon last reported it{when}, not evidence: the files this task starts "
    "from, the files they use and the files that use them, each with the names "
    "that tie them. A change to a starting file can break the files that use "
    "it; read them before you change a name they use."
)
_RUNS_HEADING = "### Recent runs that touched these files"
_RUNS_NOTE = (
    "What the daemon reported earlier deliveries wrote, with the verdict the "
    "Verifier recorded for each run."
)
_TESTS_NOTE = (
    "Test files that use the starting files, then test files that use the "
    "files that use them (by the same parse): run them after the change."
)
_CUT = "\n[related code cut here; search for the rest]"
_TEST_FOLDERS = ("tests", "test", "__tests__")


def is_test_path(path: str) -> bool:
    """Whether *path* names a test file, by the repository map's rule
    (``vscode-daemon/repo_map._is_test``, which ranks such files lower): a
    ``test_`` name, a ``_test.py``, ``.test.`` or ``.spec.`` file, or a file
    under a ``tests``, ``test`` or ``__tests__`` folder."""
    name = path.rsplit("/", 1)[-1]
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
        or any(part in _TEST_FOLDERS for part in path.split("/")[:-1])
    )


def omitted(reason: str, **fields: Any) -> dict[str, Any]:
    """The outcome of a section left out for *reason*."""
    return {"status": OMITTED, "reason": reason, **fields}


def unavailable_note(reason: str, max_chars: int) -> str:
    """The one line the prompt carries for *reason*, or ``""`` (not a cause
    the prompt names, or longer than the section's budget)."""
    why = _UNAVAILABLE.get(reason)
    text = _UNAVAILABLE_NOTE.format(why=why) if why else ""
    return text if len(text) <= max_chars else ""


def _count(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def failure_reason(exc: BaseException) -> str:
    """The named cause of a failed ``workspace.related`` request."""
    if no_responders(exc):
        return DAEMON_ABSENT
    if isinstance(exc, TimeoutError) or type(exc).__name__ == "TimeoutError":
        return DAEMON_TIMEOUT
    return DAEMON_ERROR


def clean_seeds(seeds: list[Any]) -> list[str]:
    """The seeds as unique, non-empty strings, in order, at most ``MAX_SEEDS``."""
    out: list[str] = []
    for seed in seeds or []:
        text = seed.strip() if isinstance(seed, str) else ""
        if text and text not in out:
            out.append(text)
    return out[:MAX_SEEDS]


def _merge(
    rows: list[dict[str, Any]], key: str, skip: set[str]
) -> dict[str, list[str]]:
    """The edges *key* of *rows*, merged by path, less the files in *skip*."""
    merged: dict[str, list[str]] = {}
    for row in rows:
        for edge in row.get(key) or []:
            if not isinstance(edge, dict) or not isinstance(edge.get("path"), str):
                continue
            path = edge["path"]
            if path in skip:
                continue
            names = merged.setdefault(path, [])
            for name in edge.get("names") or []:
                if isinstance(name, str) and name not in names:
                    names.append(name)
    return merged


def _lines(merged: dict[str, list[str]]) -> list[str]:
    rows = sorted(merged.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return [
        f"- {path}: {', '.join(names[:NAMES_SHOWN])}" if names else f"- {path}"
        for path, names in rows
    ]


def _run_line(run: dict[str, Any]) -> str:
    verdict = str(run.get("verdict") or "no verdict")
    mark = " — REFUTED: its delivery did not hold" if verdict == VERDICT_REFUTED else ""
    title = str(run.get("title") or f"task {run.get('backlog_item_id')}")
    return f'- "{title}" ({verdict}{mark}): {", ".join(run.get("written") or [])}'


def _note(reply: dict[str, Any]) -> str:
    if not reply.get("stored"):
        return _NOTE
    when = reply.get("observed_at")
    return _STORED_NOTE.format(when=f" ({when})" if isinstance(when, str) else "")


def neighbourhood(reply: dict[str, Any]) -> dict[str, Any] | None:
    """The starting files of *reply* and what is around them: ``seeds``, what
    they ``use``, the ``callers`` that use them (not tests), the ``tests``
    that use them and the tests ``through`` a caller (test → callers); None
    when no reached file is a starting file."""
    files = [
        f
        for f in reply.get("files") or []
        if isinstance(f, dict) and isinstance(f.get("path"), str)
    ]
    seeds = [f for f in files if f.get("seed")]
    if not seeds:
        return None
    seed_paths = {f["path"] for f in seeds}
    users = _merge(seeds, "used_by", seed_paths)
    tests = {p: names for p, names in users.items() if is_test_path(p)}
    callers = {p: names for p, names in users.items() if p not in tests}
    through: dict[str, list[str]] = {}
    for row in files:
        if row["path"] not in callers:
            continue
        for path in _merge([row], "used_by", seed_paths | set(tests)):
            if is_test_path(path) and row["path"] not in through.get(path, []):
                through.setdefault(path, []).append(row["path"])
    return {
        "files": files,
        "seeds": sorted(seed_paths),
        "uses": _merge(seeds, "uses", seed_paths),
        "callers": callers,
        "tests": tests,
        "through": through,
    }


def _test_lines(around: dict[str, Any]) -> list[str]:
    direct = _lines(around["tests"])
    via = sorted(around["through"].items(), key=lambda kv: (-len(kv[1]), kv[0]))
    indirect = [
        f"- {path} (through {', '.join(callers[:VIA_SHOWN])})" for path, callers in via
    ]
    return (direct + indirect)[:TESTS_SHOWN]


def render(
    reply: dict[str, Any],
    runs: list[dict[str, Any]],
    max_chars: int,
    tasks: str = "",
    runs_from: str = "",
) -> str:
    """The section from the daemon's *reply*, the *runs* (*runs_from* ends
    their note: where they were read, ``code_graph_runs``) and the *tasks*
    around this one (``code_graph_tasks``); ``""`` without files. The files
    that use the starting files and the tests to run come before what the
    starting files use: a cut at the budget drops the end."""
    around = neighbourhood(reply)
    if around is None or max_chars <= 0:
        return ""
    parts = [
        "\n\n## Related code\n" + _note(reply),
        "### Starting files\n" + "\n".join(f"- {p}" for p in around["seeds"]),
    ]
    if around["callers"]:
        parts.append(
            "### What uses them (a change could break these)\n"
            + "\n".join(_lines(around["callers"]))
        )
    tests = _test_lines(around)
    if tests:
        parts.append("### Tests to run\n" + _TESTS_NOTE + "\n" + "\n".join(tests))
    if around["uses"]:
        parts.append("### What they use\n" + "\n".join(_lines(around["uses"])))
    if runs:
        parts.append(
            _RUNS_HEADING
            + "\n"
            + _RUNS_NOTE
            + runs_from
            + "\n"
            + "\n".join(_run_line(r) for r in runs)
        )
    if tasks:
        parts.append(tasks)
    if reply.get("partial"):
        parts.append(
            "[the project is larger than the daemon walked; some files are not in it]"
        )
    text = redact_secrets("related code", "\n\n".join(parts))
    if len(text) > max_chars:
        text = text[: max(0, max_chars - len(_CUT))].rsplit("\n", 1)[0] + _CUT
    return text


def related_section(
    request_fn: Requester,
    root: str | None,
    seeds: list[Any],
    *,
    company_id: int | None,
    engine: Any,
) -> str:
    """The ``## Related code`` section for *seeds* in *root*, or ``""``."""
    return related_outcome(
        request_fn, root, seeds, company_id=company_id, engine=engine
    )[0]


def related_outcome(
    request_fn: Requester,
    root: str | None,
    seeds: list[Any],
    *,
    company_id: int | None,
    engine: Any,
    origins: dict[str, int] | None = None,
    task_id: int | None = None,
    edges_root: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """The section for *seeds* in *root* (or ``""``) and its ``outcome``:
    ``status``, ``reason`` (None when included), the seeds asked (with
    *origins*, how many came from where), and once the graph answered its
    ``source`` (``stored`` or ``daemon``), how many seeds it matched, the
    files it reached, the callers and tests it named, and ``partial``. With
    *task_id*, ``tasks`` says what ``code_graph_tasks`` found in the edges of
    *edges_root* (the project folder; *root* without it) and whether the
    budget left its part in (``shown``)."""
    max_chars = settings.CODE_GRAPH_MAX_CHARS
    seeds = clean_seeds(seeds)
    asked: dict[str, Any] = {"seeds": len(seeds), "origins": dict(origins or {})}
    if max_chars <= 0:
        return "", omitted(DISABLED)
    if not seeds:
        return "", omitted(NO_SEEDS, **asked)
    if not root:
        return "", omitted(NO_ROOT, **asked)
    partial = half_written(company_id, root)
    reply = None if partial else _stored(root, seeds, company_id, engine)
    source = "stored"
    if reply is None:
        source = "daemon"
        try:
            reply = request_fn(
                SUBJECT,
                {
                    "workspace_root": root,
                    "seeds": seeds,
                    "hops": HOPS,
                    "max_files": MAX_FILES,
                },
                TIMEOUT_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001 - The prompt names the cause.
            reason = failure_reason(exc)
            logger.info("No related code for %s (%s): %s", root, reason, exc)
            return unavailable_note(reason, max_chars), omitted(reason, **asked)
        if not isinstance(reply, dict) or not isinstance(reply.get("files"), list):
            note = unavailable_note(UNREADABLE_REPLY, max_chars)
            return note, omitted(UNREADABLE_REPLY, **asked)
    around = neighbourhood(reply)
    found = {
        "source": source,
        "seeds_matched": _count(reply.get("seeds_matched")),
        "seeds_unmatched": _count(reply.get("seeds_unmatched")),
        "partial": bool(reply.get("partial")),
    }
    if around is None:
        return "", omitted(NOT_IN_PROJECT, **asked, **found)
    tasks, tasks_found = code_graph_tasks.section(
        engine, company_id, edges_root or root, task_id
    )
    runs, runs_from, runs_found = code_graph_runs.recent(
        reply, company_id, engine, edges_root or root, RUNS_SHOWN
    )
    text = render(reply, runs, max_chars, tasks, runs_from)
    if tasks_found is not None:
        found["tasks"] = {**tasks_found, "shown": code_graph_tasks.HEADING in text}
    if runs_found is not None:
        found["runs"] = {**runs_found, "shown": _RUNS_HEADING in text}
    return text, {
        "status": INCLUDED,
        "reason": None,
        **asked,
        **found,
        "files": len(around["files"]),
        "callers": len(around["callers"]),
        "tests": len(around["tests"]) + len(around["through"]),
    }


def _stored(
    root: str, seeds: list[str], company_id: int | None, engine: Any
) -> dict[str, Any] | None:
    """The stored graph around *seeds*, or None (nothing stored, no seed in
    it, the store off or failing): then the daemon is asked on demand."""
    if company_id is None or engine is None:
        return None
    try:
        store = code_graph_store.store_for(engine)
        if store is None:
            return None
        return code_graph_store.related(store, company_id, root, seeds, HOPS, MAX_FILES)
    except Exception as exc:  # noqa: BLE001 - The on-demand path.
        logger.info("Could not read the stored code graph of %s: %s", root, exc)
        return None


def persist(
    request_fn: Requester,
    engine: Any,
    company_id: int | None,
    root: str | None,
    *,
    architecture: dict[str, Any] | None = None,
    architecture_id: Any = None,
    on_page: Callable[[bool], None] | None = None,
) -> dict[str, Any] | None:
    """Bring the stored graph of *root* up to date from the daemon (only the
    files whose sha256 changed) and record the edges from the architecture
    and the verifications. None when nothing is stored (``off``, no root, a
    daemon without ``workspace.graph``, a failure): the store stays as it was."""
    if company_id is None or not root or engine is None:
        return None
    try:
        store = code_graph_store.store_for(engine)
        if store is None:
            return None
        done = code_graph_store.sync(store, request_fn, company_id, root, on_page)
    except Exception as exc:  # noqa: BLE001 - The on-demand path stays.
        logger.info("The code graph of %s was not stored: %s", root, exc)
        return None
    try:
        code_graph_edges.record_edges(
            store,
            engine,
            company_id,
            root,
            architecture,
            architecture_id=architecture_id,
        )
    except Exception as exc:  # noqa: BLE001 - The file graph alone.
        logger.info("Could not record the code graph's edges for %s: %s", root, exc)
    return done


# The background syncs of this process, one per (company, folder); the value
# says whether the sync has stored a page after which the daemon said more.
_SYNCS: dict[tuple[int, str], dict[str, Any]] = {}
_SYNCS_LOCK = threading.Lock()


def half_written(company_id: int | None, root: str | None) -> bool:
    """Whether a running sync is part way through *root*'s graph: some pages
    stored, more to come. The section does not read the store meanwhile."""
    with _SYNCS_LOCK:
        state = _SYNCS.get((company_id, root))
        return bool(state and state["partial"])


def name_seeds(
    engine: Any, company_id: int, root: str | None, text: str, paths: list[str]
) -> tuple[list[str], dict[str, Any]]:
    """The files the task's *text* names by identifier or bare file name,
    from the stored graph of the project folder *root* (``code_graph_names``,
    seventh slice); none while a sync of it is part way through."""
    if half_written(company_id, root):
        return [], {"stored": False, "sync_running": True}
    store = code_graph_store.store_for(engine)
    return code_graph_names.seeds(store, company_id, root, text, paths)


def persist_soon(
    request_fn: Requester,
    engine: Any,
    company_id: int | None,
    root: str | None,
    *,
    architecture: dict[str, Any] | None = None,
    architecture_id: Any = None,
) -> threading.Thread | None:
    """``persist`` in a background thread, so the task goes on at once; None
    when nothing is started (no root, the store ``off``, or a sync of the
    same folder already running in this process)."""
    if company_id is None or not root or engine is None:
        return None
    if (settings.CODE_GRAPH_STORE or "").strip().lower() == "off":
        return None
    key = (company_id, root)
    state: dict[str, Any] = {"partial": False}

    def page(more: bool) -> None:
        with _SYNCS_LOCK:
            state["partial"] = more

    def run() -> None:
        try:
            persist(
                request_fn,
                engine,
                company_id,
                root,
                architecture=architecture,
                architecture_id=architecture_id,
                on_page=page,
            )
        finally:
            with _SYNCS_LOCK:
                _SYNCS.pop(key, None)

    thread = threading.Thread(target=run, name="code-graph-sync", daemon=True)
    state["thread"] = thread
    with _SYNCS_LOCK:
        if key in _SYNCS:
            return None
        _SYNCS[key] = state
    try:
        thread.start()
    except RuntimeError as exc:  # No thread to be had: the on-demand path.
        with _SYNCS_LOCK:
            _SYNCS.pop(key, None)
        logger.info("The code graph of %s was not synced: %s", root, exc)
        return None
    return thread


def wait_for_persists(timeout: float | None = None) -> bool:
    """Wait for the background syncs running now; False if one outlasts *timeout*."""
    with _SYNCS_LOCK:
        threads = [state["thread"] for state in _SYNCS.values()]
    for thread in threads:
        thread.join(timeout)
    return not any(thread.is_alive() for thread in threads)
