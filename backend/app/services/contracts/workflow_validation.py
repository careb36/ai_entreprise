"""The workflow validator: every rule a definition must hold, each refusal
by name (``docs/WORKFLOWS.md`` §4, slice 1; issue #829).

``validate(definition, delivery_tests=...)`` returns ``valid``, the
``refusals`` (each ``{"reason", "step", "detail"}``), ``notes`` and the
``definition`` as it would be kept: in a work workflow, while the company
runs delivery tests, a ``run_tests`` step is added back between a
``produce`` and a ``verify`` that follows it directly (§3.1), and a note
says so. The engine checks the same invariants again at run time (slice 3);
until a definition can be stored (slice 2) the built-ins are the only
definitions, and the tests hold each of them to this validator.

The refusals, in the order they are checked:

- the shape: ``not_an_object``, ``unknown_field``, ``name_invalid``,
  ``version_invalid``, ``lifecycle_invalid``, ``applies_to_invalid``,
  ``steps_invalid``, ``step_invalid``, ``key_invalid``, ``key_duplicate``,
  ``close_reserved`` (the terminal guard cannot be placed), ``type_unknown``
  (the list is closed: no script, no custom type), ``type_not_allowed`` (in
  this lifecycle), ``config_invalid`` (a field the type does not allow, or a
  value outside its set: I5, I9), ``after_invalid``, ``after_unknown``,
  ``after_self`` and ``limits_invalid``, ``budget_over_ceiling`` (I7);
- the graph: ``cycle`` (the path named), ``required_missing``,
  ``before_missing`` (a step whose required predecessor type does not come
  before it), ``verify_missing`` and ``before_verify`` (I1: ``verify``
  follows every ``produce`` and only ``run_tests`` sits between them, so no
  step consumes a deliverable without a Verification), and
  ``parallel_not_allowed`` (two steps with no path between them that would
  share the worktree with a writer), and ``review_role_duplicate`` (two
  ``review`` steps naming one role: a second review is another role's,
  slice 5).

Pure, like ``workflows``. Taken from Aixle Flow (Apache 2.0), read as data
only: the cycle check that names the path and an unsatisfiable graph refused
rather than run.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from itertools import combinations
from typing import Any

from services.contracts import roles
from services.contracts.workflows import (
    ALLOWED,
    APPROVE_RULES,
    APPROVERS,
    ASSIGNEE,
    BUDGET_CEILING,
    CLOSE,
    LIFECYCLES,
    MAX_STEPS,
    NONE,
    PERSON_ONLY,
    REQUIRED,
    ROLE,
    ROLE_OR_ASSIGNEE,
    SPRINT_CLOSE,
    STEP_TYPES,
    WORK,
    WRITES,
    ancestors,
    find_cycle,
    steps_of,
)

NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
KIND = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
MAX_VERSION = 1_000_000
TOP_FIELDS = ("name", "version", "lifecycle", "applies_to", "steps", "limits")
STEP_FIELDS = ("key", "type", "after", "config")
# Per budget: the lowest value a company may set (the ceiling is shared).
LIMIT_FLOORS = {"rework": 0, "review_failures": 1}
REWORK_COUNTING = ("shared", "per_source")
RUN_TESTS_ADDED = "run_tests_added"


def _refusal(reason: str, detail: str, step: str | None = None) -> dict[str, Any]:
    return {"reason": reason, "step": step, "detail": detail}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _top(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = [
        _refusal("unknown_field", f"unknown field {name!r}")
        for name in definition
        if name not in TOP_FIELDS
    ]
    name = definition.get("name")
    if not isinstance(name, str) or not NAME.match(name):
        out.append(
            _refusal("name_invalid", "a lowercase name of at most 64 characters")
        )
    version = definition.get("version")
    if not _is_int(version) or not 1 <= version <= MAX_VERSION:
        out.append(_refusal("version_invalid", "a whole number from 1"))
    lifecycle = definition.get("lifecycle")
    if lifecycle not in LIFECYCLES:
        out.append(_refusal("lifecycle_invalid", f"one of {', '.join(LIFECYCLES)}"))
    out += _applies_to(definition.get("applies_to"), lifecycle)
    out += _limits(definition.get("limits"))
    return out


def _applies_to(value: Any, lifecycle: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, Mapping) or set(value) - {"kind"}:
        return [_refusal("applies_to_invalid", "an object with only 'kind'")]
    kind = value.get("kind")
    if kind is not None and (not isinstance(kind, str) or not KIND.match(kind)):
        return [_refusal("applies_to_invalid", "'kind' is null or a task kind")]
    if kind is not None and lifecycle == SPRINT_CLOSE:
        return [_refusal("applies_to_invalid", "a sprint workflow applies to no kind")]
    return []


def _limits(value: Any) -> list[dict[str, Any]]:
    """Budgets within the ceiling (I7). Absent: the company's settings."""
    if value is None:
        return []
    if not isinstance(value, Mapping):
        return [_refusal("limits_invalid", "an object")]
    out = []
    for name, budget in value.items():
        if name == "rework_counting":
            if budget not in REWORK_COUNTING:
                out.append(
                    _refusal(
                        "limits_invalid",
                        f"rework_counting is one of {', '.join(REWORK_COUNTING)}",
                    )
                )
        elif name not in LIMIT_FLOORS:
            out.append(_refusal("limits_invalid", f"unknown limit {name!r}"))
        elif not _is_int(budget) or budget < LIMIT_FLOORS[name]:
            out.append(
                _refusal(
                    "limits_invalid",
                    f"{name} is a whole number from {LIMIT_FLOORS[name]}",
                )
            )
        elif budget > BUDGET_CEILING:
            out.append(
                _refusal(
                    "budget_over_ceiling",
                    f"{name} is at most {BUDGET_CEILING}, a ceiling fixed in code",
                )
            )
    return out


