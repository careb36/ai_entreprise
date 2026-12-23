"""The refusals of a company's settings and of the pages that decide about them.

The second part of the table of ``refusals.py``, which reads it and states its
rules; say one with ``refusals.say``. A sentence that names a field takes it as
``field``, and the page shows the field's label. Refusals about a credential or
an address name the field and the rule, and quote a value only where the
sentence always did. ``did_*``, ``why_*`` and ``variable_part_*`` are the parts
other sentences are built from.
"""

from __future__ import annotations

SETTINGS: dict[str, str] = {
    "acknowledgement_days": "an acknowledgement lasts 1 to {limit} days",
    "acknowledgement_not_found": "Acknowledgement not found",
    "acknowledgement_reason": "say why, in at least {limit} characters",
    "anchor_key_invalid": "public_key: {problem}",
    "anchor_key_limit": "public_key: at most {limit} active keys; retire one first",
    "anchor_key_not_found": "retire_fingerprint: no such key",
    "anchor_key_registered": "public_key: already registered",
    "anchor_not_found": "No such anchor.",
    "anchor_settings_person_only": (
        "Anchor settings are changed by a person, not a token"
    ),
    "anchor_tag_needs_key": (
        "git_tag: register the SSH public key that signs the tags first"
    ),
    "approval_blocked": "{total} finding(s) block the approval.",
    "architect_format": (
        "The Architect's answer is not an architecture in the expected format"
    ),
    "authority_limit": "add_tsa_authority: at most {limit} active authorities",
    "authority_not_found": "retire_tsa_authority: no such authority",
    "authority_problem": "add_tsa_authority: {problem}",
    "authority_registered": "add_tsa_authority: already registered",
    "branch_name_invalid": "not a branch name: {branch}",
    "certificate_missing": (
        "tsa_cert_pem: the authority's certificate is needed to check its tokens"
    ),
    "certificate_not_pem": "tsa_cert_pem: not a PEM time-stamping certificate",
    "certificate_too_long": "tsa_cert_pem: too long",
    "certificate_wrong_use": "tsa_cert_pem: not a time-stamping certificate",
    "chain_empty": "The company's chain is empty.",
    "chat_connection_missing": "No connection configured",
    "chat_credentials_missing": (
        "post_credential and signing_secret: both required for a new connection"
    ),
    "chat_encryption_off": (
        "FERNET_SECRET_KEY is not set, so the credentials cannot be stored"
    ),
    "chat_not_connected": "The company has not connected {provider}",
    "chat_person_only": "Chat settings are changed by a person, not a token",
    "chat_provider_unknown": "Unknown chat provider",
    "checkpoint_anchor_mismatch": "anchors: an anchor no longer matches the chain",
    "checkpoint_anchor_not_found": "anchor_id: no such anchor",
    "checkpoint_chain_broken": "chain: not intact; a broken chain is an incident",
    "checkpoint_not_newer": "anchor_id: at or before the latest checkpoint",
    "checkpoint_not_verified": (
        "anchor_id: not verified with a key the factory does not hold ({reason})"
    ),
    "checkpoint_person_only": "Checkpoints are made by a person, not a token",
    "checkpoint_quorum": "anchor_id: fewer than {quorum} authorities verify this head",
    "checkpoint_row_differs": "anchor_id: the chain's row at its number differs",
    "column_bound": (
        "A workflow is bound to this column ({names}): an Owner unbinds it first"
    ),
    "column_label_empty": "A column needs a label",
    "column_label_too_long": "A label has at most {limit} characters",
    "column_limit": "A company has at most {limit} columns",
    "column_status_changed": "The card's status changed",
    "column_status_mismatch": (
        "A card moves only between columns of its own status; a move to another "
        "status is a status move"
    ),
    "connection_name_empty": "name must not be empty",
    "connection_name_taken": "a connection named {name!r} exists",
    "connection_not_found": "provider connection not found",
    "console_env_name": "not an environment variable name: {name}",
    "console_needs_git": (
        "a console producer needs the Git workflow: it works in the task's "
        "worktree, never in the person's checkout"
    ),
    "console_role": "not a role a console producer can work for: {role_name}",
    "console_unknown": "not a console producer: {producer}",
    "daemon_not_written": "The workspace daemon did not report {path} as written",
    "daemon_reply_unreadable": "The workspace daemon sent an unreadable reply",
    "daemon_said": "daemon: {reason}",
    "decisions_truncated": (
        "The {path} listing was truncated; the decisions cannot be numbered safely"
    ),
    "did_declared_the_emergency": "declared the emergency",
    "did_drafted_the_architecture": "drafted the architecture",
    "did_drafted_the_specification": "drafted the specification",
    "did_sent_the_intake_request": "sent the intake request",
    "did_started_the_sprint": "started the sprint",
    "document_order_keys": "document_order holds document keys (a-z, 0-9, _)",
    "document_order_twice": "document_order names {key} twice",
    "drops_file": "A dropped line names a file the proposal does not: {path!r}",
    "drops_limit": "At most {limit} dropped lines may be named",
    "drops_line": "A dropped line is one non-empty line",
    "drops_reason": "Each dropped line needs a reason",
    "edit_file_unknown": (
        "The edit names a file the proposal does not, or twice: {path!r}"
    ),
    "edit_files_missing": "The edit leaves files of the proposal out: {paths}",
    "edit_too_long": "The edit is longer than {limit} characters",
    "emergency_approved": "This emergency change is approved already.",
    "emergency_cap_used": (
        "the company used its {limit} emergency changes of the last {days} days."
    ),
    "emergency_declared_by_person": (
        "it is declared by a signed-in person, not an API token."
    ),
    "emergency_no_other": (
        "no other person who can approve could approve it afterwards."
    ),
    "emergency_not_found": "Emergency change not found",
    "emergency_off": "the company's policy turns emergency changes off.",
    "emergency_person_only": (
        "An emergency change is approved by a signed-in person, not a token."
    ),
    "emergency_reason_length": "say why in {minimum} to {maximum} characters.",
    "emergency_scope": "an emergency covers a release or a held delivery.",
    "field_between": "{field}: between {minimum} and {maximum}",
    "field_brace": "{field} has an unmatched brace",
    "field_choice": "{field} must be one of {allowed}",
    "field_colour": "{field} must be a colour as #RRGGBB",
    "field_command": "{field} must be one line of text (at most 500 characters)",
    "field_contrast": (
        "{field} {value} has a contrast of {ratio}:1 with {against}; at least "
        "{minimum}:1 is needed (WCAG 2.1 AA)"
    ),
    "field_flag": "{field} must be true or false",
    "field_integer": "{field} must be an integer",
    "field_list": "{field} must be a list of at most {limit}",
    "field_number": "{field} must be a number",
    "field_one_line": "{field} must be one line of plain text",
    "field_placeholder": (
        "{field} has an unknown placeholder {placeholder}; allowed: {allowed}"
    ),
    "field_range": "{field} must be between {minimum} and {maximum}",
    "field_required": "{field} is required",
    "field_text": "{field} must be text",
    "field_too_long": "{field} is longer than {limit} characters",
    "field_whole": "{field} must be a whole number",
    "font_size_range": (
        "font_size_pt must be from {minimum} to {maximum} in half points"
    ),
    "forge_policy_capped": (
        "This deployment allows at most {forge_limit!r} (FORGE_POLICY_MAX): "
        "{forge_policy!r} cannot be set"
    ),
    "github_failed": "GitHub API request failed",
    "github_rate_limited": "GitHub API rate limited",
    "github_said": "GitHub: {reason}",
    "header_line_break": "header {header!r} has a line break",
    "header_name_invalid": "{header!r} is not a header name",
    "header_reserved": "header {header!r} is set by La Fabrique",
    "import_format": "not a {format} file",
    "import_list": "{field} must be a list of objects",
    "import_name_missing": "the company needs a name",
    "import_no_company": "the file has no company content",
    "import_not_object": "the file must be an object",
    "import_too_many": "at most {limit} {field} in one import",
    "key_type": "only Ed25519 and ECDSA P-256 keys are accepted",
    "key_unreadable": "not an Ed25519 or ECDSA P-256 public key",
    "last_owner": "The company's last Owner cannot be removed",
    "limit_problems": "{problems}",
    "limit_unknown": "unknown limit {key!r}; known: {known}",
    "logo_empty": "the image is empty",
    "logo_not_base64": "image_base64 is not base64",
    "logo_not_found": "No such logo",
    "logo_too_large": "the image is larger than {limit} bytes",
    "logo_too_many_pixels": "the image has too many pixels",
    "logo_too_small": "the image must be at least {limit} pixels",
    "logo_too_wide": (
        "the image is {width}x{height} pixels; at most {limit} on each side"
    ),
    "logo_type": "the image must be a PNG or a JPEG",
    "logo_unreadable": "the image cannot be decoded",
    "margins_missing": "margins_mm must give top, right, bottom and left",
    "mcp_args_limit": (
        "args: at most {count_max} strings of at most {length} characters"
    ),
    "mcp_args_list": "{server}: 'args' must be a list of strings",
    "mcp_command_absolute": (
        "command: must be an absolute, normalized path on MCP_STDIO_ALLOWED_COMMANDS"
    ),
    "mcp_command_not_allowed": (
        "command: {command} is not on this deployment's MCP_STDIO_ALLOWED_COMMANDS"
    ),
    "mcp_command_not_path": "command: not a path",
    "mcp_cwd_absolute": "cwd: must be an absolute, normalized path",
    "mcp_env_invalid": "env: {name!r} is not a variable name",
    "mcp_env_refused": (
        "env: {name} changes how a program loads its code and is refused for a "
        "stdio server"
    ),
    "mcp_map": "{server}: '{key}' must map names to strings",
    "mcp_name_invalid": (
        "server name {server!r} must be 1-{limit} characters without '__'"
    ),
    "mcp_name_reserved": "server name {server!r} is reserved for a built-in toolbox",
    "mcp_needs_command": "{server}: a stdio server needs 'command'",
    "mcp_needs_url": "{server}: a {transport} server needs 'url'",
    "mcp_no_servers": "no servers given",
    "mcp_not_a_map": "expected an object mapping server names to definitions",
    "mcp_not_found": "MCP server not found",
    "mcp_not_object": "{server}: a server is an object",
    "mcp_read_only_list": (
        "{server}: 'readOnlyTools' must be a list of at most {limit} tool names"
    ),
    "mcp_roles_list": "{server}: 'roles' must be a list of role names",
    "mcp_secrets_unreadable": "the server's secrets cannot be read: {error}",
    "mcp_server_problem": "{server}: {problem}",
    "mcp_timeout": "{server} did not answer within {seconds}s",
    "mcp_timeout_invalid": "{server}: 'timeout' must be a positive number of seconds",
    "mcp_transport_unknown": (
        "{server}: unknown transport {transport!r}; use one of {allowed}"
    ),
    "mcp_unreachable": (
        "{server} could not be reached; the reason is in the backend's log"
    ),
    "model_connection_unknown": (
        "{field}: connection {connection} is not one of the company's"
    ),
    "model_empty_answer": "LLM call failed: empty response",
    "model_id_invalid": "{field}: not a model id",
    "model_ref_invalid": "{field}: a connection model is conn:<id>:<model>",
    "note_supersedes": "supersedes #{note}: not an active note of this sprint",
    "origin_not_github": "The daemon's origin is not a github.com repository",
    "override_document_gone": "The document is gone.",
    "override_not_draft": "The document is no longer a draft.",
    "override_published": (
        "A published branch cannot be taken back here: close the pull or merge "
        "request on the platform, and delete the branch there."
    ),
    "override_sprint_changed": "The sprint is no longer running as the agent left it.",
    "override_task_already_carried": (
        "The task was carried into another sprint already."
    ),
    "override_task_resumed": (
        "The agents took the task up again ({status}); it is no longer as the "
        "Manager agent left it."
    ),
    "owner_run_not_started": "The run could not start: {reason}",
    "plan_criteria_unknown": "Unknown criteria for this specification: {names}",
    "po_format": "The PO's answer is not a specification in the expected format",
    "policy_rule_reserved": (
        "{rule} is always decided by the client; no policy can hand it to the "
        "Manager agent"
    ),
    "policy_rule_unknown": "unknown rule: {rule}",
    "provider_host_private": (
        "{host}: {why}. A model server on a private network is used only when the"
        " operator lists its host in PROVIDER_PRIVATE_HOSTS"
    ),
    "provider_id_invalid": (
        "provider must be a models.dev id (e.g. deepseek, openrouter) or {compatible!r}"
    ),
    "provider_not_in_catalogue": "provider not in the catalogue",
    "provider_url_credentials": (
        "base_url must not carry credentials; use api_key or headers"
    ),
    "provider_url_invalid": "base_url must be an http(s) URL with a host",
    "provider_url_missing": "base_url is required for provider {provider!r}",
    "provider_url_query": "base_url must not carry a query or fragment",
    "quorum_range": "quorum: between 1 and {limit}",
    "quorum_unreachable": "quorum: {quorum} authorities needed, {active} active",
    "relation_exists": (
        "Tasks {task} and {other} are already related ({relation}, "
        "{relation_state}); remove that relation first"
    ),
    "repository_bound": "Repository is already bound",
    "repository_not_bound": "Repository binding not found",
    "review_incomplete": "Decide every listed item.",
    "review_self": "An Owner does not remove themselves in a review.",
    "revision_in_draft": "A revision is already in draft.",
    "routine_description": "description is over {limit} characters",
    "routine_revision_missing": "Routine {routine} has no revision {revision}",
    "routine_revision_same": "The routine already holds revision {revision}",
    "routine_title": "title must be 1 to {limit} characters",
    "run_in_house": (
        "This run is the factory's own: the platform verifies it from what it "
        "observed, and takes no evidence from a caller"
    ),
    "run_secret_encryption_off": (
        "run secrets need FERNET_SECRET_KEY: a run's secret is never stored in "
        "plain text"
    ),
    "schedule_time": "at must be a time HH:MM, 00:00 to 23:59",
    "schedule_timezone": "timezone must be an IANA name such as Europe/Madrid",
    "schedule_timezone_unknown": "unknown timezone {timezone!r}",
    "schedule_weekday": "weekday must be 0 (Monday) to 6 (Sunday)",
    "signing_secret_short": "signing_secret: too short",
    "slack_channel_invalid": "channel: a Slack channel id such as C0123ABCD",
    "slack_secret_invalid": "signing_secret: Slack's signing secret",
    "slack_token_invalid": "post_credential: a Slack bot token (xoxb-...)",
    "slack_workspace_invalid": "workspace_id: a Slack team id such as T0123ABCD",
    "sod_also": "{said} {also}",
    "sod_no_emergency": "No emergency change: {reason}",
    "sod_refused": "Segregation of duties: you {why}, so another person approves it.",
    "sod_solo_not_in_force": (
        "The single-person exception is granted but the company has more than one"
        " person who can approve."
    ),
    "stack_autofix_files": "each autofix command names 1 to {limit} files it writes",
    "stack_autofix_limit": (
        "autofix_commands must be a list of at most {limit} commands"
    ),
    "stack_autofix_path": "autofix_commands files are repository paths: {path!r}",
    "stack_autofix_shape": "autofix_commands holds objects with command and files",
    "stack_every_delivery_limit": (
        "every_delivery must be a list of at most {limit} commands"
    ),
    "stack_every_delivery_shape": (
        "every_delivery holds commands, or objects with command and folder"
    ),
    "stack_field_unknown": "unknown stack profile field: {key}",
    "stack_folder_field": "unknown field for folders.{folder}: {key}",
    "stack_folder_invalid": "not a folder of the repository: {folder!r}",
    "stack_folder_object": "folders.{folder} must be an object",
    "stack_folders_limit": "folders must be an object of at most {limit} folders",
    "stack_not_object": "the stack profile must be an object",
    "stack_probe_path": "probe_path must start with /",
    "stack_unknown": "unknown stack: {stack}",
    "teams_secret_invalid": (
        "signing_secret: the outgoing webhook's security token (base64)"
    ),
    "teams_tenant_invalid": "workspace_id: the Microsoft Entra tenant id",
    "teams_url_invalid": (
        "post_credential: not a Teams incoming webhook or Workflows URL"
    ),
    "template_logo_missing": (
        "The template's logo is missing or no longer matches its sha256"
    ),
    "template_logo_sha": "logo must be the sha256 of an uploaded logo, or empty",
    "template_logo_unknown": "logo is not a logo uploaded for this company",
    "template_version_not_found": "No such template version",
    "url_credentials_headers": (
        "{field}: credentials belong in the headers, not the URL"
    ),
    "url_credentials_secret": "{field}: credentials belong in the secret, not the URL",
    "url_https": "{field}: must be an https URL",
    "url_https_mcp": (
        "{field}: must be https (an operator allows http for a host with "
        "MCP_HTTP_ALLOWED_HOSTS)"
    ),
    "url_invalid": "{field}: not a URL",
    "url_private": (
        "{field}: the host resolves to a private, loopback, link-local or "
        "reserved address, or does not resolve"
    ),
    "url_private_webhook": (
        "{field}: the host resolves to a private or unreachable address (set "
        "WEBHOOK_ALLOW_PRIVATE_HOSTS to allow it)"
    ),
    "url_scheme": "{field}: must be an {schemes} URL",
    "variable_choice": "{name!r} must be one of: {options}",
    "variable_default": "the default of {name!r} is not one of its options",
    "variable_limit": "at most {limit} variables",
    "variable_name_shape": (
        "a variable name is 1 to 40 lowercase letters, digits or _, starting with"
        " a letter"
    ),
    "variable_options": "options of {name!r} must be a list of at most {limit}",
    "variable_part_default": "the default of {name!r}",
    "variable_part_option": "an option of {name!r}",
    "variable_part_value": "the value of {name!r}",
    "variable_required": "variable {name!r} is required",
    "variable_too_long": "{what} is over {limit} characters",
    "variable_twice": "variable {name!r} is declared twice",
    "variable_undeclared": "the description uses undeclared variable(s): {names}",
    "variable_unknown": "unknown variable(s): {names}",
    "webhook_encryption_off": (
        "secret: FERNET_SECRET_KEY is not set, so the secret cannot be stored"
    ),
    "webhook_events_list": "events: must be a list of event names",
    "webhook_events_unknown": "events: unknown {events}; known: {known}",
    "webhook_missing": "No webhook configured",
    "webhook_secret_missing": "secret: required for a new webhook",
    "webhook_secret_short": "secret: at least 16 characters",
    "why_a_private_or_local_address": "a private or local address",
    "why_resolves_to_a_private_address": "resolves to a private address",
    "wiki_citations_lost": "Citations no record supports any more: {names}",
    "wiki_citations_malformed": "Malformed citations: {names}",
    "wiki_citations_unsupported": "Citations no record supports: {names}",
    "window_calendar_unknown": (
        "unknown holiday calendar {calendar!r}; shipped: {shipped}"
    ),
    "window_date": "not an ISO 8601 date: {value!r}",
    "window_dates_limit": "holidays.dates is a list of at most {limit} dates",
    "window_day_missing": "an interval names at least one day (mon … sun)",
    "window_empty": (
        "an interval's start and end differ (00:00 to 24:00 is a whole day)"
    ),
    "window_interval_limit": "intervals is a list of at most {limit}",
    "window_preset_or_intervals": (
        "a run window has a preset or intervals, not both and not neither"
    ),
    "window_start": "an interval cannot start at 24:00",
    "window_time": "a time is HH:MM, 00:00 to 24:00: {value!r}",
    "window_timezone": "timezone is an IANA time zone name, such as America/Montevideo",
    "window_timezone_unknown": "unknown time zone: {timezone!r}",
}

__all__ = ["SETTINGS"]
