"""The platform's own texts as stable codes with their parameters.

What the platform writes for a person to read (why a task waits, a gate's
send-back, a system note) is stored as an English sentence, which stays: the
record, the API and the hash chain keep it, and the board's readers match on
it. Beside it goes ``message_key``, a stable code, and ``message_params``, so a
page can say the same in the person's language. It is the live view's idea
(``message_key`` in ``frontend/src/lib/agentEvents.ts``) for what is stored,
with one field more, ``message_quote``: what somebody else said (a tool's
output, an error, a reviewer's brief). The quote is a claim or an observation:
the page shows it as written, apart from its own words, and never rewords it.

A writer says its sentence with ``say``: a ``CodedText`` is the English
``str`` it always was, and also knows its code. ``task_events.record`` reads
the code off it (``fields``) and stores it on the event and its comment; a
message between roles (``agent_messages.body_code``) and a sprint's pause
(``sprints.pause_code``) keep the same fields in a column of their own. A
sentence built from a ``CodedText`` with an f-string is a plain ``str`` again:
pass the ``CodedText`` as a parameter and it travels as a nested message,
``{"text", "message_key", ...}``. A text with no code (an agent's, a person's,
an older record's) has no such fields, and the page shows it as it is stored.

``CODES`` is an interface: stored records name its codes. Add one, never rename
one, never change what its parameters mean. ``count`` is the number the
sentence is plural by; ``lines`` is a list shown one item per line. The words
are in ``frontend/src/i18n`` under ``serverText``;
``tests/test_agent_language.py`` fails when a code has none in either language.

Pure: plain data in, plain data out.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

KEY_PREFIX = "serverText."
OBSERVED = "observed."
# As much as the stored text keeps (``task_events.TEXT_LIMIT``).
QUOTE_LIMIT = 4000
_PARAM_LIMIT = 300
_LIST_LIMIT = 20
FIELDS = ("message_key", "message_params", "message_quote", "message_quote_code")

# Each code and its parameters.
CODES: dict[str, tuple[str, ...]] = {
    # The gates (``loop/worker/quality_gate``, ``delivery_send_back``).
    "gate.text_rework": ("reason", "instruction"),
    "gate.text_blocked": ("count", "reason"),
    "gate.delivery_rework": ("problem", "instruction"),
    "gate.delivery_blocked": ("count", "problem"),
    "gate.repeat_blocked": ("problem", "run", "same_as", "count"),
    "gate.platform_blocked": ("problem",),
    # What a send-back asks of the agent.
    "instruction.edit": (),
    "instruction.fix_code": (),
    "instruction.tests_first": (),
    "instruction.undone": (),
    # Why the text gate rejects a deliverable.
    "reason.empty_output": (),
    "reason.too_short": ("count", "minimum"),
    "reason.no_sections": (),
    "reason.unbalanced_fences": (),
    "reason.abrupt_end": (),
    # What the Verifier's record says is wrong (``evidence/delivery_gate``).
    "problem.delivery_refuted": (),
    "problem.delivery_unconfirmed": (),
    "problem.tests_failed": (),
    "problem.acceptance_tests_failed": (),
    "problem.acceptance_test_edited": (),
    "problem.standards_violated": (),
    "problem.company_standard_violated": (),
    "problem.security_scan_failed": (),
    "problem.invented_dependency_or_import": (),
    "problem.dependency_install_failed": (),
    "problem.application_failed_to_start": (),
    "problem.end_to_end_tests_failed": (),
    "problem.security_probe_refuted": (),
    "problem.required_command_failed": (),
    "problem.broken_documentation_links": (),
    "problem.documentation_cites_missing_paths": (),
    "problem.documentation_build_failed": (),
    "problem.changelog_claims_what_the_diff_does_not_show": (),
    "problem.claimed_metric_refuted_by_the_observed_one": (),
    "problem.metric_outside_its_declared_threshold": (),
    "problem.tests_lost_in_a_whole_file_rewrite": (),
    "problem.test_command_found_no_tests": (),
    "problem.the_verifier_failed": (),
    # An approved delivery that waits for a person, and why.
    "hold.high_risk": ("reasons",),
    "hold.no_reviewer": ("reasons",),
    "reason.high_tier": (),
    "reason.human_led": (),
    "reason.no_files": (),
    "reason.browser_unobserved": (),
    "reason.scope_open": (),
    "reason.approve_always": ("name", "version"),
    "reason.guard_unrecorded": ("name", "version"),
    "reason.guard_verdict": ("name", "version", "verdict"),
    "verdict.verified": (),
    "verdict.refuted": (),
    "verdict.unverifiable": (),
    "risk.grader": (),
    "risk.scope": (),
    "risk.files": (),
    "risk.tests": (),
    "risk.acceptance_tests": (),
    "risk.test_harness": (),
    "risk.changelog": (),
    "risk.company_standard": (),
    "risk.authentication": (),
    "risk.secrets": (),
    "risk.payments": (),
    "risk.ci_pipeline": (),
    "risk.shell_script": (),
    "risk.database_migration": (),
    "risk.dependencies": (),
    "risk.containers_and_infrastructure": (),
    "risk.raised_by_the_producer": (),
    "risk.modified_without_reading_first": (),
    "risk.mcp_tools_not_listed_as_read_only_ran": (),
    "tier.low": (),
    "tier.medium": (),
    "tier.high": (),
    # What a check observed (``evidence/observation_texts``).
    "observed.artifact": ("count",),
    "observed.artifact_empty": (),
    "observed.artifact_none": (),
    "observed.paths_none": (),
    "observed.paths_missing": ("paths",),
    "observed.paths_present": ("count",),
    "observed.tests_claim_none": (),
    "observed.ci_none": (),
    "observed.ci_unfinished": (),
    "observed.ci_passed": ("source", "conclusion", "ref"),
    "observed.ci_failed": ("source", "conclusion", "ref"),
    "observed.ci_unsettled": ("source", "conclusion", "ref"),
    "observed.files_none": (),
    "observed.files_unreported": ("paths",),
    "observed.no_daemon_report": (),
    "observed.files_wrong": ("problems",),
    "observed.file_unreported": ("path",),
    "observed.file_not_written": ("path",),
    "observed.file_status": ("path", "status"),
    "observed.file_differs": ("path",),
    "observed.files_written": ("count", "paths"),
    "observed.files_deleted": ("count", "paths"),
    "observed.the_tests": (),
    "observed.output_cut": ("limit", "total"),
    "observed.output_cut_unknown": (),
    "observed.tests_timed_out": ("command", "seconds", "cut"),
    "observed.tests_killed": ("command", "cut"),
    "observed.tests_excused": ("command", "exit", "criteria", "cut"),
    "observed.tests_failed": ("command", "exit", "cut"),
    "observed.tests_not_run": ("command",),
    "observed.no_exit_status": (),
    "observed.tests_not_found": ("command", "exit", "cut"),
    "observed.tests_required": ("paths",),
    "observed.tests_required_more": ("paths", "more"),
    "observed.tests_uncounted": ("command", "cut"),
    "observed.tests_passed": ("command", "counts", "cut"),
    "observed.count_passed": ("count",),
    "observed.count_failed": ("count",),
    "observed.count_skipped": ("count",),
    "observed.tests_none_no_code": ("command", "none", "cut"),
    "observed.tests_none_no_code_in": ("command", "none", "folder", "cut"),
    "observed.tests_none_passed": ("command", "none", "cut"),
    "observed.none_ran": (),
    "observed.none_passed": ("count",),
    "observed.criteria_not_run": ("criteria",),
    "observed.tests_were_not_run": (),
    "observed.criteria_unnamed": ("criteria", "name"),
    "observed.criteria_all_ran": (),
    "observed.criteria_failed": (),
    "observed.criteria_unmeasured": (),
    "observed.criteria_passed": (),
    "observed.acceptance_edited": ("paths",),
    "observed.acceptance_restored": ("paths", "restored"),
    "observed.acceptance_untouched": (),
    "observed.read_unchanged": ("count",),
    "observed.read_first": ("count",),
    "observed.read_missing": ("paths",),
    "observed.risk": ("tier",),
    "observed.risk_reasons": ("tier", "reasons"),
    "observed.standards_clean": ("count",),
    "observed.findings": ("findings",),
    "observed.finding_secret": ("standard",),
    "observed.finding_no_test": ("standard",),
    "observed.finding_todo": ("standard",),
    "observed.finding_unpinned": ("standard",),
    "observed.sandbox_unknown": (),
    "observed.sandbox_host": (),
    "observed.sandbox_host_git_dir": (),
    "observed.sandbox_isolated": (),
    "observed.tools_none": (),
    "observed.tools_errors": ("count",),
    "observed.tools_unknown": ("count",),
    "observed.tools_used": ("count", "tools", "notes"),
    # The review (``loop/worker/qa_review``, ``review``).
    "review.rework_scheduled": ("attempt", "limit"),
    "review.blocked": (),
    "review.failed": (),
    "review.no_deliverable": (),
    "review.recovered": (),
    "review.retried": (),
    # The worker's own steps and failures.
    "worker.recovered": (),
    "worker.crash_loop": ("count",),
    "worker.platform_failed": ("count", "step"),
    "worker.model_retry": ("attempt", "limit"),
    "worker.tool_text_retry": ("attempt", "limit"),
    "worker.model_failed": (),
    "worker.agent_error": (),
    # What the Verifier read of a delivery (the quote is its observation).
    "delivery.delivered": ("root", "notes"),
    "delivery.refuted": ("notes",),
    "delivery.queued": ("notes",),
    "delivery.unconfirmed": ("notes",),
    "delivery.from_queue": ("delivery",),
    "delivery.run": ("run", "verdict"),
    "delivery.undone": ("restored", "removed", "unchanged"),
    "delivery.kept": (),
    "delivery.without_git_undo": (),
    "delivery.without_git_no_undo": (),
    "delivery.autofixed": (),
    "delivery.not_fixed": (),
    # The sprint stops, waits or moves on.
    "sprint.paused": ("reason",),
    "sprint.stopped": (),
    "sprint.budget_warning": ("spent", "percent", "budget"),
    "sprint.task_moved": (),
    "reason.daemon_absent": (),
    "reason.no_folder": (),
    "reason.missing_acknowledgement": ("kinds",),
    "reason.no_credit": ("provider",),
    "reason.budget_reached": ("spent", "budget"),
    "reason.budget_unpriced": ("budget", "why"),
    "reason.tests_not_found": (),
    "reason.paused_by": ("by",),
    "window.waiting": ("time", "date", "zone"),
    "window.opened": ("time", "zone"),
    "window.urgent": (),
    "window.removed": (),
    # Tasks that wait for others.
    "dependency.waiting": ("count", "tasks"),
    "dependency.blocked": ("count", "tasks"),
    "dependency.done": ("count",),
    "dependency.back_in_work": ("count", "tasks"),
    "team.outside": ("role", "team"),
    # A task carried into another sprint.
    "carry.from": ("task", "sprint", "reason"),
    "carry.to": ("sprint_id", "sprint", "task", "by"),
    "carry.duplicate": ("task", "title", "score"),
    "carry.attempt": ("title", "sprint", "reason"),
    "reason.none_recorded": (),
    # What the platform writes in a role's name (``agent_messages``).
    "handoff.no_files": ("title",),
    "handoff.files": ("count", "title", "files"),
    "handoff.more_files": ("count", "title", "files", "more"),
    "question.design": ("title",),
    "question.design_after_review": ("title",),
    "escalation.not_accepted": ("count", "title"),
    # A closed sprint's retrospective (``learning/retrospective``).
    "retro.summary": ("sprint", "lines"),
    "retro.completed": ("done", "total", "percent"),
    "retro.blocked": ("tasks",),
    "retro.blocked_task": ("title", "reason"),
    "retro.rework": ("cycles",),
    "retro.qa_failures": ("failures",),
    "retro.standards": ("findings", "deliveries", "per_delivery"),
    "retro.tool_demand": ("unknown", "typed", "refused", "exhausted"),
    "retro.board_notes": ("notes", "wrong", "rework"),
    "retro.notes_to_keep": (),
    "retro.note": ("id", "kind", "role"),
    "note.decision": (),
    "note.interface_change": (),
    "note.schema_change": (),
    "note.gotcha": (),
    # A sprint's integration, on each task's own record.
    "integration.merged": ("id", "sprint", "branch", "commit"),
    "integration.already_merged": ("id", "sprint", "branch"),
    "integration.conflict": ("id", "sprint", "branch"),
    "integration.missing": ("id", "sprint", "task_branch"),
    "integration.refused": ("id", "sprint", "task_branch"),
    "integration.skipped": ("id", "sprint", "after"),
    "overlap.own_delivery": ("other", "branch"),
    "overlap.other_delivery": ("other", "branch"),
    "overlap.merged": ("branch", "source", "commit"),
    "overlap.merged_by_rule": ("branch", "source", "commit", "by"),
    "overlap.merged_by_role": ("branch", "source", "commit", "by"),
    "overlap.conflict": ("branch", "source"),
    "overlap.unresolved": ("branch", "source", "status"),
    # A pinned workflow.
    "workflow.cannot_run": ("name",),
    "workflow.no_console": ("name",),
    "workflow.closed_on_evidence": ("name", "version", "verification"),
    # A person, or the Manager agent on the company's policy.
    "person.sent_back": (),
    "person.accepted": (),
    "person.edited": ("fields",),
    "person.run_review": ("by",),
    "field.title": (),
    "field.description": (),
    "person.took_back_acceptance": ("by", "decision"),
    "person.took_back_send_back": ("by", "decision"),
    "person.took_back_mark": ("by", "decision"),
    "manager.accepted": ("rule", "decision"),
    "manager.sent_back": ("rule", "decision"),
    "manager.marked": ("rule", "decision"),
    "intake.created": ("request", "source", "by"),
    # What the checks of a specification and an architecture find
    # (``planning/check_findings``).
    "specification.no_title": (),
    "specification.no_requirements": (),
    "specification.empty_title": (),
    "specification.short_description": ("minimum",),
    "specification.vague_requirement": ("word",),
    "specification.no_criteria": (),
    "specification.empty_step": ("steps",),
    "specification.vague_criterion": ("word",),
    "specification.no_quality": (),
    "specification.empty_attribute": (),
    "specification.no_number": (),
    "specification.open_question": (),
    "specification.quality_area_missing": ("area",),
    "specification.step_given": (),
    "specification.step_when": (),
    "specification.step_then": (),
    "specification.area_security": (),
    "specification.area_performance": (),
    "specification.area_reliability": (),
    "specification.area_accessibility": (),
    "architecture.no_title": (),
    "architecture.no_overview": (),
    "architecture.no_modules": (),
    "architecture.module_no_name": (),
    "architecture.no_responsibility": (),
    "architecture.no_path": (),
    "architecture.depends_on_unknown": ("module",),
    "architecture.covers_unknown": ("requirement",),
    "architecture.covers_unknown_earlier": ("requirement", "specification"),
    "architecture.dependency_cycle": ("cycle",),
    "architecture.uncovered": (),
    "architecture.uncovered_earlier": ("specification",),
    "architecture.interface_no_name": (),
    "architecture.belongs_to_unknown": ("module",),
    "architecture.consumed_by_unknown": ("module",),
    "architecture.no_contract": (),
    "architecture.no_decisions": (),
    "architecture.decision_no_title": (),
    "architecture.no_decision": (),
    "architecture.open_question": (),
}


class CodedText(str):
    """An English sentence of the platform that knows its code."""

    code: str
    params: dict[str, Any]
    quote: str | None


def say(
    code: str, english: str, *, quote: str | None = None, **params: Any
) -> CodedText:
    """*english* with its *code*; *quote* is what the sentence quotes, as written.

    An unknown code or parameter is a mistake the tests catch, never an error
    here: the page falls back to the English."""
    text = CodedText(english)
    text.code, text.params = code, params
    # A quote that is a sentence of the platform keeps its own code.
    coded = isinstance(quote, CodedText)
    text.quote = quote if coded else str(quote).strip() if quote else None
    return text


def quoting(code: str, lead: str, quote: str, **params: Any) -> CodedText:
    """A sentence that is *lead* and what it quotes (an error, as it came)."""
    return say(code, f"{lead}{quote}", quote=quote, **params)


def retries(model: str, tool_text: str) -> dict[str, str]:
    """The code of each kind of retry, by the lead its note starts with."""
    return {model: "worker.model_retry", tool_text: "worker.tool_text_retry"}


def cut(text: str, limit: int | None) -> str:
    """*text* up to *limit*, ending in a mark the reader sees when it was cut."""
    return text if limit is None or len(text) <= limit else f"{text[: limit - 1]}…"


def nested(value: Any, whole: bool = False) -> Any:
    """*value* as a parameter: a coded text keeps its code, a number stays one.

    A list and a value are cut to their limits, unless kept *whole*."""
    if isinstance(value, CodedText):
        return {"text": str(value), **fields(value, whole=whole)}
    if isinstance(value, list | tuple):
        rest = ["…"] if not whole and len(value) > _LIST_LIMIT else []
        kept = value if whole else value[:_LIST_LIMIT]
        return [nested(v, whole) for v in kept] + rest
    if value is None or isinstance(value, bool | int | float | dict):
        return value
    return cut(str(value), None if whole else _PARAM_LIMIT)


def fields(
    text: Any, quote_limit: int | None = QUOTE_LIMIT, whole: bool = False
) -> dict[str, Any]:
    """The fields stored and served beside *text*; none for a text with no code.

    *quote_limit* is ``None`` for a person's text, which is kept whole. So is
    an observation, with its parameters: the page never shows less of it than
    its record holds."""
    if not isinstance(text, CodedText):
        return {}
    whole = whole or text.code.startswith(OBSERVED)
    limit = None if whole else quote_limit
    out: dict[str, Any] = {
        "message_key": KEY_PREFIX + text.code,
        # ``lines`` is the text itself, a line at a time: none is dropped.
        "message_params": {
            name: nested(v, whole or name == "lines") for name, v in text.params.items()
        },
    }
    if text.quote:
        out["message_quote"] = str(cut(text.quote, limit))
        if isinstance(text.quote, CodedText):
            out["message_quote_code"] = fields(text.quote, limit)
    return out


def restored(record: dict[str, Any], name: str) -> str:
    """The text *record* holds under *name*, with the code stored beside it."""
    text, key = str(record.get(name) or ""), str(record.get("message_key") or "")
    if not text or not key.startswith(KEY_PREFIX):
        return text
    coded, params = CodedText(text), record.get("message_params")
    coded.code = key.removeprefix(KEY_PREFIX)
    coded.params = params if isinstance(params, dict) else {}
    inner = record.get("message_quote_code")
    quoted = {
        **(inner if isinstance(inner, dict) else {}),
        name: record.get("message_quote"),
    }
    coded.quote = restored(quoted, name) or None
    return coded


def fields_in(comments: Iterable[Any], text: str) -> dict[str, Any]:
    """The fields of the latest of *comments* that says exactly *text*."""
    wanted = text.strip()
    if not wanted:
        return {}
    for comment in reversed(list(comments)):
        if (
            isinstance(comment, dict)
            and str(comment.get("text") or "").strip() == wanted
        ):
            return {name: comment[name] for name in FIELDS if comment.get(name)}
    return {}


def again(comments: Iterable[Any], text: str, limit: int = _PARAM_LIMIT) -> Any:
    """*text*, already on one of *comments*, as a parameter of another sentence."""
    return {"text": cut(text, limit), **fields_in(comments, text)}


def _slug(words: str) -> str:
    return words.strip().lower().replace(" ", "_").replace("-", "_")


def _known(family: str, words: str, quote: str | None = None) -> str:
    code = f"{family}.{_slug(words)}"
    if code not in CODES:
        return words
    return say(code, words, quote=quote)


def problem(name: str) -> str:
    """A gate's problem (``evidence/delivery_gate``) with its code, when it has one."""
    return _known("problem", name)