def _config_value(spec: tuple[str, ...] | str, value: Any) -> str | None:
    """Why *value* is outside *spec*, or ``None`` when it is allowed."""
    if spec == ROLE_OR_ASSIGNEE:
        ok = value == ASSIGNEE or value in roles.ROLES
        return None if ok else f"'{ASSIGNEE}' or a catalogue role"
    if spec == ROLE:
        return None if value in roles.ROLES else "a catalogue role"
    if spec == APPROVERS:
        if value == PERSON_ONLY:
            return None
        ok = (
            isinstance(value, list)
            and bool(value)
            and len(set(map(str, value))) == len(value)
            and all(v in APPROVE_RULES for v in value)
        )
        # I9: a step may narrow the Manager policy, never widen it.
        return (
            None
            if ok
            else (f"'{PERSON_ONLY}' or a subset of {', '.join(APPROVE_RULES)}")
        )
    return None if value in spec else f"one of {', '.join(spec)}"


def _step(step: Any, lifecycle: Any, seen: set[str]) -> list[dict[str, Any]]:
    if not isinstance(step, Mapping):
        return [_refusal("step_invalid", "a step is an object")]
    key = step.get("key")
    label = key if isinstance(key, str) else None
    out = [
        _refusal("unknown_field", f"unknown step field {name!r}", label)
        for name in step
        if name not in STEP_FIELDS
    ]
    kind = step.get("type") if isinstance(step.get("type"), str) else None
    if key == CLOSE or kind == CLOSE:
        out.append(
            _refusal(
                "close_reserved",
                "the terminal guard ends every workflow; it cannot be placed",
                label,
            )
        )
    elif not isinstance(key, str) or not KEY.match(key):
        out.append(
            _refusal("key_invalid", "a lowercase key of at most 32 characters", label)
        )
    elif key in seen:
        out.append(_refusal("key_duplicate", f"key {key!r} is used twice", key))
    if isinstance(key, str):
        seen.add(key)
    if kind != CLOSE and kind not in STEP_TYPES:
        out.append(
            _refusal(
                "type_unknown",
                f"{step.get('type')!r} is not a step type; the list is closed: "
                + ", ".join(STEP_TYPES),
                label,
            )
        )
    elif (
        kind in STEP_TYPES
        and lifecycle in LIFECYCLES
        and kind not in ALLOWED[lifecycle]
    ):
        out.append(
            _refusal(
                "type_not_allowed",
                f"a {lifecycle} workflow allows {', '.join(ALLOWED[lifecycle])}",
                label,
            )
        )
    out += _config(step.get("config"), STEP_TYPES.get(kind), label)
    after = step.get("after")
    if after is not None and (
        not isinstance(after, list) or not all(isinstance(a, str) for a in after)
    ):
        out.append(_refusal("after_invalid", "'after' is a list of step keys", label))
    elif after and len(set(after)) != len(after):
        out.append(_refusal("after_invalid", "'after' names a step twice", label))
    return out


