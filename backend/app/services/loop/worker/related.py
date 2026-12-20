"""The seeds of a task's related code, and the section they give (issue #438).

A task starts from four kinds of files, kept apart by origin:

- ``architecture``: the ``path`` of every module of the approved architecture
  that covers one of its requirements (a file or a folder;
  ``services/planning/arch_author``), a claim a person approved;
- ``rework``: on rework, the files the daemon reports its own earlier runs
  wrote (``services/evidence/touched``), an observation: what the task
  actually changes;
- ``task_text``: the paths the task's title and description name
  (``task_paths``, the rule the sprint board's notes already used), the PO's
  or a person's claim, at most ``MAX_TEXT_SEEDS``. The daemon matches seeds
  against the project's source files only, so a path that is not one (a
  document, a file still to be written, a typo) reaches nothing and is
  counted as unmatched. Aider's repository map ranks the files a message
  mentions the same way (third slice, ``docs/design/code-graph-context.md``).
- ``task_names``: the files that define the identifiers the task's text
  names, and the one stored file a bare file name it names can be
  (``code_graph.name_seeds``, seventh slice), read from the project folder's
  stored graph; a name with more than one candidate gives none.
  ``CODE_GRAPH_TASK_NAMES`` turns it off.

``services/tools/code_graph.related_outcome`` asks the daemon for the files
around them and renders the ``## Related code`` section; ``section`` returns
it as a prompt section carrying its outcome, so the run's prompt measure says
why the section is there or not (``prompt_sections.section_outcomes``). With
no seeds the section is empty and the prompt is unchanged.

Before the section, ``code_graph.persist_soon`` starts, in the background,
bringing the stored code graph of the company's project folder up to date
from the daemon (only the files whose sha256 changed) and recording the
edges the approved architecture states; the task never waits for it. The
section reads the stored graph when there is one for the task's folder and
no sync of it is running, or asks the daemon on demand (a task's own
worktree is never stored, so its section is always on demand). The tasks
around this one (``code_graph_tasks``) are read from the project folder's
stored edges, whichever folder the task works in.
"""

from __future__ import annotations

import re
from typing import Any

from config import settings
from logging_config import setup_logger
from models.sprint import BacklogItem, Sprint
from sqlmodel import Session

from services.contracts.manifest import ALLOWED_ARTIFACT_EXTENSIONS
from services.evidence import touched
from services.loop.worker.prompt_budget import Section
from services.planning import arch_author, spec_planning
from services.tools import code_graph, developer_tools

logger = setup_logger("fabrique-task-worker")

SECTION_NAME = "related_code"
PRIORITY = 3
ARCHITECTURE, REWORK, TASK_TEXT = "architecture", "rework", "task_text"
TASK_NAMES = "task_names"
MAX_TEXT_SEEDS = 20
_PATH = re.compile(r"[\w.\-]+(?:/[\w.\-]+)+|[\w\-]+\.[A-Za-z0-9]{1,8}\b")


def task_paths(item: BacklogItem) -> list[str]:
    """File-like names in the task's title and description."""
    paths: list[str] = []
    for match in _PATH.finditer(f"{item.title or ''}\n{item.description or ''}"):
        # A sentence's closing period is not part of the name.
        path = match.group(0).removeprefix("./").rstrip(".")
        looks_like_file = "/" in path or any(
            path.lower().endswith(e) for e in ALLOWED_ARTIFACT_EXTENSIONS
        )
        if looks_like_file and path not in paths:
            paths.append(path)
    return paths


def module_paths(arch: dict[str, Any], covers: list[str]) -> list[str]:
    """The paths of the modules covering any of *covers* (criteria ids, or
    the requirement ids they belong to: ``R1.2`` names ``R1`` too)."""
    wanted = set(covers) | {c.split(".")[0] for c in covers}
    paths: list[str] = []
    for module in arch.get("modules") or []:
        if not isinstance(module, dict) or not wanted & set(module.get("covers") or []):
            continue
        path = module.get("path")
        if isinstance(path, str) and path.strip() and path.strip() not in paths:
            paths.append(path.strip())
    return paths


def architecture_for(
    session: Session, item: BacklogItem
) -> tuple[dict[str, Any] | None, int | None]:
    """The approved architecture that holds for the task's sprint, as its
    specification sees it, and its id; ``(None, None)`` without one."""
    sprint = session.get(Sprint, item.sprint_id)
    if sprint is None or sprint.specification_id is None:
        return None, None
    arch = arch_author.approved_for(session, sprint.specification_id)
    if arch is None:
        return None, None
    return arch_author.content_for(session, sprint.specification_id), arch.id


