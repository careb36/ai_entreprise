"""What an independent CI concluded, as a check of its own.

``evidence["ci"]`` holds a CI conclusion. The workspace daemon's restates the
delivery's own test run, which ``tests_run`` judges. Any other the platform
read itself (GitHub's checks of a pull request's head commit,
``producers/ci_observation.py``) is judged here: a failure refutes the run,
claimed or not; a success passes; anything else, a reading that could not be
made included, is ``unverifiable`` with its cause and reason.

A success also needs the change to leave the CI's own definition alone: a
change that edits it is judged by what it wrote, as with a check script a
delivery rewrote (``command_runs``). A failure still refutes then.

A conclusion a caller supplied is that caller's claim and gives no check here
(``verification.check_claimed_tests_evidenced`` reads it).

Pure: plain data in, plain data out.
"""

from __future__ import annotations

from typing import Any

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE
from services.evidence import risk
from services.evidence.evidence_origin import is_platform

CHECK_NAME = "ci_conclusion"
# How the workspace names itself in the ``ci`` it restates a test run as.
WORKSPACE_DAEMON = "workspace daemon"
CI_CHANGED = "ci_changed"
NO_CONCLUSION = "no_conclusion"
FAILED = ("failure", "timed_out")
_SHOWN = 5


def _names(ci: dict[str, Any], conclusions: tuple[str, ...]) -> str:
    """The names of the checks that ended so, for the observation."""
    names = [
        f"{c.get('name')!r}"
        for c in ci.get("checks") or []
        if isinstance(c, dict) and c.get("conclusion") in conclusions
    ]
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    return f": {', '.join(names[:_SHOWN])}{more}" if names else ""


def check(
    evidence: dict[str, Any] | None, origin: dict[str, Any], changed: list[str]
) -> dict[str, Any] | None:
    """The check over the conclusion the platform read, or ``None`` without
    one. *changed* is the paths the run's artifact changes."""
    ci = (evidence or {}).get("ci")
    if (
        not is_platform(origin)
        or not isinstance(ci, dict)
        or ci.get("source") == WORKSPACE_DAEMON
    ):
        return None
    conclusion = ci.get("conclusion")
    where = f"{ci.get('source') or 'CI'} ({ci.get('ref') or 'unknown ref'})"
    read = f", read at {ci['read_at']}" if ci.get("read_at") else ""
    if conclusion in FAILED:
        return {
            "name": CHECK_NAME,
            "outcome": VERDICT_REFUTED,
            "observation": f"{where} reports {conclusion}{_names(ci, FAILED)}{read}",
        }
    if conclusion != "success":
        said = f"reports {conclusion}" if conclusion else "gave no conclusion"
        return {
            "name": CHECK_NAME,
            "outcome": VERDICT_UNVERIFIABLE,
            "cause": ci.get("cause") or NO_CONCLUSION,
            "observation": f"{where} could not be checked: {ci.get('reason') or said}"
            + read,
        }
    if edited := risk.ci_paths(changed):
        return {
            "name": CHECK_NAME,
            "outcome": VERDICT_UNVERIFIABLE,
            "cause": CI_CHANGED,
            "observation": f"{where} reports success{read}, and the change edits the "
            f"CI's own definition ({', '.join(edited[:_SHOWN])}): a person decides",
        }
    return {
        "name": CHECK_NAME,
        "outcome": "pass",
        "observation": f"{where} reports success{_names(ci, ('success',))}{read}. "
        "That is what its checks concluded, not that one of them runs the tests",
    }
