"""Why the API refused a request, as stable codes with their parameters.

A refusal a person can meet on a page is said with ``say``: the English
sentence of the table below with its parameters filled in. A ``Refusal`` is the
``str`` that ``detail`` always was, so every reader of ``detail`` (the scripts,
an API client, an audit row) reads the same words, and it also knows its code:
the answer carries ``code`` and ``params`` beside ``detail``
(``exception_handlers``), and the page words the code in the person's language
(``apiErrors.refusal`` in ``frontend/src/i18n``).

The code and the parameters never say more than the sentence does. One code has
one sentence, no two codes share one, and the parameters are exactly the
sentence's own placeholders; ``tests/test_agent_language.py`` holds the three.
Where two cases must read alike (an account that exists and one that does not),
they already share a sentence, so they can only share a code. Sign-in,
registration, invitation, single sign-on and password refusals are not here:
they keep the answers they have. The settings' sentences are in
``refusals_settings.py``, the workflows' and the reviews' in
``refusals_workflows.py``.

A parameter may be another refusal ("<server>: <what is wrong>"), or a list
where ``JOINED_BY`` names it; a refusal keeps its own code, so the page words the whole sentence.

``STRUCTURED`` are the refusals whose ``detail`` was already an object with a
``code`` and a ``message``: the code and the fields its words use. They keep
that shape.

The codes are an interface: add one, never rename one, never change what its
parameters mean. Pure: plain data in, plain data out.
"""

from __future__ import annotations

import math
import string
from typing import Any

from services.contracts.refusals_settings import SETTINGS
from services.contracts.refusals_workflows import WORKFLOWS

