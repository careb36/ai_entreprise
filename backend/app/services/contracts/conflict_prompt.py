"""DevOps's merge-conflict prompt and the reading of its answer, as pure functions (issue #781).

A merge git could not make, and the daemon's deterministic resolvers could
not either, is put to the team's DevOps agent region by region. Two places
ask: the sprint's integration (``services/release/conflict_resolution.py``,
a task branch merged into ``fabrique/sprint-<id>``) and a task brought up to
date with a done task it overlaps (``services/loop/task_branch_resolution.py``,
a done task's branch merged into ``fabrique/task-<id>``, point 1). Both read
the same prompt, the same answer format and the same note, so they live here
(contracts may be imported by every context). Nothing here reads a database,
calls a model or decides: the daemon's checks decide
(``workspace.git.resolve``), and the agent's answer is a claim.

- ``prompt_for``: per conflict region, OURS, BASE and THEIRS with a few lines
  around it, the tasks' titles and, first, the company's resolver procedures
  (``procedures_text``).
- ``parse``: each file's region texts in order and the lines it names as
  dropped, or why the answer cannot be used (a refusal, a missing or extra
  block); never a partial answer.
- ``claim_of`` / ``observed_of``: what the note keeps of the proposal (capped)
  and, in a separate field, of the daemon's report.
- ``status_of``: ``committed`` only with the daemon's commit; ``needs_person``
  when the daemon held it (named drops), else ``checks_failed``.
"""

from __future__ import annotations

import re
from typing import Any

from services.contracts import lock_files

PROMPT_MAX_CHARS = 60_000
REFUSE = "REFUSE:"
# What a note keeps of the proposed region texts, all files together.
CLAIM_MAX_CHARS = 20_000
MAX_DROPS = 200
# What the prompt carries of the company's resolver procedures, all together.
PROCEDURES_MAX_CHARS = 3000
_DROP = re.compile(
    r"^=== (?P<path>\S+) drop (?P<side>ours|theirs)\n(?P<lines>.*?)"
    r"^=== because (?P<reason>[^\n]+?)[ \t]*$",
    re.DOTALL | re.MULTILINE,
)
_BLOCK = re.compile(
    r"^=== (?P<path>\S+) region (?P<n>\d+)\n(?P<text>.*?)^=== end\s*$",
    re.DOTALL | re.MULTILINE,
)

# What OURS and the merge's target are, per place that asks.
SPRINT_SIDES = {
    "into": "the sprint branch",
    "ours": "what the sprint branch holds, from tasks merged before",
}
TASK_SIDES = {
    "into": "this task's own branch, to bring it up to date before it delivers",
    "ours": "what this task's branch holds: its own work so far",
}

PROMPT = """You are the team's DevOps engineer. Merging task branch {branch} into
{into} stopped at a conflict. For each conflict region below you see
OURS ({ours}), BASE (the common
ancestor) and THEIRS (the task branch), with a few lines around it.

Write the text each region becomes. Keep the work of both sides: every line
OURS or THEIRS added relative to BASE must still be there, combined so the code
works. Do not change anything outside the regions; the platform keeps the rest
of each file as git merged it and checks your answer (no conflict markers, the
file parses, the text outside the regions is git's merge, no test is removed,
no line either side added is lost). If a line one side added truly cannot be
kept, name it in a drop block with the reason: the platform then commits
nothing and a person decides with your proposal in view. If the two sides
cannot both be kept, or you are unsure, answer only with a line
"REFUSE: <why>" and a person decides.

Answer with one block per region, in this exact form and nothing else:

=== <path> region <number>
<the region's new text>
=== end

and, only for a line you drop, one block per reason:

=== <path> drop <ours or theirs>
<each dropped line, exactly as that side wrote it>
=== because <why it cannot be kept>

The tasks: {tasks}

{regions}
"""


