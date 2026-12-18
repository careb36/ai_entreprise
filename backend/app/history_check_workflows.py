"""The history checker's rules for pinned workflows (``docs/WORKFLOWS.md``
I6; issue #829), split out of ``history_check.py`` at its size limit.

- ``closed_on_evidence_*`` (slice 3): a close with no review is the
  ``system``'s, to ``done``, after a delivery with no hold since, on a
  ``verified`` latest run, under a pin whose graph hashes to the sha256 the
  event names and has no ``review``;
- ``done_before_every_review`` (slice 5): under a pinned graph of several
  reviews, ``done`` (other than by a person) only after every review
  approved the current delivery, whether the reviews ran one after another
  or side by side (slice 7);
- ``done_over_needs_work`` (slice 7): under such a graph, no ``done`` (other
  than by a person) after any review's ``NEEDS WORK:`` on the current
  delivery: the join of reviews side by side never closes over a branch
  that sent the work back.

Like ``history_check``, it imports none of the production readers and
restates the definition hash it checks.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    return event.get("payload") or {}


def _sha256(graph: Any) -> str:
    """The digest of a definition: sorted keys, no spaces, UTF-8 (restated)."""
    text = json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _closed_on_evidence(
    closes: list[dict[str, Any]],
    events: list[dict[str, Any]],
    runs: list[dict[str, Any]],
    pins: list[dict[str, Any]],
) -> list[str]:
    """Each platform close holds on its own record, whatever the loop says."""
    found: list[str] = []
    latest = max(runs, key=lambda r: r.get("version") or 0) if runs else None
    for close in closes:
        where = f"event {close.get('id')}"
        payload = close.get("payload") or {}
        if close.get("actor") != "system":
            found.append(f"closed_on_evidence_not_by_system: {where}")
        if close.get("task_status") != "done":
            found.append(f"closed_on_evidence_not_done: {where}")
        before = events[: events.index(close)] if close in events else []
        delivered = [i for i, e in enumerate(before) if e.get("kind") == "delivered"]
        if not delivered:
            found.append(f"closed_on_evidence_without_delivery: {where}")
        elif any(e.get("kind") == "risk_hold" for e in before[delivered[-1] :]):
            found.append(f"closed_on_evidence_over_hold: {where}")
        if latest is None or latest.get("status") != "verified":
            state = "no run" if latest is None else latest.get("status")
            found.append(f"closed_on_evidence_without_verified_run: {where} ({state})")
        named = str((payload.get("workflow") or {}).get("graph_sha256") or "")
        pin = next((p for p in pins if p.get("graph_sha256") == named), None)
        if not named or pin is None:
            found.append(f"closed_on_evidence_without_pin: {where}")
            continue
        graph = pin.get("graph") or {}
        if _sha256(graph) != named:
            found.append(f"closed_on_evidence_digest_mismatch: {where}")
        if any(
            isinstance(step, dict) and step.get("type") == "review"
            for step in graph.get("steps") or []
        ):
            found.append(f"closed_on_evidence_with_review: {where}")
    return found


def _every_review(events: list[dict[str, Any]], pins: list[dict[str, Any]]) -> list:
    """Under a pinned graph of several reviews, a close to ``done`` (other than
    by a person) follows as many distinct reviewers' approvals since the last
    ``delivered`` as the graph has reviews (their roles are distinct), and no
    ``NEEDS WORK:`` since that delivery: in sequence or side by side, any
    review's send-back decides (slice 7)."""
    found, left, delivered = [], "todo", -1
    for index, event in enumerate(events):
        status, at = event.get("task_status"), event.get("id") or 0
        delivered = index if event.get("kind") == "delivered" else delivered
        if status == "done" and left != "done" and event.get("actor") != "person":
            pin = [p for p in pins if (p.get("start_event_id") or 0) <= at][-1:]
            steps = (pin[0].get("graph") or {}).get("steps") or [] if pin else []
            reviews = sum(
                1 for s in steps if isinstance(s, dict) and s.get("type") == "review"
            )
            approved = {
                e.get("actor")
                for e in events[delivered + 1 : index + 1]
                if delivered >= 0
                and e.get("kind") == "reviewed"
                and _payload(e).get("verdict") == "approved"
                and e.get("actor") not in ("system", "gate", "person")
            }
            if reviews > 1 and len(approved) < reviews:
                found.append(
                    f"done_before_every_review: event {at} closes after "
                    f"{len(approved)} of {reviews} reviews approved the delivery"
                )
            asked = sorted(
                str(e.get("actor"))
                for e in events[delivered + 1 : index + 1]
                if delivered >= 0
                and e.get("kind") == "reviewed"
                and _payload(e).get("verdict") == "needs_work"
            )
            if reviews > 1 and asked:
                found.append(
                    f"done_over_needs_work: event {at} closes the delivery "
                    f"{', '.join(asked)} sent back"
                )
        left = status or left
    return found