REFUSALS: dict[str, str] = {
    **SETTINGS,
    **WORKFLOWS,
    "agent_not_found": "Agent {agent} not found",
    "agent_revision_not_found": "No such revision of this agent",
    "agent_revision_same": "The agent already has the values this revision replaced",
    "approver_name_empty": "approver_name must not be empty",
    "architect_no_draft": "The Architect gave no usable draft: {reason}",
    "architecture_needs_approved_specification": (
        "The specification is {status}; an architecture is drafted from an "
        "approved one."
    ),
    "architecture_not_draft": (
        "The architecture is {status}; revise it to get a new draft."
    ),
    "architecture_not_found": "Architecture not found",
    "architecture_revision_needs_approved": (
        "Only an approved architecture is revised; this one is {status}."
    ),
    "architecture_version_not_found": "No such version",
    "architecture_write_needs_approved": (
        "Only an approved architecture is written to the repository."
    ),
    "assignee_not_on_team": "Assignee {agent!r} is not on this sprint's team ({team})",
    "backlog_item_not_found": "Backlog item not found",
    "binding_not_found": "Binding not found",
    "body_blank": "body must not be blank",
    "brief_required": "A brief is required for a new draft",
    "bus_disconnected": "NATS is not connected",
    "business_unit_not_found": "Business Unit {unit} not found",
    "column_not_found": "Column not found",
    "company_architecture_missing": (
        "The company has no approved architecture to revise yet."
    ),
    "company_not_found": "Company not found",
    "cycle_not_found": "Cycle not found",
    "daemon_no_answer": "No workspace daemon answered: {reason}",
    "daemon_unavailable": (
        "The workspace daemon is not connected. Start it on the computer that has"
        " your projects: ./scripts/start-daemon.sh (macOS/Linux) or "
        ".\\scripts\\start-daemon.ps1 (Windows)."
    ),
    "daemon_unreadable": "The workspace daemon sent an unreadable answer",
    "decision_not_found": "Decision not found",
    "decision_person_only": "This is decided by a person, not a token",
    "dependency_missing": "Task {task}: depends on no task at position {position!r}",
    "dependency_self": "Task {task}: depends on itself",
    "discard_needs_reason": "Say why the task is discarded in the comment",
    "discard_status": (
        "Only a task in To do or Blocked can be discarded; this one is {status}"
    ),
    "draft_changed_since_read": (
        "This draft changed after you read it: read it again before approving"
    ),
    "draft_edited_meanwhile": (
        "{by} changed this draft since you opened it: read it again before saving"
    ),
    "document_changed": "The document is {status} now, no longer as the agent left it.",
    "edited_meanwhile": (
        "{by} changed this since you opened it: read it again before going on"
    ),
    "email_invalid": "email must be an address",
    "export_unavailable": "{format} export is unavailable here: {reason}",
    "feedback_required": "feedback is required when decision is 'rejected'",
    "finding_not_found": "Finding not found",
    "folder_check_refused": (
        "On a deployment with several accounts, only an account that already "
        "belongs to a company, or the deployment's first account, may check a "
        "folder before creating a company"
    ),
    "folder_not_found": "Folder not found on {host}: {path}",
    "host_name_invalid": "not a host name: {value}",
    "intake_category_unknown": "Unknown category {category!r}; use {allowed}",
    "intake_decline_reason": "Declining needs a reason",
    "intake_duplicate_circle": "Intake item {item} duplicates this one",
    "intake_duplicate_of": "Name one intake item or one task it duplicates",
    "intake_duplicate_self": "A request cannot duplicate itself",
    "intake_item_not_found": "Intake item not found",
    "intake_needs_specification": (
        "Accepting as a specification revision needs the specification"
    ),
    "intake_needs_sprint": "Accepting as a task needs the sprint it joins",
    "intake_not_acceptable": "The request is {status}; it cannot be accepted",
    "intake_other_not_found": "Intake item {item} not found",
    "intake_snooze_date": "Snooze until a date in the future",
    "intake_specification_not_found": "Specification {specification} not found",
    "intake_specification_superseded": (
        "That specification was superseded; name the current one"
    ),
    "intake_sprint_closed": "Sprint {sprint} is {status}; pick an open sprint",
    "intake_status": "The request is {status}; it cannot become {target}",
    "intake_title_missing": "A request needs a title",
    "integration_checks_failed": (
        "The type check or the lint failed on the integrated branch: fix it, or "
        "merge it yourself"
    ),
    "integration_conflict": (
        "The integration stopped at a conflict: integrate again once it is resolved"
    ),
    "integration_error": "The integration could not run: integrate again",
    "integration_incomplete": (
        "A done task's branch was missing from the integration: it is not the "
        "whole sprint"
    ),
    "integration_no_commit_merge": "This integration names no commit to merge",
    "integration_no_commit_publish": "This integration names no commit to publish",
    "integration_no_evidence": (
        "This integration did not record its tasks' evidence: integrate again"
    ),
    "integration_not_found": "Integration not found",
    "integration_pending": (
        "The integration has not run yet: the workspace daemon did not answer"
    ),
    "integration_replaced": (
        "A newer integration of this sprint replaced the one you read: read its "
        "diff again"
    ),
    "integration_running": "An integration of this sprint is running",
    "integration_still_running": "The integration is still running",
    "integration_suite_failed": (
        "The suite failed on the integrated branch: fix it, or merge it yourself"
    ),
    "integration_unpublishable": "This integration cannot be published",
    "log_file_not_found": "Log file not found.",
    "memory_unavailable": (
        "Memory search is unavailable: it needs Postgres with pgvector's "
        "vector_memory table (db/init-db/init.sql). The knowledge graph is not "
        "needed."
    ),
    "model_catalogue_empty": "LLM proxy returned empty catalogue",
    "model_proxy_unavailable": "LLM proxy not available",
    "model_proxy_unreachable": "Could not reach LLM proxy",
    "model_service_unavailable": "LLM service unavailable",
    "move_sprint_archived": (
        "The sprint is archived: unarchive it before moving its tasks"
    ),
    "move_status": "Only a blocked or To do task can move to a sprint",
    "not_a_member": "Not a member of this company",
    "not_applicable_needs_note": "A test marked not applicable needs a note saying why",
    "not_authenticated": "Not authenticated",
    "not_in_team": "Not in this team",
    "note_already_wrong": "The note is already marked wrong",
    "note_not_found": "Note not found",
    "note_sprint_gone": "The note's sprint is gone",
    "notifications_person_only": "Notifications belong to a person, not a token",
    "override_done": "This decision was already overridden.",
    "override_not_agent": "The Manager agent did not decide this item.",
    "override_nothing": "Nothing to override.",
    "override_procedure_changed": (
        "The procedure is no longer active as the agent left it."
    ),
    "override_run_decided": "The run was decided again after the agent's approval.",
    "override_running": "This decision is being overridden already.",
    "override_task_carried": "The task was carried into another sprint.",
    "override_task_changed": (
        "The task is {status} now, no longer as the agent left it."
    ),
    "override_task_decided": "The task was decided again after the agent's acceptance.",
    "owner_action_nested": "An owner action cannot start another",
    "owner_action_person_only": (
        "An owner action needs a signed-in Owner, not an API token"
    ),
    "owner_run_not_found": "No such run",
    "pack_document_not_found": "No such document in the pack",
    "pack_not_draft": "The pack is {status}; compile a new one to approve.",
    "pack_not_found": "Documentation pack not found",
    "pack_write_needs_approved": "Only an approved pack is written to the repository.",
    "period_end_before_start": "until is before since",
    "period_reversed": "since is after until",
    "plan_criteria_without_specification": (
        "A task covers criteria, but the sprint names no specification."
    ),
    "plan_needs_approved_specification": (
        "The specification is {status}; only an approved one is planned from."
    ),
    "po_no_draft": "The PO gave no usable draft: {reason}",
    "procedure_exists": "That procedure is already active or proposed.",
    "procedure_not_found": "Procedure not found",
    "procedure_status_changed": "The procedure is {status}, not {expected}.",
    "project_folder_missing": "The company has no project folder to write to",
    "project_folder_unset": "The company has no project folder",
    "publication_no_request": (
        "This publication opened no pull or merge request to read comments from: "
        "open it on the platform, then publish again."
    ),
    "publication_not_found": "Publication not found",
    "question_not_found": "No such question",
    "reason_length": "Say why in {minimum} to {maximum} characters",
    "related_task_not_found": "Related task not found",
    "relation_archived": "A task of an archived sprint cannot be related",
    "relation_confirmed": "The relation is already confirmed",
    "relation_no_sprint": "Task {task} has no sprint",
    "relation_not_found": "Relation not found",
    "relation_not_proposed": "Only a proposed relation can be rejected",
    "relation_self": "A task cannot be related to itself",
    "relation_tasks_missing": "Both tasks must exist",
    "report_too_long": "a report covers at most {days} days",
    "resolution_accepted": "This resolution was already accepted",
    "resolution_no_drops": "The daemon observed no dropped line to accept",
    "resolution_not_found": "Resolution not found",
    "resolution_not_held": "Only a resolution held for a person can be accepted",
    "resolution_not_whole": (
        "The proposal was not kept whole, so it cannot be resent: resolve it by hand."
    ),
    "resolution_stale": (
        "The integration moved on: this resolution is no longer for the conflict "
        "it waits on. Integrate again."
    ),
    "review_agents_working": (
        "The task is {status} and still in the agents' hands; changes are "
        "requested when it waits for a person."
    ),
    "review_comment_not_found": "Review comment not found",
    "review_date_future": "The review date is in the future",
    "review_file_unchanged": "{path} is not among the files this run changed",
    "review_needs_text": (
        "Say what to change: a comment on a line, or the review's text."
    ),
    "review_qa_decides": (
        "QA decides this task. A person approves a delivery only when QA approved"
        " it and it waits for a person (a high-risk hold, or autonomy level 1)."
    ),
    "review_sprint_closed": (
        "The task's sprint is {status}: carry the task into a new sprint to give "
        "it another attempt."
    ),
    "review_task_carried": (
        "The task was carried into another sprint: review its new attempt there."
    ),
    "role_not_on_team": "{agent} is not on sprint {sprint}'s team",
    "role_required": "Requires {role} role",
    "routine_not_found": "Routine {routine} not found",
    "run_log_not_found": "Run log not found",
    "run_no_commit_merge": "This run's delivery names no commit to merge",
    "run_no_commit_publish": "This run's delivery names no commit to publish",
    "run_not_found": "Agent run not found",
    "run_not_on_branch": "This run was not delivered on a Git branch",
    "secret_name_invalid": "invalid secret name",
    "secret_not_found": "Secret not found",
    "specification_has_architecture": (
        "Architecture {architecture} was approved from it: revise it instead."
    ),
    "specification_has_sprint": (
        "Sprint {sprint} was planned from it: revise it to change it instead."
    ),
    "specification_no_previous": "No previous version to diff against",
    "specification_not_draft": (
        "The specification is {status}; revise it to get a new draft."
    ),
    "specification_not_found": "Specification not found",
    "specification_revision_needs_approved": (
        "Only an approved specification is revised; this one is {status}."
    ),
    "sprint_already": "Sprint is already {status}",
    "sprint_already_archived": "The sprint is already archived",
    "sprint_archived": "The sprint is archived",
    "sprint_closing": (
        "A sprint of this company is closing or a task is moving; try again"
    ),
    "sprint_edit_archived": "An archived sprint cannot be edited; unarchive it first",
    "sprint_halted": "Sprint is {status}",
    "sprint_is_archived": "Sprint is archived",
    "sprint_name_empty": "sprint_name cannot be empty",
    "sprint_not_archived": "The sprint is not archived",
    "sprint_not_found": "Sprint not found",
    "sprint_not_in_company": "Sprint {sprint} not found in this company",
    "sprint_not_integrated": "This sprint has not been integrated",
    "sprint_not_planned": "Only a planned sprint can start; this one is {status}",
    "sprint_scope_exceeded": (
        "Scope '{scope}' allows up to {limit} items, got {total}. Use scope 'L' "
        "or split this sprint."
    ),
    "sprint_stop_first": (
        "Stop the sprint first: only a planned, cancelled or completed sprint can"
        " be deleted or archived; this one is {status}"
    ),
    "sprint_too_many_tasks": (
        "Too many backlog items ({total}). Hard limit is {limit}. Split into "
        "multiple sprints."
    ),
    "statement_empty": "The statement is empty",
    "statement_missing": "The section has no statement to withdraw",
    "support_admin_required": "Requires support admin",
    "target_sprint_archived": "The target sprint is archived",
    "target_sprint_closed": "The target sprint is {status}: pick an open sprint",
    "target_sprint_full": "The target sprint already has {total} tasks",
    "target_sprint_not_found": "Target sprint not found in this company",
    "task_already_there": "The task is already in that sprint",
    "task_busy": "Task {task} is being worked on or moved; try again",
    "task_carried_over": "Task {task} was already carried over",
    "task_description_too_long": "The description is longer than {limit} characters",
    "task_edit_archived": "The sprint is archived: unarchive it to edit its tasks",
    "task_edit_nothing": "Nothing to change: the title and description are the same",
    "task_edit_status": (
        "A task in {status} cannot be edited: an agent or a reviewer is using it,"
        " or it is done. Edit it once it is in To do or Blocked."
    ),
    "task_has_acceptance_tests": (
        "Task {task} is checked by the acceptance tests of its sprint; moving it "
        "would leave them behind: send it back to work here instead"
    ),
    "task_has_dependencies": (
        "Task {task} waits for tasks of its sprint that are not done; moving it "
        "would drop them"
    ),
    "task_not_found": "Task not found",
    "task_not_in_company": "Task {task} not found in this company",
    "task_not_waiting": "Task {task} is not blocked waiting for a person",
    "task_sprint_archived": (
        "Task {task} belongs to an archived sprint; unarchive it first"
    ),
    "task_title_empty": "The title cannot be empty",
    "task_title_too_long": "The title is longer than {limit} characters",
    "team_description_length": "A team's description has at most {limit} characters.",
    "team_empty": "A sprint's team needs at least one role",
    "team_name_length": "A team's name has 1 to {limit} characters.",
    "team_name_taken": "A team with that name exists",
    "team_not_found": "Team not found",
    "team_role_invalid": "A team's role is Viewer or Manager, never Owner.",
    "team_role_not_hired": (
        "Unknown role {agent!r} for this sprint's team; the company hired: {hired}"
    ),
    "teams_person_only": "Teams are changed by a person, not a token",
    "ticket_not_found": "Ticket {ticket} not found",
    "ticket_not_yours": "You can only see your own tickets",
    "token_creates_token": "An API token cannot create API tokens",
    "token_not_found": "Token not found",
    "token_role_too_high": "A {own} cannot create a {role} token",
    "unarchive_first": "The sprint is archived: unarchive it first",
    "undo_impossible": "This delivery cannot be undone: {reason}",
    "undo_on_branch": (
        "This delivery was made on a Git branch: discard the branch instead"
    ),
    "variable_name_invalid": "not a variable name: {value}",
    "version_needs_approved_specification": (
        "The specification is {status}; a version is drafted for an approved one."
    ),
    "view_not_found": "View not found",
    "wiki_accept_status": "Only a proposed version can be accepted",
    "wiki_page_exists": (
        "There is already a wiki page {slug}: open it, or choose another identifier"
    ),
    "wiki_page_gone": "The page is gone",
    "wiki_page_not_found": "Page not found",
    "wiki_reject_status": "Only a proposed version can be rejected",
    "wiki_version_not_found": "Version not found",
    "workflow_not_found": "Workflow not found",
}

