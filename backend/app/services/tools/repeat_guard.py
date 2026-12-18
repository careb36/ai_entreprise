"""The same tool call repeated with the same arguments in one tool loop.

A model that calls ``workspace__search`` with the same pattern again and
again is not making progress, and every call spends a round. The guard
counts, inside one ``mcp_tools.chat_with_tools`` loop, how many calls in a
row had the same tool name and the same arguments (compared after a deep
key sort, so key order does not matter). At each count in
``TOOL_REPEAT_THRESHOLDS`` (``3,5,8``) it returns a reminder: a short one at
the first, a detailed one naming the tool, the count and the arguments
(bounded) after. The loop appends it to that call's result, the newest
message, and never edits an older one, so the prefix a provider caches is
unchanged.

It is advisory: it never refuses or changes a call. A call to a polling
tool (``RESTART_AFTER``: waits and polls, which observe changing state)
that succeeds ends the run without counting; a call in ``EXCLUDE`` neither
counts nor ends it. The loop records what it counted, ``repeat_chain`` on
``tool_loop`` (the longest run and every reminder given): the backend's own
count, an observation.

Ported from DeepSeek Harness, packages/guard/repeat-tool-reminder/src/index.ts
(MIT licence, Copyright (c) 2026 DeepSeek): the deep key sort, the gentle then
detailed reminders at [3, 5, 8], the restart and exclude patterns and the
bounded argument preview.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
from typing import Any

from config import settings

logger = logging.getLogger("fabrique-task-worker")

DEFAULT_THRESHOLDS = (3, 5, 8)
# Tools that observe changing state: a successful call ends the run.
RESTART_AFTER = ("*__wait*", "*__poll*")
# Tools that neither count nor end a run.
EXCLUDE: tuple[str, ...] = ()
PREVIEW_CHARS = 500

# Copyright (c) 2026 DeepSeek (MIT): the reminder texts of repeat-tool-reminder.
GENTLE_REMINDER = (
    "You are repeating the exact same tool call with identical arguments. "
    "Carefully analyze the previous result before calling again: if the task is "
    "not complete, try a different approach or different arguments instead of "
    "repeating the call."
)


def detailed_reminder(tool: str, count: int, arguments: str) -> str:
    return (
        "Repeated tool call detected:\n"
        f"- tool: {tool}\n"
        f"- consecutive_calls: {count}\n"
        f"- arguments: {arguments}\n"
        "The repeated calls are not making progress. Do not call this tool with "
        "these exact arguments again. Inspect the latest result and choose a "
        "different action, different arguments, or finish the task if enough "
        "evidence has been gathered."
    )


# Copyright (c) 2026 DeepSeek (MIT): ``sortJsonValue`` and ``canonicalize``.
def _sorted(value: Any) -> Any:
    if isinstance(value, list):
        return [_sorted(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _sorted(value[k]) for k in sorted(value, key=str)}
    return value


def canonical(arguments: Any) -> str:
    """The arguments as one string, keys sorted at every depth."""
    return json.dumps(
        _sorted(arguments), separators=(",", ":"), ensure_ascii=False, default=str
    )


# Copyright (c) 2026 DeepSeek (MIT): ``previewArguments``.
def preview(text: str, cap: int = PREVIEW_CHARS) -> str:
    """The canonical arguments as quoted in a reminder; the count always
    compares the whole string."""
    if len(text) <= cap:
        return text
    return f"{text[:cap]}… (+{len(text) - cap} more chars)"


def thresholds(raw: str | None = None) -> tuple[int, ...]:
    """``TOOL_REPEAT_THRESHOLDS`` read: whole numbers of 2 or more, sorted;
    anything else is left out with a warning. Empty: the guard is off."""
    raw = settings.TOOL_REPEAT_THRESHOLDS if raw is None else raw
    values: set[int] = set()
    for part in str(raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part)
        except ValueError:
            value = 0
        if value < 2:
            logger.warning("TOOL_REPEAT_THRESHOLDS: %r left out (not >= 2)", part)
            continue
        values.add(value)
    return tuple(sorted(values))


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def _arguments(tool_call: dict[str, Any]) -> Any:
    raw = (tool_call.get("function") or {}).get("arguments")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw  # Malformed: compared as the text it was.
    return raw if raw is not None else {}


class RepeatGuard:
    """One loop's run of identical calls."""

    def __init__(self, levels: tuple[int, ...] | None = None) -> None:
        self.levels = thresholds() if levels is None else tuple(sorted(set(levels)))
        self._key: str | None = None
        self._count = 0
        self.longest: dict[str, Any] = {"count": 0}
        self.reminders: list[dict[str, Any]] = []

    def observe(
        self, tool_call: dict[str, Any], is_error: bool, round_no: int
    ) -> tuple[int, str]:
        """Count one call the model made; the run's length and the reminder
        to append to its result ("" when none)."""
        if not self.levels:
            return 0, ""
        name = str((tool_call.get("function") or {}).get("name") or "")
        if not is_error and _matches(name, RESTART_AFTER):
            self._key, self._count = None, 0
            return 0, ""
        if _matches(name, EXCLUDE):
            return 0, ""
        text = canonical(_arguments(tool_call))
        key = json.dumps([name, text])
        self._count = self._count + 1 if key == self._key else 1
        self._key = key
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if self._count > self.longest["count"]:
            self.longest = {
                "count": self._count,
                "tool": name[:200],
                "round": round_no,
                "arguments_sha256": digest,
            }
        if self._count not in self.levels:
            return self._count, ""
        gentle = self._count == self.levels[0]
        self.reminders.append(
            {
                "round": round_no,
                "tool": name[:200],
                "count": self._count,
                "level": "gentle" if gentle else "detailed",
                "arguments_sha256": digest,
            }
        )
        if gentle:
            return self._count, GENTLE_REMINDER
        return self._count, detailed_reminder(name[:200], self._count, preview(text))

    def record(self) -> dict[str, Any] | None:
        """``repeat_chain`` for ``tool_loop``: only when a call was repeated."""
        if self.longest["count"] < 2:
            return None
        return {
            "longest": dict(self.longest),
            "reminders": list(self.reminders),
            "thresholds": list(self.levels),
        }
