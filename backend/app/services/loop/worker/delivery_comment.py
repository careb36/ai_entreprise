"""The board's comment on a delivery: what the daemon did with it.

The System's words with their code (``contracts/text_codes``): whether the
files are there, the evidence run that says so, what the platform did beside
(no Git workflow, an autofix, an undo). The Verifier's observation is quoted.
Moved out of ``deliver`` (its 600-line limit), which re-exports
``_delivery_comment``.
"""

from typing import Any

from services.contracts import text_codes
from services.contracts.verdicts import VERDICT_REFUTED
from services.evidence.verification import evaluate_workspace_writes
from services.loop import delivery_autofix
from services.workspace import git_workflow


def _notes(evidence: dict[str, Any], recorded: tuple[int, str] | None) -> list[Any]:
    """What the comment adds to its first sentence, each with its code."""
    notes: list[Any] = []
    if recorded:
        run, verdict = recorded
        notes.append(
            text_codes.say(
                "delivery.run",
                f"evidence run #{run} ({verdict})",
                run=run,
                verdict=text_codes.verdict(verdict),
            )
        )
    if skipped := git_workflow.skipped_note(evidence).strip(" —"):
        kept = "undo" if evidence.get("snapshot") else "no_undo"
        why = str(evidence.get("git_workflow_skipped"))
        failure = "" if kept == "undo" else evidence.get("snapshot_error") or ""
        notes.append(
            text_codes.say(
                f"delivery.without_git_{kept}",
                skipped,
                quote="; ".join(filter(None, (why, str(failure)[:300]))),
            )
        )
    if fixed := delivery_autofix.note(evidence).strip(" ."):
        record = evidence["autofix"]
        notes.append(
            text_codes.say(
                "delivery.autofixed" if record.get("commit") else "delivery.not_fixed",
                fixed,
                quote=", ".join(record.get("fixed") or [])
                if record.get("commit")
                else record.get("not_committed"),
            )
        )
    return notes


def _delivery_comment(
    targets: list[dict[str, str]],
    evidence: dict[str, Any] | None,
    recorded: tuple[int, str] | None,
    undone: str | None = None,
) -> str:
    """The comment on a delivery of *targets*; *undone* says what was taken back."""
    evidence = evidence or {}
    run_note = f" — evidence run #{recorded[0]} ({recorded[1]})" if recorded else ""
    run_note += git_workflow.skipped_note(evidence)
    run_note += delivery_autofix.note(evidence)
    run_note += f". {undone}" if undone else ""
    outcome, observation = evaluate_workspace_writes(
        [target["path"] for target in targets], evidence
    )
    values: dict[str, Any] = {
        "quote": observation,
        "notes": [*_notes(evidence, recorded), *([undone] if undone else [])],
    }
    tail = f"{observation}{run_note}"
    if outcome == "pass":
        root = evidence.get("workspace_root")
        return text_codes.say(
            "delivery.delivered", f"Delivered to {root}: {tail}", root=root, **values
        )
    if outcome == VERDICT_REFUTED:
        return text_codes.say("delivery.refuted", f"Delivery refuted: {tail}", **values)
    if evidence.get("delivery_queued"):
        return text_codes.say("delivery.queued", f"Delivery queued: {tail}", **values)
    return text_codes.say(
        "delivery.unconfirmed", f"Delivery unconfirmed: {tail}", **values
    )


def from_queue(comment: str) -> str:
    """The comment on a delivery the daemon wrote later, from its queue."""
    return text_codes.say(
        "delivery.from_queue", f"Queued delivery: {comment}", delivery=comment
    )