def _asked(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The files an agent answers for: every conflicted one but the lock files."""
    return [s for s in stages if not lock_files.is_lock_file(s.get("path"))]


def _regions_text(stages: list[dict[str, Any]]) -> str:
    parts = []
    for stage in _asked(stages):
        for n, region in enumerate(stage.get("regions") or [], start=1):
            parts.append(
                f"## {stage['path']} region {n}\n"
                f"--- before ---\n{region.get('before', '')}\n"
                f"--- OURS ---\n{region.get('ours', '')}"
                f"--- BASE ---\n{region.get('base', '')}"
                f"--- THEIRS ---\n{region.get('theirs', '')}"
                f"--- after ---\n{region.get('after', '')}\n"
            )
    return "\n".join(parts)


def resolvable(conflict: dict[str, Any] | None) -> bool:
    """Whether the conflict report carries every file's regions, none left out.

    A lock file is nobody's to answer (``lock_files``): the others are asked
    about only when the daemon says it regenerates each one afterwards."""
    stages = (conflict or {}).get("stages")
    files = (conflict or {}).get("files") or []
    if not stages or not files or len(stages) != len(files):
        return False
    waiting = {
        n["path"]
        for n in lock_files.notes_of(conflict)
        if n.get("state") == lock_files.WAITING
    }
    locks = [s["path"] for s in stages if lock_files.is_lock_file(s.get("path"))]
    if any(path not in waiting for path in locks) or len(locks) == len(stages):
        return False
    return all(
        s.get("regions") and not s.get("left_out") and not s.get("truncated")
        for s in stages
        if s.get("path") not in waiting
    )


def procedures_text(procedures: list[Any]) -> str:
    """The procedures (each with ``title``, ``version``, ``body``) as the
    prompt's opening section, or ``""``."""
    if not procedures:
        return ""
    body = "\n\n".join(f"### {p.title} (v{p.version})\n{p.body}" for p in procedures)
    return (
        "## Company procedures for resolving conflicts\n"
        "Rules this company adopted for this work. Follow them; the platform's "
        "checks below still decide.\n\n" + body
    )[:PROCEDURES_MAX_CHARS] + "\n\n"


def prompt_for(
    conflict: dict[str, Any],
    tasks: list[dict[str, Any]] | None,
    procedures: str = "",
    sides: dict[str, str] | None = None,
) -> str:
    """The DevOps prompt for *conflict*; the task titles name what each side is
    for; *sides* says what the merge is into (``SPRINT_SIDES`` by default)."""
    titles = "; ".join(
        f"#{t.get('task_id')} {t.get('title')}" for t in (tasks or []) if t.get("title")
    )
    return (
        procedures
        + PROMPT.format(
            branch=conflict.get("branch") or "the task branch",
            tasks=titles or "(not recorded)",
            regions=_regions_text(conflict.get("stages") or []),
            **(sides or SPRINT_SIDES),
        )
    )[:PROMPT_MAX_CHARS]


def _drops(text: str, paths: set[str]) -> tuple[dict[str, list[dict]], str | None]:
    """The lines the answer names as dropped, per file, or a reason it cannot be used."""
    drops: dict[str, list[dict]] = {}
    count = 0
    for m in _DROP.finditer(text):
        path = m.group("path")
        if path not in paths:
            return {}, f"names dropped lines in {path}, which is not in conflict"
        for line in m.group("lines").splitlines():
            if line.strip():
                count += 1
                drops.setdefault(path, []).append(
                    {
                        "side": m.group("side"),
                        "line": line,
                        "reason": m.group("reason").strip()[:500],
                    }
                )
    if count > MAX_DROPS:
        return {}, f"names more than {MAX_DROPS} dropped lines"
    return drops, None


def parse(text: str, stages: list[dict[str, Any]]) -> tuple[list[dict], str | None]:
    """``(files, None)`` with each file's region texts in order, or ``([], why)``.

    Every region of every conflicted file must be answered exactly once; a
    refusal, a missing or extra block is a reason, never a partial answer. A
    file's ``drops`` are the lines the answer names as dropped (a claim the
    daemon matches against what it observes lost).
    """
    stages = _asked(stages)
    stripped = (text or "").strip()
    if stripped.upper().startswith(REFUSE):
        return [], "the resolver refused: " + stripped[len(REFUSE) :].strip()[:300]
    drops, why = _drops(text or "", {s["path"] for s in stages})
    if why:
        return [], why
    answers: dict[tuple[str, int], str] = {}
    for m in _BLOCK.finditer(text or ""):
        key = (m.group("path"), int(m.group("n")))
        if key in answers:
            return [], f"region {key[1]} of {key[0]} answered twice"
        answers[key] = m.group("text")
    files = []
    for stage in stages:
        count = len(stage.get("regions") or [])
        texts = [answers.pop((stage["path"], n), None) for n in range(1, count + 1)]
        if any(t is None for t in texts):
            return [], f"not every region of {stage['path']} was answered"
        entry = {"path": stage["path"], "regions": texts}
        if drops.get(stage["path"]):
            entry["drops"] = drops[stage["path"]]
        files.append(entry)
    if answers:
        return [], "answers for regions that are not in conflict"
    return files, None


def claim_of(files: list[dict[str, Any]]) -> dict[str, Any]:
    """What the resolver proposed, kept apart from what the daemon observed.

    Region texts are kept up to ``CLAIM_MAX_CHARS`` all together; past it a
    text is ``None`` and ``truncated`` says so. The named drops are kept whole.
    """
    budget, truncated, kept = CLAIM_MAX_CHARS, False, []
    for entry in files:
        texts = []
        for text in entry.get("regions") or []:
            if len(text) <= budget:
                texts.append(text)
                budget -= len(text)
            else:
                texts.append(None)
                truncated = True
        kept.append({"path": entry["path"], "regions": texts})
    drops = [
        {"path": entry["path"], **drop}
        for entry in files
        for drop in entry.get("drops") or []
    ]
    return {"files": kept, "drops": drops, "truncated": truncated}


def observed_of(report: dict[str, Any]) -> dict[str, Any]:
    """The daemon's report as the note keeps it: observations only."""
    keys = ("lost", "outside_unchanged", "tests", "dropped", "named_not_lost")
    locks = lock_files.notes_of(report)  # Regenerated by the daemon, or why not.
    return {
        **({"lock_files": locks} if locks else {}),
        "commit": report.get("commit"),
        "held": bool(report.get("held")),
        "problems": report.get("problems") or [],
        "file_checks": [
            {
                "path": f.get("path"),
                "ok": f.get("ok"),
                "problems": f.get("problems"),
                **{k: f[k] for k in keys if k in f},
            }
            for f in report.get("files") or []
        ],
    }


def status_of(report: dict[str, Any]) -> str:
    """``committed`` only with the daemon's commit; ``needs_person`` when it held the resolution."""
    if report.get("ok") and report.get("commit"):
        return "committed"
    return "needs_person" if report.get("held") else "checks_failed"


__all__ = [
    "CLAIM_MAX_CHARS",
    "PROMPT",
    "REFUSE",
    "SPRINT_SIDES",
    "TASK_SIDES",
    "claim_of",
    "observed_of",
    "parse",
    "procedures_text",
    "prompt_for",
    "resolvable",
    "status_of",
]
