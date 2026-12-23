"""The refusals of workflows, reviews, exceptions, standards and views.

The third part of the table of ``refusals.py``, which reads it and states its
rules; say one with ``refusals.say``. The validator's and the engine's
reasons (``workflow_*``, ``engine_*``) also travel in the lists a page shows
beside a definition. ``kind_*`` and ``held_*`` are the parts other sentences are
built from.
"""

from __future__ import annotations

WORKFLOWS: dict[str, str] = {
    "binding_close_no_column": "the sprint's close is bound with no column",
    "binding_close_no_kind": "the sprint's close is bound for no task kind",
    "binding_column_not_todo": (
        "a column binding names a todo column; a column of {status} is a view "
        "over its status (I11)"
    ),
    "binding_done_column": (
        "a task closing done lands in the done status's own column; a custom done"
        " column is a view a Manager moves cards into, and a move between columns"
        " of one status runs nothing (I11): bind the done point with no column"
    ),
    "binding_kind": "a task kind or null",
    "binding_kind_mismatch": (
        "{name} applies to {kind}; this binding is for {bound_kind}"
    ),
    "binding_lifecycle": (
        "the {point} point takes a {wanted} workflow; {name} is a {given} workflow"
    ),
    "binding_point": "a binding point is todo, done or sprint_close",
    "binding_qa_kind_mismatch": (
        "{name} applies to {kind}; this binding is for {bound_kind} (QA's "
        "test-writing kind binds only a workflow for that kind)"
    ),
    "binding_taken": "this column and kind are bound: unbind first",
    "binding_taken_at_once": "this column and kind were bound at once",
    "binding_unbind_clash": (
        "unbound, {name} would apply to every task of its kind, as {other} "
        "v{version} already does: deactivate or bind one of them first"
    ),
    "binding_workflow_missing": "{name} has no active or draft version",
    "company_held": "The company cannot be deleted now: {names}",
    "company_name_length": "A company name has 1 to {limit} characters",
    "company_name_mismatch": "Type the company's name exactly to delete it",
    "daemon_could_not_read": "The daemon could not read the file: {reason}",
    "daemon_did_not_answer": "The workspace daemon did not answer: {reason}",
    "daemon_unreadable_diff": "The workspace daemon sent an unreadable diff",
    "engine_after_notify": "no step waits for a notify step: a notify never blocks",
    "engine_config": (
        "{step_type} with {key}={value!r} is not run yet; today's loop runs "
        "{key}={today!r}"
    ),
    "engine_join": (
        "{step} does not wait for {names}: every step after reviews side by side "
        "waits for all of them"
    ),
    "engine_lifecycle": "not a lifecycle the engine runs",
    "engine_notify_after_close": (
        "a notify step after the approve step would run when the task closes: "
        "bind an after-done workflow with a notify step to the done column, or "
        "rely on the webhook's task_done event"
    ),
    "engine_one_integrate": "a sprint workflow runs one integrate step",
    "engine_one_step": "a work workflow runs one {step_type} step",
    "engine_one_step_lifecycle": "a {lifecycle} workflow runs one {step_type} step",
    "engine_order": (
        "the steps must follow one another in the order {steps}; only reviews run"
        " side by side"
    ),
    "engine_second_step": "a second {step_type} step is not run yet",
    "engine_step_lifecycle": "a {step_type} step is not run in a {lifecycle} workflow",
    "engine_step_work": "a {step_type} step is not run in a work workflow",
    "engine_unready": "these steps never become ready: {names}",
    "exception_days": "days: 1 to {limit}",
    "exception_expired": "The request has expired; request it again",
    "exception_four_eyes": (
        "four_eyes: a second Owner approves the exception you requested"
    ),
    "exception_length": "{field}: {minimum} to {maximum} characters",
    "exception_not_found": "Exception not found",
    "exception_not_in_force": "The exception is not in force",
    "exception_not_requester": "Only the requester confirms alone; you can approve it",
    "exception_other_owner": (
        "not_single_owner: the company has another Owner, who approves it"
    ),
    "exception_owner_changed": (
        "recent_owner_change: an Owner was removed or demoted in the last 30 "
        "days; another Owner approves it"
    ),
    "exception_standard_unknown": (
        "standard_id: {standard!r} is not a catalogue standard nor one in force"
    ),
    "exception_state": "The exception is {status}",
    "field_from": "{field} must be from {minimum} to {maximum}",
    "field_millimetres": "{field} must be whole millimetres",
    "filter_condition_limit": "the filter has more than {limit} conditions",
    "filter_field_unknown": "the field {filter_field!r} cannot be filtered",
    "filter_group_limit": "a group has more than {limit} members",
    "filter_list": '"in" on {filter_field!r} takes a list of 1 to {limit} values',
    "filter_needs_value": "{operator!r} on {filter_field!r} needs a value",
    "filter_no_value": "the condition on {filter_field!r} has no value",
    "filter_operator": "the field {filter_field!r} does not take {operator!r}",
    "filter_too_deep": "the filter is nested deeper than {limit} groups",
    "filter_too_long": "the filter is over {limit} bytes",
    "filter_value": "{value!r} is not a value of {filter_field!r}",
    "held_owner_action_running": "owner_action_running",
    "held_sprint_running": "sprint_running",
    "import_file_state": (
        "{path} is {state} at the head of the default branch ({commit})"
    ),
    "import_no_commit": "The daemon's answer has no commit",
    "integration_already_running": "An integration of this sprint is already running",
    "integration_file_unchanged": (
        "{path} is not among the files this integration changes"
    ),
    "integration_git_off": (
        "The company's Git workflow is off: its tasks have no branches"
    ),
    "integration_line_unchanged": (
        "Line {line} ({side}) of {path} is not in the integration's diff"
    ),
    "integration_no_commit_review": (
        "This integration names no commit to review: integrate the sprint"
    ),
    "integration_no_done_task": "No task of this sprint is done",
    "integration_other_commit": (
        "The workspace daemon read another commit than the integration's"
    ),
    "kind_any_kind": "any kind",
    "migration_deferred": (
        "Deferred: the imported draft {names} already runs an every-delivery "
        "command and waits for an Owner's decision"
    ),
    "migration_done": "The every-delivery commands were already migrated once",
    "migration_not_again": "Not written again: {problem}",
    "migration_nothing": "No every-delivery command is left to migrate",
    "owner_branch_unknown": "{branch!r} is not a local branch the daemon lists",
    "owner_commit_unrelated": "That commit is not one on main that names this issue",
    "owner_confirmation_changed": (
        "What the confirmation showed has changed: preview again"
    ),
    "owner_confirmation_mismatch": (
        "The confirmation does not match these parameters: preview again"
    ),
    "owner_harness_missing": "The self-hosting harness is not available",
    "owner_issue_not_open": "#{issue} is not an open issue of {owner}/{repo}",
    "owner_run_not_running": "Run {run} is {status}, not running",
    "project_folder_unreadable": "The company has no project folder to read",
    "prompt_required": "Prompt is required",
    "protected_path_unchanged": (
        "{path} is not a protected path this integration changes"
    ),
    "protected_paths_need_approval": (
        "Protected paths are acknowledged in an approving review"
    ),
    "protected_paths_not_read": (
        "This company's protected paths are checked from the integration's diff, "
        "and it was not read for this commit: merge again"
    ),
    "protected_paths_off": (
        "This company does not hold protected paths: nothing to acknowledge"
    ),
    "role_unknown": "Unknown role {role_name!r}",
    "routing_band_limit": "model_policy.bands: at most {limit}",
    "routing_band_unknown": (
        "model_policy.bands: {band!r} is not low, medium, high or a range such as 1-2"
    ),
    "routing_band_value": "model_policy.bands.{band}: {problem}",
    "routing_no_band": "model_policy.bands: at least one band",
    "routing_value_invalid": "not a model id",
    "routing_value_missing": "a model id or a tier name",
    "sod_policy_range": "{field} is between {minimum} and {maximum}.",
    "sod_solo_more_people": (
        "The exception is for a company with one person who can approve; this one"
        " has more, so another person approves."
    ),
    "sod_solo_reason": "Say why in 10 to {limit} characters: it is kept in the audit.",
    "standards_draft_refused": (
        "The draft has refusals; fix the file and import it again"
    ),
    "standards_file_already": "the same file is already {status}",
    "standards_file_before": "the same file was {status} before",
    "standards_four_eyes": "four_eyes: another Owner activates what you imported",
    "standards_not_draft": "Version {version} is {status}, not a draft",
    "standards_on_host": (
        "command_on_host: a command standard runs only in the container or bwrap "
        "sandbox; the daemon reported {floor!r} and the company asks for "
        "{asked!r}"
    ),
    "standards_owner_changed": (
        "recent_owner_change: an Owner was removed or demoted in the last 30 "
        "days; another Owner activates it"
    ),
    "standards_single_owner": (
        "single_owner_reason: the only Owner activating their own import gives a "
        "reason of 10 to 500 characters"
    ),
    "standards_tolerance": (
        "unverifiable_tolerance is between {minimum} and {maximum}, or null for "
        "the default"
    ),
    "standards_version_not_found": "No such standards version",
    "view_group": "{value!r} cannot group tasks",
    "view_lock_manager": "Locking or unlocking a view takes a Manager",
    "view_name": "a view needs a name of 1 to {limit} characters",
    "view_order": "{value!r} cannot order tasks",
    "view_preferences_size": "The preferences are over {limit} bytes",
    "view_private_author": "Only its author makes a view private",
    "view_share_manager": "Sharing a view with the company takes a Manager",
    "workflow_activated_at_once": "another version was activated at once",
    "workflow_after_list": "'after' is a list of step keys",
    "workflow_after_self": "a step waits for itself",
    "workflow_after_twice": "'after' names a step twice",
    "workflow_after_unknown": "no step has key {key!r}",
    "workflow_approvers": "{value!r} or a subset of {known}",
    "workflow_before_verify": (
        "{step} would use the work of {other} before it is verified"
    ),
    "workflow_bound_for_other_kind": (
        "{name} is bound for {bound_kind}, and this version applies to {kind}: "
        "unbind it first"
    ),
    "workflow_changed": "the version changed while this was applied",
    "workflow_check_applies": "an object with only 'kind'",
    "workflow_check_kind": "'kind' is null or a task kind",
    "workflow_check_name": "a lowercase name of at most 64 characters",
    "workflow_check_object": "an object",
    "workflow_check_sprint_kind": "a sprint workflow applies to no kind",
    "workflow_check_version": "a whole number from 1",
    "workflow_close_reserved": (
        "the terminal guard ends every workflow; it cannot be placed"
    ),
    "workflow_config_field": "{step_type} allows no field {key!r} (allowed: {allowed})",
    "workflow_config_object": "'config' is an object",
    "workflow_config_value": "{key} is {problem}",
    "workflow_digest_mismatch": "the stored graph no longer matches its sha256",
    "workflow_field_unknown": "unknown field {key!r}",
    "workflow_invalid": "the validator refuses this version",
    "workflow_is_bound": "{name} is bound to a column: unbind it before deactivating",
    "workflow_key_invalid": "a lowercase key of at most 32 characters",
    "workflow_key_twice": "key {key!r} is used twice",
    "workflow_kind_taken": (
        "{name} v{version} is active for the same task kind: deactivate it first"
    ),
    "workflow_lifecycle": "one of {lifecycles}",
    "workflow_limit_ceiling": "{key} is at most {maximum}, a ceiling fixed in code",
    "workflow_limit_minimum": "{key} is a whole number from {minimum}",
    "workflow_limit_unknown": "unknown limit {key!r}",
    "workflow_name_invalid": "a lower-case name of 1 to 64 characters",
    "workflow_name_reserved": "names under {prefix} are the built-ins'",
    "workflow_name_taken": "{name} has versions: revise its latest instead",
    "workflow_needs_before": "{step_type} needs a {needed_type} step before it",
    "workflow_no_verify": "no verify step follows {step}",
    "workflow_not_text": "a definition holds a character that is not valid text",
    "workflow_not_an_object": "a definition is a JSON object",
    "workflow_one_of": "one of {allowed}",
    "workflow_parallel": "{step} and {other} have no order and share the worktree",
    "workflow_required_step": "a {lifecycle} workflow needs a {step_type} step",
    "workflow_revision_mismatch": "a revision keeps its name and its lifecycle",
    "workflow_rework_counting": "rework_counting is one of {allowed}",
    "workflow_role": "a catalogue role",
    "workflow_role_or": "{value!r} or a catalogue role",
    "workflow_same_reviewer": (
        "{step} and {other} are both reviews by {role_name}; a second review is "
        "another role's"
    ),
    "workflow_saved_at_once": "another version was saved at once",
    "workflow_steps": "a list of 1 to {limit} steps",
    "workflow_step_field": "unknown step field {key!r}",
    "workflow_step_object": "a step is an object",
    "workflow_tests_added": (
        "the company runs delivery tests, so {names} was added before verify"
    ),
    "workflow_too_large": "a definition is at most {limit} bytes",
    "workflow_type_not_allowed": "a {lifecycle} workflow allows {allowed}",
    "workflow_type_unknown": (
        "{value!r} is not a step type; the list is closed: {known}"
    ),
    "workflow_unsupported": "the worker cannot run this version as written yet",
    "workflow_wrong_status": "a {status} version cannot be {action}",
}

__all__ = ["WORKFLOWS"]