def _config(config: Any, step_type: Any, label: str | None) -> list[dict[str, Any]]:
    if config is None or step_type is None:
        return []
    if not isinstance(config, Mapping):
        return [_refusal("config_invalid", "'config' is an object", label)]
    out = []
    for name, value in config.items():
        spec = step_type.config.get(name)
        if spec is None:
            allowed = ", ".join(step_type.config) or "none"
            out.append(
                _refusal(
                    "config_invalid",
                    f"{step_type.name} allows no field {name!r} (allowed: {allowed})",
                    label,
                )
            )
        elif why := _config_value(spec, value):
            out.append(_refusal("config_invalid", f"{name} is {why}", label))
    return out


def _references(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = {s["key"] for s in steps}
    out = []
    for step in steps:
        for before in step["after"]:
            if before == step["key"]:
                out.append(
                    _refusal("after_self", "a step waits for itself", step["key"])
                )
            elif before not in keys:
                out.append(
                    _refusal(
                        "after_unknown", f"no step has key {before!r}", step["key"]
                    )
                )
    return out


def _add_run_tests(
    steps: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """``run_tests`` between each ``produce`` and a ``verify`` right after it."""
    types = {s["key"]: s["type"] for s in steps}
    keys = set(types)
    added: dict[str, str] = {}
    for step in steps:
        if step["type"] != "verify":
            continue
        for i, before in enumerate(step["after"]):
            if types.get(before) != "produce":
                continue
            if before not in added:
                key = f"{before}_tests"[:32]
                n = 2
                while key in keys:
                    key = f"{before[:26]}_tests{n}"
                    n += 1
                keys.add(key)
                added[before] = key
            step["after"][i] = added[before]
    out: list[dict[str, Any]] = []
    for step in steps:
        out.append(step)
        if step["key"] in added:
            out.append(
                {
                    "key": added[step["key"]],
                    "type": "run_tests",
                    "after": [step["key"]],
                    "config": {},
                }
            )
    return out, list(added.values())


def _graph(steps: list[dict[str, Any]], lifecycle: str) -> list[dict[str, Any]]:
    out = []
    types = {s["key"]: s["type"] for s in steps}
    present = set(types.values())
    for required in REQUIRED[lifecycle]:
        if required not in present:
            out.append(
                _refusal(
                    "required_missing",
                    f"a {lifecycle} workflow needs a {required} step",
                )
            )
    before = ancestors(steps)
    for step in steps:
        needed = STEP_TYPES[step["type"]].needs_before.get(lifecycle)
        if needed and not any(types[a] == needed for a in before[step["key"]]):
            out.append(
                _refusal(
                    "before_missing",
                    f"{step['type']} needs a {needed} step before it",
                    step["key"],
                )
            )
    if lifecycle == WORK:
        out += _verify_after_produce(steps, types)
        out += _review_roles(steps)
    out += _parallel(steps, types, before)
    return out


def _review_roles(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A second ``review`` is another role's: the same role reading the same
    work twice is one review (NIST SP 800-53 AC-5, separation of duties)."""
    seen: dict[str, str] = {}
    out = []
    for step in steps:
        if step["type"] != "review":
            continue
        role = step["config"].get("role", "QA")
        if role in seen:
            out.append(
                _refusal(
                    "review_role_duplicate",
                    f"{step['key']} and {seen[role]} are both reviews by {role}; "
                    "a second review is another role's",
                    step["key"],
                )
            )
        seen.setdefault(role, step["key"])
    return out


def _verify_after_produce(
    steps: list[dict[str, Any]], types: dict[str, str]
) -> list[dict[str, Any]]:
    """I1: from each ``produce``, every path meets a ``verify`` with only
    ``run_tests`` on the way, so no step consumes the deliverable first."""
    children: dict[str, list[str]] = {s["key"]: [] for s in steps}
    for step in steps:
        for before in step["after"]:
            children[before].append(step["key"])
    out = []
    for start in (k for k, t in types.items() if t == "produce"):
        found, queue, seen = False, list(children[start]), set()
        while queue:
            key = queue.pop(0)
            if key in seen:
                continue
            seen.add(key)
            if types[key] == "verify":
                found = True
            elif types[key] == "run_tests":
                queue += children[key]
            else:
                out.append(
                    _refusal(
                        "before_verify",
                        f"{key} would use the work of {start} before it is verified",
                        key,
                    )
                )
        if not found:
            out.append(
                _refusal("verify_missing", f"no verify step follows {start}", start)
            )
    return out


def _parallel(
    steps: list[dict[str, Any]], types: dict[str, str], before: dict[str, set[str]]
) -> list[dict[str, Any]]:
    """Two steps with no path between them run side by side: refused when one
    writes the worktree and the other touches it at all (Bernstein's
    conditions), so ``produce`` and ``run_tests`` never run in parallel."""
    out = []
    for a, b in combinations([s["key"] for s in steps], 2):
        if a in before[b] or b in before[a]:
            continue
        reach = {STEP_TYPES[types[a]].worktree, STEP_TYPES[types[b]].worktree}
        if WRITES in reach and NONE not in reach:
            out.append(
                _refusal(
                    "parallel_not_allowed",
                    f"{a} and {b} have no order and share the worktree",
                    b,
                )
            )
    return out


def validate(definition: Any, *, delivery_tests: bool = True) -> dict[str, Any]:
    """Every refusal of *definition*, and the definition as it would be kept."""
    if not isinstance(definition, Mapping):
        return _result([_refusal("not_an_object", "a definition is a JSON object")])
    refusals = _top(definition)
    raw = definition.get("steps")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
        refusals.append(_refusal("steps_invalid", f"a list of 1 to {MAX_STEPS} steps"))
        return _result(refusals)
    lifecycle = definition.get("lifecycle")
    seen: set[str] = set()
    for step in raw:
        refusals += _step(step, lifecycle, seen)
    if refusals:
        return _result(refusals)
    kept = copy.deepcopy(dict(definition))
    steps = steps_of(kept)
    refusals = _references(steps)
    if not refusals and (cycle := find_cycle(steps)):
        refusals = [_refusal("cycle", " → ".join(cycle), cycle[0])]
    if refusals:
        return _result(refusals)
    notes = []
    if lifecycle == WORK and delivery_tests:
        steps, added = _add_run_tests(steps)
        if added:
            notes.append(
                {
                    "note": RUN_TESTS_ADDED,
                    "detail": "the company runs delivery tests, so "
                    + ", ".join(added)
                    + " was added before verify",
                }
            )
    refusals = _graph(steps, lifecycle)
    if refusals:
        return _result(refusals, notes)
    if notes:  # only the steps the validator added change what is kept
        kept["steps"] = steps
    return _result([], notes, kept)


def _result(
    refusals: list[dict[str, Any]],
    notes: list[dict[str, Any]] | None = None,
    definition: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "valid": not refusals,
        "refusals": refusals,
        "notes": notes or [],
        "definition": definition if not refusals else None,
    }