# The codes that travel inside an object ``detail``, and the fields of it their
# words use.
STRUCTURED: dict[str, tuple[str, ...]] = {
    "company_creation_refused": (),
    "folders_refused": (),
    "operator_not_configured": (),
    "not_operator": (),
    "operator_sso_required": (),
    "database_busy": (),
    "database_unavailable": (),
    "step_up_required": (),
    "step_up_locked": (),
    "step_up_failed": (),
    "step_up_sso_stale": (),
    "forge_disabled": (
        "forge_policy",
        "needed_policy",
    ),
    "idempotency_key_reused": (),
    "work_running": (),
    "open_work": (),
}


class Refusal(str):
    """A sentence of ``REFUSALS`` that knows its code and its parameters."""

    __slots__ = ("code", "params")
    code: str
    params: dict[str, Any]


# The parameters that are a list of the platform's own, and what joins them in
# the sentence (the page's ``errorText.ts`` joins them the same way). Any other
# is one value, shown as it came: a list or an object a caller sent is not ours
# to take apart.
JOINED_BY = {
    "allowed": ", ",
    "events": ", ",
    "known": ", ",
    "lifecycles": ", ",
    "names": ", ",
    "options": ", ",
    "problems": "; ",
    "schemes": " or ",
    "steps": " → ",
    "why": ", ",
}