def seeds_by_origin(
    session: Session, company_id: int, item_id: int
) -> dict[str, list[str]]:
    """The task's seeds per origin: its modules' paths, the files its earlier
    runs wrote and the paths its text names; ``{}`` for no such task."""
    item = session.get(BacklogItem, item_id)
    if item is None:
        return {}
    content, _arch_id = architecture_for(session, item)
    modules = module_paths(content, spec_planning.covers_of(item)) if content else []
    return {
        ARCHITECTURE: modules,
        REWORK: touched.written_by_task(session, company_id, item_id),
        TASK_TEXT: task_paths(item)[:MAX_TEXT_SEEDS],
    }


def _flatten(origins: dict[str, list[str]], keys: tuple[str, ...]) -> list[str]:
    seeds: list[str] = []
    for key in keys:
        seeds += [path for path in origins.get(key) or [] if path not in seeds]
    return seeds[: code_graph.MAX_SEEDS]


def seeds_for(session: Session, company_id: int, item_id: int) -> list[str]:
    """The task's modules' paths, then the files its earlier runs wrote (the
    sprint board's notes read these; the text's paths they take apart)."""
    return _flatten(
        seeds_by_origin(session, company_id, item_id), (ARCHITECTURE, REWORK)
    )


def related_code(
    item: dict[str, Any], agent: dict[str, Any], company_id: int | None, *, engine: Any
) -> tuple[str, dict[str, Any] | None]:
    """The ``## Related code`` section of a Developer's task (or ``""``) and
    its outcome (``code_graph.related_outcome``): for a role with the
    workspace tools, a daemon reachable and a task with seeds. The outcome
    is None only for a call with no task or company to speak of."""
    item_id = item.get("id")
    if company_id is None or item_id is None or engine is None:
        return "", None
    if settings.CODE_GRAPH_MAX_CHARS <= 0:
        return "", code_graph.omitted(code_graph.DISABLED)
    if not developer_tools.offered_to(agent.get("role")):
        return "", code_graph.omitted(code_graph.NOT_OFFERED)
    if "nats" not in developer_tools._bridge:
        return "", code_graph.omitted(code_graph.NO_DAEMON)
    architecture: dict[str, Any] | None = None
    architecture_id: int | None = None
    wording = ""
    try:
        with Session(engine) as session:
            origins = seeds_by_origin(session, company_id, item_id)
            item_row = session.get(BacklogItem, item_id)
            if item_row is not None:
                wording = f"{item_row.title or ''}\n{item_row.description or ''}"
                architecture, architecture_id = architecture_for(session, item_row)
    except Exception as exc:  # noqa: BLE001 - The prompt goes without the section.
        logger.info("No seeds for the related code of item=%s: %s", item_id, exc)
        return "", code_graph.omitted(code_graph.SEEDS_UNREADABLE)
    project = developer_tools.tool_root(company_id)
    names: dict[str, Any] | None = None
    if settings.CODE_GRAPH_TASK_NAMES and origins:
        found, names = code_graph.name_seeds(
            engine, company_id, project, wording, origins.get(TASK_TEXT) or []
        )
        origins[TASK_NAMES] = found[:MAX_TEXT_SEEDS]
    seeds = _flatten(origins, (ARCHITECTURE, REWORK, TASK_TEXT, TASK_NAMES))
    counts = {origin: len(paths) for origin, paths in origins.items()}
    if not seeds:
        outcome = code_graph.omitted(code_graph.NO_SEEDS, seeds=0, origins=counts)
        return "", {**outcome, **({"names": names} if names else {})}
    root = developer_tools.tool_root(company_id, item_id, engine=engine)
    # The project folder, never the task's worktree, and off the task's path.
    code_graph.persist_soon(
        developer_tools._request_from_thread,
        engine,
        company_id,
        project,
        architecture=architecture,
        architecture_id=architecture_id,
    )
    text, outcome = code_graph.related_outcome(
        developer_tools._request_from_thread,
        root,
        seeds,
        company_id=company_id,
        engine=engine,
        origins=counts,
        task_id=item_id if isinstance(item_id, int) else None,
        edges_root=project,
    )
    return text, {**outcome, **({"names": names} if names else {})}


def related_code_section(
    item: dict[str, Any], agent: dict[str, Any], company_id: int | None, *, engine: Any
) -> str:
    """The section's text alone (``related_code``)."""
    return related_code(item, agent, company_id, engine=engine)[0]


def section(
    item: dict[str, Any], agent: dict[str, Any], company_id: int | None, *, engine: Any
) -> Section:
    """The related code as a prompt section, with its outcome; empty without seeds."""
    text, outcome = related_code(item, agent, company_id, engine=engine)
    return Section(SECTION_NAME, text, PRIORITY, outcome=outcome)
