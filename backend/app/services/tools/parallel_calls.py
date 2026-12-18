"""A round's tool calls, the safe ones side by side (issue #934).

A model often asks for several independent reads in one answer; run one by
one, each waits for the last. ``run_round`` runs them in groups, in the
model's order: consecutive calls the platform classifies as
concurrency-safe form one group, run in a pool of at most
``TOOL_CALLS_MAX_PARALLEL`` threads; every other call is a group of its own
and a barrier, run alone after the group before it finished. The results
come back in the model's order whatever order they finished in, so the
history, the observations and the repeat guard see what they saw before.
``1`` runs every call alone, as before.

What is concurrency-safe is La Fabrique's own knowledge, never the server's
word (``concurrency_safe``):

- the built-in reads: ``workspace__list``, ``read``, ``search`` and
  ``find_file``, the research tools, the record tools (``board__*``) and
  ``results__read``, which change nothing (the research fetches go to
  allowed hosts only, as alone);
- an MCP tool the company lists as read-only for its server
  (``readOnlyTools``, ``mcp_tools.Toolbox.concurrency_safe``). A
  ``readOnlyHint`` annotation is the server's claim and does not count.

A name the model did not give exactly (an alias, a missing prefix) is not
classified: it runs alone. Each thread runs in a copy of the caller's
context, so the run's result store (``result_spill.run_scope``) is the same.

The grouping is DeepSeek Harness's parallel tool-call execution (MIT
licence, Copyright (c) 2026 DeepSeek),
``.agents/notes/implemented/feature/2026-07-10-parallel-tool-call-execution.md``:
a per-call classifier that fails closed, exclusive calls as barriers, a
bounded rolling pool and results committed in model order.
"""

from __future__ import annotations

import contextvars
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from config import settings

# The built-in tools that only read, by exact name, and the reserved
# servers whose every tool only reads.
SAFE_TOOLS = frozenset(
    {
        "workspace__list",
        "workspace__read",
        "workspace__search",
        "workspace__find_file",
        "results__read",
    }
)
SAFE_SERVERS = frozenset({"research", "board"})


def _name(call: dict[str, Any]) -> str:
    return str(((call.get("function") or {}).get("name")) or "")


def concurrency_safe(toolbox: Any, call: dict[str, Any]) -> bool:
    """Whether *call* may run beside other safe calls. Fails closed."""
    name = _name(call)
    if name in SAFE_TOOLS or name.partition("__")[0] in SAFE_SERVERS:
        return True
    for box in (toolbox, getattr(toolbox, "mcp", None)):
        check = getattr(box, "concurrency_safe", None)
        if callable(check) and check(name):
            return True
    return False


def run_round(
    toolbox: Any,
    calls: list[dict[str, Any]],
    run_one: Callable[[dict[str, Any]], Any],
    max_parallel: int | None = None,
) -> list[Any]:
    """``run_one(call)`` for every call, safe neighbours side by side; the
    results in the model's order."""
    limit = settings.TOOL_CALLS_MAX_PARALLEL if max_parallel is None else max_parallel
    results: list[Any] = [None] * len(calls)
    batch: list[int] = []

    def flush() -> None:
        if len(batch) == 1 or limit <= 1:
            for index in batch:
                results[index] = run_one(calls[index])
        elif batch:
            with ThreadPoolExecutor(
                max_workers=min(limit, len(batch)), thread_name_prefix="tool-call"
            ) as pool:
                futures = [
                    (
                        index,
                        pool.submit(
                            contextvars.copy_context().run, run_one, calls[index]
                        ),
                    )
                    for index in batch
                ]
                for index, future in futures:
                    results[index] = future.result()
        batch.clear()

    for index, call in enumerate(calls):
        if concurrency_safe(toolbox, call):
            batch.append(index)
            continue
        flush()
        results[index] = run_one(call)
    flush()
    return results
