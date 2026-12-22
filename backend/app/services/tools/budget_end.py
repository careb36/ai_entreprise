"""The tool loop's last request, once its rounds are spent (issue #938).

The last request keeps the ``tools`` list every round sent and adds
``tool_choice: "none"``, so the model must answer in text while the request
keeps the prefix the provider has cached (DeepSeek's context cache matches a
request from its first byte, and the tool schemas are part of it; idea after
DeepSeek Harness, MIT). Dropping the tools instead made the longest request of
the loop a full cache miss.

A model that still calls tools despite ``"none"`` gets none run: ``drop_calls``
removes the calls from its answer and returns their names, which the loop
records as ``tool_loop.calls_after_budget`` (the backend's own observation).
An answer with no text left is no deliverable (``CALL_AFTER_BUDGET``).
"""

from __future__ import annotations

from typing import Any

TOOL_CHOICE_NONE = "none"
CALL_AFTER_BUDGET = "the model's last answer called tools after the tool budget ran out"


def drop_calls(result: dict[str, Any]) -> list[str]:
    """The names of the tool calls in *result*'s answer, removed from it in place."""
    try:
        message = result["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return []
    if not isinstance(message, dict) or not message.get("tool_calls"):
        return []
    calls = message.pop("tool_calls")
    names = []
    for call in calls if isinstance(calls, list) else []:
        function = call.get("function") if isinstance(call, dict) else None
        names.append(str((function or {}).get("name") or "?"))
    return names