def _listed(name: str, value: Any) -> bool:
    return name in JOINED_BY and not isinstance(value, str)


def say(code: str, **params: Any) -> Refusal:
    """The sentence of *code* with its *params* filled in."""
    text = Refusal(
        REFUSALS[code].format(
            **{
                k: JOINED_BY[k].join(map(str, v)) if _listed(k, v) else v
                for k, v in params.items()
            }
        )
    )
    text.code, text.params = code, params
    return text


def known(family: str, words: str) -> str:
    """*words* with its code (``<family>_<words>``) when the table has one: a
    text that is also stored, so the code is found from it."""
    code = f"{family}_{words.strip().lower().replace(' ', '_')}"
    return say(code) if REFUSALS.get(code) == words else words


def body(detail: str, /, **more: Any) -> dict[str, Any]:
    """An object ``detail`` that says *detail*: its ``code`` and parameters
    beside ``message``, and the fields the page reads, *more*."""
    said = beside(detail)
    coded = {"code": said["code"], **said["params"]} if said else {}
    return {**coded, "message": detail, **more}


def of(exc: BaseException) -> str:
    """What *exc* says, with its code when it was raised with one: ``str(exc)``
    gives a plain ``str``, which has lost it."""
    first = exc.args[0] if exc.args else None
    return first if isinstance(first, Refusal) else str(exc)


def _plain(value: Any) -> Any:
    """A number stays one, a refusal keeps its code beside its text; the rest is
    its whole text, as *detail* shows it. What JSON cannot hold (a number that is
    not finite, half of a surrogate pair) is text too: the answer must go out."""
    if isinstance(value, Refusal):
        return {"detail": str(value), **beside(value)}
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return str(value).encode("utf-8", "backslashreplace").decode("utf-8")


def beside(detail: Any) -> dict[str, Any]:
    """The fields served beside *detail*; none for a text with no code."""
    if not isinstance(detail, Refusal):
        return {}
    return {
        "code": detail.code,
        "params": {
            name: [_plain(item) for item in value]
            if _listed(name, value)
            else _plain(value)
            for name, value in detail.params.items()
        },
    }


def placeholders(code: str) -> set[str]:
    """The parameters the sentence of *code* names."""
    return {name for _, name, _, _ in string.Formatter().parse(REFUSALS[code]) if name}


__all__ = [
    "REFUSALS",
    "STRUCTURED",
    "Refusal",
    "beside",
    "body",
    "known",
    "of",
    "placeholders",
    "say",
]
