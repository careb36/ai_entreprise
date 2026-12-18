"""A tool result over its budget: its head and tail shown, the whole text kept.

Every toolbox used to cut a long result after its first
``result_max_chars`` characters, so the end of a test run (the summary, the
stack trace) was lost and only the sha256 of the whole text was recorded.
``fit`` now shows the head and the tail within the same budget, joined by
``[...]``, and ends with a notice naming a handle. The whole text, as the
model would have seen it (an MCP server's secrets already masked, a read
already redacted), is kept here, in the backend's memory, for the turn's
tool loop (``run_scope``, opened by ``mcp_tools.chat_with_tools``), keyed by
the run, the call's sequence number and the text's sha256.
``results__read(handle, offset, length)`` gives any part of it back, bounded
per call, and only to the same loop. The text was written by the backend, so
what it holds is an observation; it never goes to the user's disk or through
the daemon.

The store is bounded: ``TOOL_RESULT_SPILL_MAX_CHARS`` characters in all (0
turns it off), the oldest entries dropped first, nothing older than
``TTL_SECONDS``, and a loop's entries dropped when the loop ends. When the
text cannot be kept (no loop, the store off, a text larger than the store)
the result is cut as before, head only, and the observation keeps the
sha256 of the whole text all the same.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import logging
import math
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from config import settings

logger = logging.getLogger("fabrique-task-worker")

SERVER = "results"
READ_TOOL = f"{SERVER}__read"
CUT_MARK = "\n[result cut here]"
GAP = "\n\n[...]\n\n"
# How long a kept text may live even if its loop never closed.
TTL_SECONDS = 3600
# Room a ``results__read`` reply keeps for its first and last lines.
READ_FRAME_CHARS = 200

READ_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": READ_TOOL,
        "description": (
            "Read part of a tool result that was too long and was shown cut "
            "(its notice names the handle). Only results of this task's tool "
            "calls. Offset and length are in characters; each call returns at "
            "most the tool result budget."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "handle": {"type": "string", "description": "From the notice."},
                "offset": {"type": "integer", "minimum": 0},
                "length": {"type": "integer", "minimum": 1},
            },
            "required": ["handle"],
        },
    },
}


def _sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def enabled() -> bool:
    return settings.TOOL_RESULT_SPILL_MAX_CHARS > 0


# -- head and tail ----------------------------------------------------------
# Ported from DeepSeek Harness (MIT licence, Copyright (c) 2026 DeepSeek):
# packages/spill/spill-policy/src/retention.ts (``fitText``, ``retainContent``)
# and src/index.ts (``bound``), for text only. Python strings are code
# points, so the surrogate-pair guard of ``textSlice`` is not needed.


def _fit_end(text: str, budget: int, tail: bool, price: Callable[[str], int]) -> str:
    """The longest head (or tail) of *text* whose price fits *budget*;
    *price* must grow with the length."""
    low, high = 0, len(text)
    while low < high:
        middle = math.ceil((low + high) / 2)
        candidate = text[len(text) - middle :] if tail else text[:middle]
        if price(candidate) <= budget:
            low = middle
        else:
            high = middle - 1
    if not low:
        return ""
    return text[len(text) - low :] if tail else text[:low]


def retain(
    text: str, budget: int, price: Callable[[str], int] = len
) -> tuple[str, str, int]:
    """The head and tail of *text* kept within *budget* (each end gets half,
    the head the odd unit), and how many characters fall between them."""
    if price(text) <= budget:
        return text, "", 0
    head = _fit_end(text, math.ceil(budget / 2), False, price)
    tail = _fit_end(text[len(head) :], budget // 2, True, price)
    return head, tail, len(text) - len(head) - len(tail)


def notice(omitted: int, total: int, handle: str, sha256: str) -> str:
    return (
        f"(Omitted {omitted} of {total} characters. The whole result is kept as "
        f"handle {handle} (sha256 {sha256[:12]}…): call {READ_TOOL} with that "
        "handle, an offset and a length to read any part of it.)"
    )


def bound(text: str, budget: int, handle: str, sha256: str) -> str:
    """*text* within *budget* characters: head, ``[...]``, tail and the
    notice. Raises ``ValueError`` when even the notice does not fit."""
    worst = notice(len(text), len(text), handle, sha256)
    if len(worst) > budget:
        raise ValueError("the notice alone is over the result budget")
    reserved = len(GAP) + len("\n\n" + worst)
    head, tail, omitted = retain(text, max(0, budget - reserved))
    footer = notice(omitted, len(text), handle, sha256)
    if not head and not tail:
        return footer
    return f"{head}{GAP}{tail}\n\n{footer}"


# -- the store --------------------------------------------------------------


@dataclass
class Entry:
    text: str
    sha256: str
    created: float


class Store:
    """Kept texts by (run, handle), oldest dropped first past the bound."""

    def __init__(self) -> None:
        self._entries: OrderedDict[tuple[str, str], Entry] = OrderedDict()
        self._chars = 0
        self._lock = threading.Lock()

    def put(self, run: str, handle: str, text: str, sha256: str) -> None:
        limit = settings.TOOL_RESULT_SPILL_MAX_CHARS
        if limit <= 0 or len(text) > limit:
            raise ValueError("the result is larger than the store")
        with self._lock:
            self._expire()
            self._entries[(run, handle)] = Entry(text, sha256, time.monotonic())
            self._chars += len(text)
            while self._chars > limit and self._entries:
                _key, old = self._entries.popitem(last=False)
                self._chars -= len(old.text)

    def get(self, run: str, handle: str) -> Entry | None:
        with self._lock:
            self._expire()
            return self._entries.get((run, handle))

    def drop_run(self, run: str) -> None:
        with self._lock:
            for key in [k for k in self._entries if k[0] == run]:
                self._chars -= len(self._entries.pop(key).text)

    def _expire(self) -> None:
        cutoff = time.monotonic() - TTL_SECONDS
        while self._entries:
            key, entry = next(iter(self._entries.items()))
            if entry.created >= cutoff:
                break
            del self._entries[key]
            self._chars -= len(entry.text)

    def __len__(self) -> int:
        return len(self._entries)


STORE = Store()


@dataclass
class _Run:
    key: str = field(default_factory=lambda: uuid.uuid4().hex)
    calls: int = 0


_current: contextvars.ContextVar[_Run | None] = contextvars.ContextVar(
    "tool_result_run", default=None
)


@contextlib.contextmanager
def run_scope() -> Iterator[str]:
    """One tool loop: the results cut inside it are kept until it ends."""
    run = _Run()
    token = _current.set(run)
    try:
        yield run.key
    finally:
        _current.reset(token)
        STORE.drop_run(run.key)


# -- what the toolboxes call ------------------------------------------------


def fit(text: str, max_chars: int, observation: dict[str, Any]) -> str:
    """*text* as the model sees it: whole when it fits *max_chars*; else head
    and tail with a handle (``spill`` on the observation), or, when it cannot
    be kept, the head alone as before. ``truncated`` is set either way."""
    if len(text) <= max_chars:
        return text
    observation["truncated"] = True
    run, sha256 = _current.get(), _sha256(text)
    try:
        if run is None:
            raise LookupError("no tool loop to keep the result for")
        run.calls += 1
        handle = f"r{run.calls}-{sha256[:12]}"
        shown = bound(text, max_chars, handle, sha256)
        STORE.put(run.key, handle, text, sha256)
    except (LookupError, ValueError) as exc:
        # No tool loop, or too large to keep: the cut as before.
        logger.debug("Tool result not kept: %s", exc)
        return text[:max_chars] + CUT_MARK
    except Exception:  # A fault in keeping never fails the tool call.
        logger.exception("Keeping a tool result failed; the result is cut")
        return text[:max_chars] + CUT_MARK
    observation["spill"] = {
        "handle": handle,
        "sha256": sha256,
        "chars": len(text),
        "shown_chars": len(shown),
    }
    return shown


def is_read(tool_call: dict[str, Any]) -> bool:
    return str((tool_call.get("function") or {}).get("name") or "") == READ_TOOL


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def read_call(
    tool_call: dict[str, Any], round_no: int, max_chars: int
) -> tuple[dict[str, Any], str]:
    """``results__read``: the observation and the text for the model."""
    raw = (tool_call.get("function") or {}).get("arguments")
    try:
        arguments = (json.loads(raw) if isinstance(raw, str) else raw) or {}
        if not isinstance(arguments, dict):
            raise TypeError("arguments must be an object")
    except (ValueError, TypeError):
        arguments = {"_raw": str(raw)[:500]}
    handle = str(arguments.get("handle") or "")[:100]
    offset = max(0, _int(arguments.get("offset"), 0))
    room = max(1, max_chars - READ_FRAME_CHARS)
    length = min(max(1, _int(arguments.get("length"), room)), room)
    run = _current.get()
    entry = STORE.get(run.key, handle) if run is not None and handle else None
    observation: dict[str, Any] = {
        "server": SERVER,
        "tool": "read",
        "arguments": json.loads(json.dumps(arguments, default=str)),
        "round": round_no,
        "is_error": entry is None,
        "duration_ms": 0,
        "read_only": True,
        "truncated": False,
    }
    if entry is None:
        observation["reason"] = "unknown handle"
        text = (
            f"Error: no kept result {handle!r} in this task's tool calls. A cut "
            "result's notice names its handle."
        )
    else:
        part = entry.text[offset : offset + length]
        end = offset + len(part)
        total = len(entry.text)
        text = f"[{handle}: characters {offset}–{end} of {total}]\n{part}"
        if end < total:
            text += f"\n[{total - end} characters follow; call {READ_TOOL} with offset={end}]"
        observation["spill_read"] = {
            "handle": handle,
            "offset": offset,
            "end": end,
            "chars": total,
            "sha256": entry.sha256,
        }
    observation.update(result_sha256=_sha256(text), result_chars=len(text))
    return observation, text
