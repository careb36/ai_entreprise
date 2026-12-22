"""The Verifier's ``planted_faults`` check: do the criteria's tests depend on
the code they are about (issue #981)?

The daemon planted small faults in the lines a delivery wrote, one at a time,
and ran the tests of its criteria against each (``loop/delivery_faults``). A
run that did not end with exit 0 noticed the fault. The share is recorded and
the faults nobody noticed are named, as a place to look: some faults change
nothing anyone can observe, so no share is asked for and none refutes.

One case waits for a person (risk area ``acceptance tests``): at least
``MIN_FAULTS`` were planted and the tests noticed none. Those tests passed, and
would have passed over broken code.

It says something about the tests, not that the work holds, so it is context
for the verdict and never what verifies a run (``verdict_basis``). Faults not
planted are "not measured", with the reason.
"""

from __future__ import annotations

from typing import Any

CHECK_NAME = "planted_faults"
MIN_FAULTS = 3
_QUOTED = 5


def _noticed(fault: dict[str, Any]) -> bool | None:
    """Whether the tests noticed *fault*; ``None`` when the run has no end."""
    if fault.get("timed_out"):
        return True
    code = fault.get("exit_code")
    return None if isinstance(code, bool) or not isinstance(code, int) else code != 0


def _why_not(record: dict[str, Any]) -> str:
    """Why no fault was planted."""
    if record.get("reason"):
        return str(record["reason"])
    control = record.get("control")
    if isinstance(control, dict) and control.get("exit_code") != 0:
        return "the same tests did not pass when run again with nothing planted"
    if record.get("not_run"):
        return "there was no time to run them"
    return "the lines written hold nothing this platform knows how to break"


def check(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    """The check, or ``None`` when no delivery asked for faults."""
    record = (evidence or {}).get(CHECK_NAME)
    if not isinstance(record, dict):
        return None
    ran = [
        (fault, seen)
        for fault in record.get("faults") or []
        if isinstance(fault, dict) and (seen := _noticed(fault)) is not None
    ]
    result: dict[str, Any] = {"name": CHECK_NAME, "outcome": "pass"}
    if not ran:
        return {
            **result,
            "observation": f"not measured: {_why_not(record)}",
            "planted": 0,
        }
    missed = [fault for fault, seen in ran if not seen]
    noticed = len(ran) - len(missed)
    criteria = ", ".join(str(c) for c in record.get("criteria") or [])
    said = (
        f"the tests of {criteria} noticed {noticed} of {len(ran)} faults planted "
        "in the delivered code"
    )
    if missed:
        shown = ", ".join(
            f"{f.get('path')}:{f.get('line')} (`{f.get('before')}` to `{f.get('after')}`)"
            for f in missed[:_QUOTED]
        )
        more = f" and {len(missed) - _QUOTED} more" if len(missed) > _QUOTED else ""
        said += f"; not noticed: {shown}{more}"
    return {
        **result,
        "observation": said,
        "planted": len(ran),
        "noticed": noticed,
        "missed": missed,
        "held": noticed == 0 and len(ran) >= MIN_FAULTS,
    }


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """The reason the ``risk_tier`` check rises to ``high``, or ``None``."""
    if not result or not result.get("held"):
        return None
    return f"the criteria's tests pass over broken code: {result['observation']}"


__all__ = ["CHECK_NAME", "MIN_FAULTS", "check", "hold_reason"]