def verdict(name: str) -> str:
    return _known("verdict", name)


def field(name: str) -> str:
    """A field of a task a person edited, with its code."""
    return _known("field", name)


def note_kind(name: str) -> str:
    """A sprint board note's kind (``board_notes``), with its code."""
    return _known("note", name)


def risk_tier(name: str) -> str:
    """The risk tier of a delivery, with its code."""
    return _known("tier", name)


def risk_reason(reason: str) -> str:
    """A risk tier's reason, ``"<area>: <what>"``: the area is the platform's
    word, what follows (a path, the producer's reason) is quoted."""
    area, colon, what = reason.partition(": ")
    code = f"risk.{_slug(area)}"
    if isinstance(reason, CodedText) or not colon or code not in CODES:
        return reason
    return say(code, reason, quote=what)


def paused(reason: str) -> CodedText:
    """The note on a task whose sprint paused before it ran."""
    return say("sprint.paused", f"Paused: {reason}", reason=reason)


__all__ = [
    "CODES",
    "FIELDS",
    "KEY_PREFIX",
    "CodedText",
    "again",
    "cut",
    "field",
    "fields",
    "fields_in",
    "nested",
    "note_kind",
    "paused",
    "problem",
    "quoting",
    "restored",
    "risk_reason",
    "risk_tier",
    "say",
    "verdict",
]
