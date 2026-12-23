"""A company's limits on its agents' work, as data (issue #766).

``companies.limits`` is ``null`` (the deployment's values, as before
migration 0061) or an object with some of ``LIMITS``:

- ``tool_rounds``: the Developer's tool rounds per call;
- ``result_max_chars``: the most of one tool's result the model sees;
- ``max_output_tokens``: the cap on the Developer's answer (``0``: none);
- ``max_reworks``: a task's one rework budget, every cause together;
- ``sprint_budget_cents``: what one sprint may spend, in US cents, priced by
  the platform from the proxy's usage (``0``: no budget;
  ``services/loop/sprint_budget.py``);
- ``budget_warn_percent``: the share of that budget at which it warns.

Each stays within ``[FLOORS, CEILINGS]``, fixed here: a company chooses
inside a range the code holds (AixleHQ/flow's ``MAX_RETRIES = 10``), and a
value outside it is refused when set. ``services/models/model_profile.py``
reads the ceilings of the Developer's limits from here.

A stored value the range no longer accepts (a later change narrowed it, or a
row was written outside the API) sets a limit, so it is never dropped: the
deployment's value could be looser (issue #925; ``CONTRIBUTING.md`` §6, tier
"must not be ignored"). ``parse`` clamps it toward the strict side instead.
Every limit is lower-is-stricter, except that ``0`` is "none", the loosest,
for the limits in ``ZERO_IS_NONE``:

- stricter than the strictest allowed value: the strictest allowed value
  (``tool_rounds: 0`` under a floor of 1 applies 1; a budget of ``-5``
  cents applies 1 cent, never "no budget");
- looser than every allowed value: the loosest allowed value (``0``, "no
  cap", under a floor raised to 100 applies the ceiling);
- otherwise the ceiling (a cap above it, where ``0`` is still allowed);
- not a whole number: no direction can be read, so the strictest allowed
  value. ``budget_warn_percent`` counts as lower-is-stricter: an earlier
  warning is the cautious reading.

A company may already choose any value in its range, the ceiling included,
so a clamped value never gives it more than it could set, and never more
than it stored. ``adjusted`` lists each clamp, for the platform to report.
"""

from __future__ import annotations

from typing import Any, Final

from services.contracts import refusals

FLOORS: Final[dict[str, int]] = {
    "tool_rounds": 1,
    "result_max_chars": 500,
    "max_output_tokens": 0,
    "max_reworks": 0,
    "sprint_budget_cents": 0,
    "budget_warn_percent": 1,
}
CEILINGS: Final[dict[str, int]] = {
    "tool_rounds": 50,
    "result_max_chars": 100_000,
    "max_output_tokens": 1_048_576,
    "max_reworks": 10,
    "sprint_budget_cents": 10_000_000,
    "budget_warn_percent": 100,
}
LIMITS: Final = tuple(FLOORS)
# Limits where ``0`` means "none": the loosest value, not the strictest.
ZERO_IS_NONE: Final = frozenset({"max_output_tokens", "sprint_budget_cents"})
# A task's rework budget when neither the deployment nor the company sets one.
DEFAULT_MAX_REWORKS: Final = 3
# A sprint budget's warning, as a share of it, when the company sets none.
DEFAULT_BUDGET_WARN_PERCENT: Final = 80


class InvalidLimits(ValueError):
    """Limits the backend refuses; the message says which and why."""


def _problem(key: str, value: Any) -> str | None:
    if key not in FLOORS:
        return refusals.say("limit_unknown", key=key, known=list(LIMITS))
    if not isinstance(value, int) or isinstance(value, bool):
        return refusals.say("field_whole", field=key)
    if not FLOORS[key] <= value <= CEILINGS[key]:
        return refusals.say(
            "field_range", field=key, minimum=FLOORS[key], maximum=CEILINGS[key]
        )
    return None


def validate(raw: Any) -> dict[str, int] | None:
    """*raw* as stored limits; ``None`` or ``{}`` clears them. ``InvalidLimits``
    names every problem."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise InvalidLimits("limits must be an object or null")
    problems = [p for key, value in raw.items() if (p := _problem(key, value))]
    if problems:
        raise InvalidLimits(refusals.say("limit_problems", problems=problems))
    return {key: raw[key] for key in LIMITS if key in raw}


def _looseness(key: str, value: int) -> float:
    """Orders the values of *key* from strictest to loosest."""
    return float("inf") if key in ZERO_IS_NONE and value == 0 else float(value)


def _strictest(key: str) -> int:
    floor, ceiling = FLOORS[key], CEILINGS[key]
    return 1 if key in ZERO_IS_NONE and floor == 0 and ceiling >= 1 else floor


def _loosest(key: str) -> int:
    return 0 if key in ZERO_IS_NONE and FLOORS[key] == 0 else CEILINGS[key]


def clamp(key: str, value: Any) -> int:
    """The value of *key* that applies for a stored *value*: itself when in
    range, else the nearest allowed value on the strict side (module doc)."""
    if not isinstance(value, int) or isinstance(value, bool):
        return _strictest(key)
    if FLOORS[key] <= value <= CEILINGS[key]:
        return value
    looseness = _looseness(key, value)
    if looseness < _looseness(key, _strictest(key)):
        return _strictest(key)
    if looseness > _looseness(key, _loosest(key)):
        return _loosest(key)
    return CEILINGS[key]


def parse(stored: Any) -> dict[str, int]:
    """What a stored value applies (``{}`` for none): each known limit,
    clamped toward the strict side when out of range; unknown keys apply
    nothing."""
    if not isinstance(stored, dict):
        return {}
    return {key: clamp(key, stored[key]) for key in LIMITS if key in stored}


def adjusted(stored: Any) -> list[dict[str, Any]]:
    """Each stored entry that does not apply as written: ``{"limit",
    "stored", "applied"}``, ``applied`` being ``None`` for an unknown key."""
    if not isinstance(stored, dict):
        return []
    out: list[dict[str, Any]] = []
    for key, value in stored.items():
        if key not in FLOORS:
            out.append({"limit": key, "stored": value, "applied": None})
        elif _problem(key, value) is not None:
            out.append({"limit": key, "stored": value, "applied": clamp(key, value)})
    return out


def deployment_rework_limit(max_reworks: int | None, legacy: int | None = None) -> int:
    """The deployment's rework budget: ``MAX_REWORKS``, else its old name
    ``AUTOPILOT_MAX_REWORK_CYCLES``, else ``DEFAULT_MAX_REWORKS``; never below 0."""
    value = max_reworks if max_reworks is not None else legacy
    return DEFAULT_MAX_REWORKS if value is None else max(0, int(value))
