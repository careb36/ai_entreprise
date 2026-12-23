"""What the validators answer to odd input, to hold their texts still.

``refusal_texts.json`` keeps the answers of the version before refusals had
codes (main at 730ebf6d, issue #1010): the code is beside ``detail``, never
instead of it. Each case sends every value of ``ODD`` through one place of a
request. Regenerate the file only when a sentence is meant to change.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from services.contracts import (
    routine_variables,
    run_window,
    task_filters,
    workflow_plan,
    workflow_validation,
)
from services.loop import workflow_definitions
from services.models import routing_policy
from services.platform import standard_exceptions

ODD: tuple[Any, ...] = (
    None,
    True,
    0,
    -3,
    float("nan"),
    "",
    "a b",
    "\ud800",
    "{q}",
    "x" * 600,
    ["a", "b"],
    [{"a": 1}],
    {"a": [1]},
)
STEPS = [
    {"key": "make", "type": "produce", "after": []},
    {"key": "check", "type": "verify", "after": ["make"]},
    {"key": "read", "type": "review", "after": ["check"], "config": {}},
]


def _graph(**changes: Any) -> dict[str, Any]:
    return {"name": "w", "version": 1, "lifecycle": "work", "steps": STEPS, **changes}


def _step(index: int, **changes: Any) -> dict[str, Any]:
    steps = [dict(s) for s in STEPS]
    steps[index].update(changes)
    return _graph(steps=steps)


def _more(*steps: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return _graph(steps=[*STEPS, *steps], **changes)


def _listed(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [*result["refusals"], *(result.get("notes") or [])]


def _checked(graph: Any) -> list[dict[str, Any]]:
    return _listed(workflow_validation.validate(graph))


def _planned(graph: Any) -> list[dict[str, Any]]:
    kept = workflow_validation.validate(graph)["definition"]
    return _listed(workflow_plan.plan(kept)) if kept else []


def _condition(value: Any, field: str = "status", op: str = "eq") -> dict[str, Any]:
    return {"and": [{"field": field, "op": op, "value": value}]}


# A request that is refused as a whole raises; a definition's reasons are a list.
RAISES: dict[str, tuple[Callable[[Any], Any], Callable[[Any], Any]]] = {
    "filter": (task_filters.parse_filter, lambda v: v),
    "filter.member": (task_filters.parse_filter, lambda v: {"and": [v]}),
    "filter.members": (task_filters.parse_filter, lambda v: {"or": v}),
    "filter.field": (task_filters.parse_filter, lambda v: {"field": v, "value": 1}),
    "filter.op": (
        task_filters.parse_filter,
        lambda v: {"field": "status", "op": v, "value": "todo"},
    ),
    "filter.status": (task_filters.parse_filter, _condition),
    "filter.count": (
        task_filters.parse_filter,
        lambda v: _condition(v, "rework_count", "gte"),
    ),
    "filter.in": (task_filters.parse_filter, lambda v: _condition(v, op="in")),
    "filter.risk": (
        task_filters.parse_filter,
        lambda v: _condition(v, "risk_tier", "gte"),
    ),
    "filter.order": (task_filters.parse_order, lambda v: v),
    "filter.many": (task_filters.parse_filter, lambda v: {"and": [_condition(v)] * 60}),
    "view.name": (task_filters.parse_settings, lambda v: {"name": v}),
    "view.group": (task_filters.parse_settings, lambda v: {"name": "n", "group_by": v}),
    "routing": (routing_policy.validate, lambda v: v),
    "routing.bands": (routing_policy.validate, lambda v: {"bands": v}),
    "routing.band": (routing_policy.validate, lambda v: {"bands": {str(v): "m"}}),
    "routing.value": (routing_policy.validate, lambda v: {"bands": {"low": v}}),
    "definition": (workflow_definitions.name_and_lifecycle, lambda v: v),
    "definition.name": (
        workflow_definitions.name_and_lifecycle,
        lambda v: _graph(name=v),
    ),
    "definition.reserved": (
        workflow_definitions.name_and_lifecycle,
        lambda v: _graph(name="fabrique.x", lifecycle=v),
    ),
    "definition.lifecycle": (
        workflow_definitions.name_and_lifecycle,
        lambda v: _graph(lifecycle=v),
    ),
    "exception.reason": (
        lambda v: standard_exceptions._clean(v, "reason", (10, 500)),
        lambda v: v if isinstance(v, str) else None,
    ),
    "window.date": (
        run_window.validate,
        lambda v: {
            "timezone": "UTC",
            "preset": "provider_off_peak:deepseek",
            "holidays": {"dates": [v]},
        },
    ),
    "variable.default": (
        routine_variables.validate,
        lambda v: [{"name": "n", "options": ["a"], "default": v}],
    ),
}
LISTS: dict[str, tuple[Callable[[Any], Any], Callable[[Any], Any]]] = {
    "graph": (_checked, lambda v: v),
    **{
        f"graph.{key}": (_checked, lambda v, key=key: _graph(**{key: v}))
        for key in ("name", "version", "lifecycle", "applies_to", "limits", "other")
    },
    "graph.kind": (_checked, lambda v: _graph(applies_to={"kind": v})),
    "graph.limit": (_checked, lambda v: _graph(limits={"max_reworks": v})),
    "graph.counting": (_checked, lambda v: _graph(limits={"rework_counting": v})),
    "graph.unknown_limit": (_checked, lambda v: _graph(limits={str(v): 1})),
    "graph.sprint": (_checked, lambda v: _graph(lifecycle="sprint_close")),
    "graph.after_done": (_checked, lambda v: _graph(lifecycle="after_done")),
    **{
        f"step.{key}": (_checked, lambda v, key=key: _step(2, **{key: v}))
        for key in ("key", "type", "after", "config", "other")
    },
    "step.after_one": (_checked, lambda v: _step(2, after=[str(v), "read"])),
    "step.twice": (_checked, lambda v: _step(2, key="make", after=["check", "check"])),
    "step.close": (_checked, lambda v: _step(2, key="close")),
    "step.role": (_checked, lambda v: _step(2, config={"role": v})),
    "step.producer": (_checked, lambda v: _step(0, config={"producer": v})),
    "step.unknown_config": (_checked, lambda v: _step(2, config={str(v): 1})),
    "step.approver": (
        _checked,
        lambda v: _more(
            {
                "key": "ok",
                "type": "approve",
                "after": ["read"],
                "config": {"approver": v},
            }
        ),
    ),
    "steps.no_verify": (_checked, lambda v: _graph(steps=STEPS[:1])),
    "steps.before_verify": (_checked, lambda v: _step(2, after=["make"])),
    "steps.parallel": (
        _checked,
        lambda v: _more({"key": "more", "type": "produce", "after": []}),
    ),
    "steps.reviewers": (
        _checked,
        lambda v: _more({"key": "again", "type": "review", "after": ["read"]}),
    ),
    "engine.config": (_planned, lambda v: _step(2, config={"criteria": "run"})),
    "engine.second": (
        _planned,
        lambda v: _more(
            {"key": "more", "type": "produce", "after": ["read"]},
            {"key": "check2", "type": "verify", "after": ["more"]},
        ),
    ),
    "engine.notify": (
        _planned,
        lambda v: _more(
            {"key": "ok", "type": "approve", "after": ["read"]},
            {"key": "tell", "type": "notify", "after": ["ok"]},
        ),
    ),
    "engine.after_notify": (
        _planned,
        lambda v: _more(
            {"key": "tell", "type": "notify", "after": ["read"]},
            {"key": "ok", "type": "approve", "after": ["tell"]},
        ),
    ),
    "engine.join": (
        _planned,
        lambda v: _more(
            {
                "key": "arch",
                "type": "review",
                "after": ["check"],
                "config": {"role": "Architect"},
            },
            {"key": "ok", "type": "approve", "after": ["read"]},
        ),
    ),
    "engine.sprint": (
        _planned,
        lambda v: _graph(
            lifecycle="sprint_close",
            steps=[
                {"key": "a", "type": "integrate", "after": []},
                {"key": "b", "type": "integrate", "after": ["a"]},
            ],
        ),
    ),
}


def answers() -> Iterator[tuple[str, int, list[Any]]]:
    """Each case's name, the index of the odd value, and what was refused: the
    exception itself, or the listed items; nothing when the value was taken."""
    for name, (call, build) in RAISES.items():
        for index, value in enumerate(ODD):
            try:
                call(build(value))
            except ValueError as exc:  # Every refusal here is one.
                yield name, index, [exc]
    for name, (call, build) in LISTS.items():
        for index, value in enumerate(ODD):
            try:
                yield name, index, call(build(value))
            except ValueError as exc:  # Every refusal here is one.
                yield name, index, [exc]


def texts() -> dict[str, list[list[str]]]:
    """Per case, each distinct answer in the order of ``ODD``, as text."""
    out: dict[str, list[list[str]]] = {}
    for name, _, found in answers():
        said = [str(f) if isinstance(f, Exception) else f["detail"] for f in found]
        said = [t.encode("utf-8", "backslashreplace").decode() for t in said]
        if said and said not in out.setdefault(name, []):
            out[name].append(said)
    return {name: said for name, said in out.items() if said}
