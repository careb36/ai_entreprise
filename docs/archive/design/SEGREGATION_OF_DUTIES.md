# Segregation of duties and the periodic access review (issue #543)

Status: draft, written with the `threat-model` skill; a person reviews it
before it guides more work · Issues: #543, #831 (emergency changes, the review reminder),
#871 (the Manager agent held to its policy's author, intake requesters) · SDL practice 3 · Builds on teams
and effective roles (#512, `docs/archive/design/TEAMS_AND_USAGE.md`)

Taken from IT general controls audit practice and PCI DSS 4.0 (Requirement
6.5, change management: who requests or makes a change does not approve it,
emergency changes on their own path; Requirement 7.2.4, access reviewed
periodically, inactive accounts handled, service accounts inventoried).
Emergency changes (issue #831) follow COBIT 2019 BAI06.02 (Manage emergency
changes) and ITIL 4 change enablement's emergency change: expedited on their
own path, recorded, authorised after the fact within a set time, and
reviewed. Structure only; no text was copied.

## What is built

**(1) The rule, enforced.** At each approval point the backend compares the
account approving with the accounts that asked for or wrote the work, read
from records; when they are the same account, the approval is refused (403),
the refusal is an audit row (`sod_refused`, with the action, the subject, the
actor and the requesters) and nothing else changes. The rule is one pure
function, `services/platform/sod.decide`; `sod.enforce` applies it with the
company's policy.

| Approval point | Action | Who asked for the work (record) | Code |
|---|---|---|---|
| Accepting a held delivery from the web (`POST /v1/agent_runs/{id}/reviews`, `approve`) | `accept_held_delivery` | the account that started the task's sprint (`sprints.started_by_user_id`) | `services/loop/run_review._segregate` |
| Marking a held delivery done on the board (`PATCH /v1/backlog/{id}`, `status: done`), which the hold's note offers | `accept_held_delivery` | the same | `run_review.segregate_board_acceptance`, called by `routers/sprint.py` |
| The same from a Slack or Teams button (`routers/chat_interactions.decide`, which calls `submit_review`) | `accept_held_delivery` | the same | the same; the claimed message is released so another person can decide |
| Approving a specification (`POST /v1/specifications/{id}/approve`) | `approve_specification` | the person in `drafted_by` (whoever last wrote or revised the draft; an agent's draft names nobody) | `routers/specifications.py` |
| Merging a run into the base branch (`POST /v1/agent_runs/{id}/merge`) | `release` | the run's sprint's starter | `routers/reviews.py`, refused before the daemon is asked |
| Merging a sprint's integration (`POST /v1/sprints/{id}/integration/merge`) | `release` | the sprint's starter | `routers/integration.py`, idem; the merge now records `merged_by_user_id` |
| Approving a sprint's integration in a review (`POST /v1/sprints/{id}/integration/reviews`, `approve`) | `release` (subject `sprint_integration_review`) | the sprint's starter | `services/release/integration_review._segregate`, after the daemon's diff is read; a refusal writes only its `sod_refused` row |
| Approving another producer's run (`reviews` `approve`, or `POST /v1/agent_runs/{id}/approve`) | `approve_run` | the starter of the sprint its subject names | `run_review._segregate`, `routers/agent_runs.py` |
| Approving an architecture (`POST /v1/architectures/{id}/approve`) | `approve_architecture` | the person in `drafted_by` | `routers/architectures.py` |

The company's **mode** (`sod_policies.mode`, an Owner's setting, audited
`sod_policy_updated`) says which actions are held: `high_risk` (the default:
held deliveries, specifications, releases), `all` (adds other producers' runs
and architectures) or `off`. Opening a pull request (`publish`) is not an
approval here: the platform's own review and branch protection decide it.

A person is matched by account id, else by email. An **API token acts for
its creator** (`sod.actor_of` reads `api_tokens.created_by_user_id`, the
creator's account, and the email only on a token without it), so minting a
token does not get around the rule. With `AUTH_REQUIRED=false` and no token
there is no actor: the approval is `unattributed` and passes (a local demo).

**The single-person exception.** A company in which exactly one person can
approve (one member whose effective role is Manager or Owner, teams counted)
cannot separate duties. Its Owner may grant the exception with a reason of
10 to 500 characters (`POST /v1/companies/{id}/sod/exception`, audited
`sod_exception_granted`; withdrawn with `DELETE`, `sod_exception_withdrawn`).
It is honoured only while one person can approve: when a second person can
(a new Manager, or a Viewer whose team makes them Manager), the requester's
approval is refused again, with the reason. Each use is an audit row
(`sod_exception_applied`, with the reason) and is listed in the report.

**(2) The matrix and the violation report.** `GET /v1/companies/{id}/sod/report`
(Manager; `Cache-Control: no-store`; `services/management/sod_report.py`)
lists every approval recorded — held deliveries accepted and other runs
approved (`run_reviews`), specifications and architectures approved, run and
integration merges — with its requesters, approver and status:
`separated`, `exception` (the same person, matched to its
`sod_exception_applied` row), `violation` (the same person with no such row:
approved before this rule, or while it was off), `unattributed` (no recorded
requester) or `not_a_person` (an agent approved, such as the Manager agent
under its policy). `violations` lists both violations and exceptions; the
`sod_refused` rows are listed too. The matrix counts, per member (with their
effective role), per effective role and per agent role, how many times each
did each duty — request (sprints started), plan (drafts written), deliver
(runs by agent role), verify (the Verifier's verifications, QA's reviews, a
person's comments and change requests), approve, release (merges and
publications) — and flags a member who both requests and approves. All of
it is computed from rows the backend wrote; `AgentRunApproval.approver_name`
is a typed name, a claim, and is not read.

**(3) The access review.** `GET/POST /v1/companies/{id}/access-review`
(signed-in Owner only; `services/platform/access_review.py`). The listing
holds every member with their own role, their teams and roles, their
effective role, whether an SSO identity is linked, their chat links and their
last activity (the latest browser session use or SSO sign-in, observed), and
every API token that still works (role, creator, dates, last use). An
account with no activity, or none within `inactive_days` (90 by default), is
flagged inactive. The Owner decides each item, `confirm` or `remove`; the
POST is refused (422) until every listed item is decided, and an Owner does
not remove themselves (409). A removed member loses the membership and their
teams in the same transaction and their browser sessions end; a removed
token is revoked. The review is a row (`access_reviews`: the items as listed,
each decision, a summary, a note, whether it was on time) and an audit row
(`access_review_completed`, with the removed ids).

The schedule is a pure function (`access_review.schedule`): the next review
is due `review_interval_days` (90 by default) after the last one was
completed, or after the company's first audit row when there was none; it is
`scheduled` before that, `due` for 14 days, then `missed` until one is
completed, and a review completed while missed is recorded late
(`on_time: false`). With no record at all, one is due at once.

**(4) The service accounts inventory.** `GET /v1/companies/{id}/service-accounts`
(signed-in Owner only; `services/platform/service_accounts.py`): API tokens
(role and scopes, creator, age, last use, expiry, status), the outbound
webhook (host only, events), chat connections, the SSO client (whether it
holds a secret), model provider connections (whether they hold a key) and
GitHub webhook bindings, each with owner, scope and age; and for the
deployment, how the backend authenticates to NATS (method and user name),
that the daemon's credential is not observed from here, and whether
`LLM_PROXY_INTERNAL_TOKEN` is set. Never a value, a hash or a full URL.

**(5) Emergency changes** (issue #831). A Manager who asked for a release
or a held delivery, and whom the rule therefore refuses, may let it through
as an emergency with a reason: the review form's approval of a held delivery
(`POST /v1/agent_runs/{id}/reviews`, `emergency_reason`), a run's or a
sprint integration's local merge (`POST …/merge`, body `emergency_reason`)
and an integration's approving review. `sod.enforce` receives the reason;
only where it would refuse, `services/platform/emergency_changes.declare`
checks that the action is a release or a held delivery, that the actor is a
signed-in person (an API token never declares one), that the reason is 10
to 500 characters (collapsed to one line), that the company has not used
its cap (`sod_policies.emergency_cap`, 3 in a rolling 30 days by default, 0
turns the path off; counted and written under `locks.SOD_EMERGENCY`) and
that another person who can approve, neither the declarer nor a requester,
exists. It then records the row (`emergency_changes`: action, subject,
reason, the requesters read from the records, who, when, and the deadline,
`emergency_deadline_hours`, 72 by default) and its audit row
`sod_emergency_declared`, committed before the change, and the approval
goes through with the outcome `emergency`. Otherwise the refusal is the
usual 403 and `sod_refused` row, with why there is no emergency. Where the
rule does not refuse, the reason is not used. The same declarer asking
again for the same change while it is pending reuses it
(`sod_emergency_applied`): a retry after a failed merge, or the merge after
the integration's approving review, uses the cap once. A chat button and a
board move carry no reason, so they never declare one.

Another person approves it after the fact
(`POST /v1/companies/{id}/sod/emergencies/{change_id}/approve`, a signed-in
Manager, never a token, with an optional note). The same `sod.enforce`
holds that approval, as `approve_emergency_change`, held in every mode (an
Owner turning the rule off does not clear an emergency) and never under the
single-person exception; the requesters and the declarer are its conflicts.
It is audited `sod_emergency_approved`, recorded late when after the
deadline. The state is a pure function: `pending` until approved or past
the deadline, `approved`, `overdue`. The report lists every emergency change
with its state (`emergencies`, `emergency_counts`); an approval it covers is
`emergency` while pending or approved on time and a `violation` once overdue
or approved late. The access review shows the open ones, the inbox lists
them for a Manager to approve (counted in `total`), the brief and its mail
list every one declared in the window and the open ones with their reasons,
and the company's chat hears of each one (`chat_regressions`, information
only).

**The access review's reminder** (issue #831). While the review is `due` or
`missed`, `access_review.reminder` gives its state and due date: the inbox
shows it to a signed-in Owner (not counted in `total`), and the brief and
its mail show it.

**(6) The Manager agent held to its policy's author** (issue #871, threat
S13). The agent approves alone only what the company's `ManagerPolicy`
lets it, and the person who wrote or last changed that policy chose what
that is, so an approval the agent takes under it is held to the rule as
theirs (PCI DSS 4.0 Requirement 6.5: who requests a change does not approve
it, directly or through a delegate). Before the agent accepts a held
delivery, approves a run, a specification or an architecture, or merges
locally, `services/management/manager_sod.hold` calls `sod.enforce` with
the policy's author as the actor (`manager_policies.updated_by`, written
from the session by `PUT /v1/companies/{id}/manager_policy`, read by
`sod_requesters.person_of_record`: an email, or `api-token:<id>` for the token's
creator) and the item's requesters. When the rule refuses, the
`sod_refused` row is committed with the subject `via: manager_agent` and the
`manager_decision_id`, the agent does not act, and the suggestion settles
`not_allowed` with the sentence ("… who wrote or last changed the Manager
policy, started the sprint; … another person decides"), so the item stays
in a person's inbox. The mode, the single-person exception (its use audited
as `sod_exception_applied`) and `unattributed` (a policy with no recorded
author, such as one written with authentication off) apply as they do to a
person. The agent never declares an emergency. The report still lists the
agent's own approvals as `not_a_person`: the hold is at the time of the
approval, when the author is known.

**(7) Intake requesters** (issue #871, the intake queue of #532). A person
whose intake request became a task (`intake_items.outcome_task_id` of an
accepted request) or repeats one (`duplicate_of_task_id` of a duplicate)
asked for that task: `services/loop/sod_requesters` names them, `sent the
intake request`, for its held delivery, its runs and its branch's merge,
and for the sprint's integration, which releases every task of the sprint.
The sender is `submitted_by`, as the backend authenticated them (the
signed-in person's email, a chat identity's account, an API token's caller
standing for its creator); a declined, pending or snoozed request names
nobody. The sender of the request a specification revision came from is
not a conflict for the specification's approval: approving a specification
validates it against what the stakeholder asked for (ISO/IEC/IEEE
29148:2018, requirements validation), the sign-off this rule must not take
from them; its drafter stays the conflict. The report reads the same
functions, so an earlier approval by a sender now shows as a `violation`.

**The page.** `/company/duties` ("Duties and access", Owner menu;
`frontend/src/pages/CompanyDuties.tsx`) shows the policy (with the emergency
cap and deadline) and the exception, the access review with its schedule (a
missed one as an alert) and the open emergencies, the emergency changes with
their after-the-fact approval, the report and the inventory. The inbox shows
the open emergencies and the review's reminder; the review form, a run's
merge and an integration's merge offer "Approve as an emergency change".

Migration `0036` adds `sod_policies` and `access_reviews`; no existing row
changes, and a company without a policy row gets the defaults. Migration
`0072_sod_emergency` adds `emergency_changes` and the policy's
`emergency_cap` and `emergency_deadline_hours`, with their defaults.

## Assets

- The approval boundary itself: an approval is the evidence that a second
  person looked. Its value is that the approver is not the requester.
- The audit chain: refusals, exceptions, policy changes and reviews.
- Who can reach a company (members, effective roles, tokens).
- The names of service credentials (not their values, which never leave the
  places that hold them).

## Data flow and trust boundaries

```
Manager's browser ──B1── POST /reviews approve ──► run_review._segregate ──► sod.enforce ──► audit_log
Slack/Teams ──B9── signed interaction ──► chat_interactions.decide ──► submit_review ──► (same)
Manager's browser ──B1── POST /specifications/{id}/approve, /merge, /integration/merge ──► sod.enforce
Owner's browser ──B1── /sod/policy, /sod/exception, /access-review, /service-accounts
Manager's browser ──B1── GET /sod/report ──► run_reviews, specifications, architectures,
                                             run_publications, sprint_integrations, audit_log
Manager's browser ──B1── approve or merge + emergency_reason ──► sod.enforce ──► emergency_changes.declare
                         ──► emergency_changes, audit_log ──► outbox ──B9── Slack/Teams (information only)
Manager's browser ──B1── POST /sod/emergencies/{id}/approve ──► emergency_changes.approve ──► sod.enforce
```

No new boundary. The requesters are read from rows the backend writes from
the session (`started_by_user_id`, `drafted_by`), never from a request body
or an agent (B5).

## Threats

| ID | Boundary | STRIDE | Threat | Likelihood | Impact | Severity | Mitigation |
|---|---|---|---|---|---|---|---|
| S1 | B1 | E | The requester approves their own held delivery, specification or release | H | H | High | `sod.enforce` at each point; `tests/test_sod.py` (web review, board move, spec, merge, integration merge) |
| S2 | B9 | E | The requester approves from a chat button, a path the web check might miss | M | H | High | The chat decision calls the same `submit_review`; `test_a_chat_button_refuses_the_starter_and_keeps_the_message_open` |
| S3 | B1 | S/E | The requester mints an API token and approves with it | M | H | High | A token acts for its creator (`sod.actor_of`); `test_a_token_the_starter_made_is_refused_like_its_creator` |
| S4 | B1 | E | A Manager turns the rule off or grants the exception to approve their own work | M | H | High | Policy and exception are Owner-only, person-only (`routers/sod.owner_person`); every change audited; the exception is refused while two people can approve; tests for each |
| S5 | B1 | E | The exception granted while alone keeps working after the company grows | M | M | Medium | Eligibility re-checked at every use (teams counted); `test_the_exception_stops_when_a_second_person_can_approve` |
| S6 | B1 | R | A refusal or an exception leaves no trace | L | M | Low | `sod_refused` is committed before the 403 (the caller's rollback keeps it); `sod_exception_applied` carries the reason; tested |
| S7 | B1 | T | The requester is made to look like someone else (request body, typed name) | L | H | Medium | Requesters come only from session-written columns; `approver_name` and request bodies are never read |
| S8 | B1 | E | The Owner, alone, both requests and approves under a silent default | M | M | Medium | No silent bypass: without the exception a one-person company is refused too; the exception is explicit and listed |
| S9 | B1 | I | The report or the inventory leaks another company's data or a secret | L | H | Medium | Every query filters `company_id`; the inventory returns names, scopes and dates only (`test_the_inventory_names_owner_scope_and_age_never_a_value` asserts the token, webhook path and proxy token are absent); `no-store` |
| S10 | B1 | E | A Manager or token completes an access review and removes an Owner | L | H | Medium | Owner-only, person-only; the last Owner cannot be removed; an Owner does not remove themselves; tested |
| S11 | B1 | R | Access reviews stop and nobody notices | M | M | Medium | The schedule flags `missed`; a late review is recorded `on_time: false`; tested |
| S12 | B1 | D | A huge review payload | L | L | Low | At most 2000 decisions; every listed item must be decided, extra ones ignored |
| S13 | — | E | An agent (Manager agent) approves under a policy the requester set, an indirect path around the rule | M | M | Medium | The agent's approval is held by `sod.enforce` as its policy's author's (`manager_sod.hold`, issue #871); refused, it does not act and a person decides; `test_the_agent_does_not_approve_for_the_author_of_its_policy`, `test_the_agent_approves_when_its_policy_is_another_persons`, `test_the_policy_authors_api_token_and_the_single_person_exception` |
| S20 | B1, B9 | E | A person asks for work through the intake queue (a ticket, a chat command, an API token) and then approves it | M | H | High | Intake senders are requesters of the task their request became or repeats and of the sprint's integration (issue #871); `test_who_sent_the_request_a_task_came_from_cannot_accept_its_delivery`, `test_intake_senders_are_read_from_records_the_backend_authenticated` |
| S21 | B1 | D | A typed address in a request blocks a real member's approvals | L | L | Low | Only the sender the backend authenticated counts, and only for an accepted or duplicate request a Manager decided; with authentication off an anonymous support ticket's typed address is kept as the sender (residual) |
| S14 | B1 | E | The emergency path used routinely to skip the rule | M | H | High | A cap per rolling 30 days (`emergency_cap`, 3 by default, 0 turns it off), counted and written under `locks.SOD_EMERGENCY`; every one listed in the brief and its mail, the inbox, the report, the access review and the company's chat; an overdue one is a violation; `test_the_cap_per_period_stops_the_routine_use_of_the_path`, `test_the_brief_lists_every_emergency_and_its_mail_says_so` |
| S15 | B1 | E | The after-the-fact approver is the requester or the declarer | M | H | High | The same `sod.enforce` (`approve_emergency_change`), held in every mode and never excepted, with the requesters and the declarer as conflicts; `test_the_declarer_cannot_approve_their_own_emergency`, `test_a_requester_who_did_not_declare_it_cannot_approve_it` |
| S16 | B1, B9 | T | The reason, a person's text, injects markup or mentions into the chat, the mail or the page | M | M | Medium | One line, 10 to 500 characters; Slack gets it through `slack_escape`, Teams as a plain `FactSet` value, the mail as plain text, the page as React text; `test_the_chat_hears_of_it_with_the_reason_escaped`, the panel's test with markup in the reason |
| S17 | B1 | S/E | An API token, or a script holding one, declares or approves emergencies | M | H | High | Declaring needs a signed-in person (`actor.token_id` refused) and so does approving (the route refuses a token); `test_an_api_token_never_declares_an_emergency`, `test_a_token_or_another_company_never_approves_it` |
| S18 | B1 | R | A declared emergency leaves no trace when the change then fails | L | M | Low | The row and its audit row are committed before the change, as the exception's audit row is; ITIL reviews every emergency change, so a failed one still waits for its after-the-fact approval; a retry by the declarer reuses it; `test_a_retry_of_the_same_release_reuses_its_pending_emergency` |
| S19 | B1 | E | An emergency nobody else could ever approve (a one-person company) | M | M | Medium | Refused at declaration when no other Manager or Owner, neither declarer nor requester, exists; such a company uses the explicit single-person exception; `test_no_emergency_when_nobody_else_could_approve_it_afterwards` |

Assume breach: if `sod.enforce` were bypassed at one point, the report still
lists the approval as a violation from the records, so the control fails
visibly rather than silently.

## Tests that prove the mitigations

`backend/tests/test_sod.py` (S1–S8: each refusal, the token, chat) and
`test_sod_policy.py` (the policy and the exception, the report's statuses
and matrix),
`backend/tests/test_access_review.py` (S9–S12: the schedule, inactivity,
the listing with team roles, decisions and removals, the missed flag and the
late record, the inventory without values),
`backend/tests/test_sod_emergency.py` (S14, S15, S17–S19: the declaration,
the cap, the reuse, the after-the-fact approval) and
`test_sod.py`'s intake cases (S20) and `test_manager_agent_safety.py`'s
S13 cases,
`test_sod_emergency_reads.py` (S14, S16: the report's statuses, the access
review, the brief and its mail, the inbox and the reminder, the chat, the
policy), `frontend/src/pages/CompanyDuties.test.tsx`,
`frontend/src/components/EmergencyChangesPanel.test.tsx`, the emergency
cases of `ReviewPanel.test.tsx`, `PublishBranch.test.tsx` and
`IntegrationActions.test.tsx`, and the menu cases in
`frontend/src/AppNavigation.test.tsx`.

## Residual risks

- A person moving a task QA did not approve (blocked for another reason) to
  done is a person's move, recorded as a task event, not an approval this
  rule holds; only the held delivery's acceptance is.
- `drafted_by` keeps the last person who wrote the draft; an earlier editor
  who later approves is not seen. Accepted until edits are recorded as events.
- Closed (issue #512): a token's creator was found by email, so a creator
  who changed address could approve their own request with their token, and
  whoever took the old address was refused. `sod.actor_of` now reads
  `api_tokens.created_by_user_id` (migration `0048`), as the role cap does;
  only a token the migration could not match to an account is still found by
  email. `tests/test_sod.py`: a renamed creator refused, a reused address not
  blocking its new holder.
- An API token minted while authentication was off has no recorded creator;
  its approvals are `unattributed` and pass. Such tokens show in the access
  review and the inventory with no owner, to be removed there.
- A run ingested from another producer names no submitter; its requester is
  the sprint its subject names, else it is `unattributed`.
- The exception's audit row is written before the approval; if the approval
  then fails (a blocking check), the row stays and the report does not count
  it (it matches exceptions only to recorded approvals).
- A specification approval that uses the exception commits its audit row
  first, which releases the row lock taken by the route; acceptable for a
  one-approver company.
- An emergency change's declaration is committed before the change; a change
  that then fails leaves its emergency pending, approved after the fact like
  any other (the approver reads what the records show was done).
- S13 holds the agent to the person who last changed the policy; an earlier
  author whose rules a later change kept is not seen, as `drafted_by` keeps
  the last drafter. The policy's author is matched by email (or a token's
  creator), so an author who changed address is matched only by the token.
- With authentication off, a support ticket's sender is the address the form
  was given (S21); approvals then have no actor and pass as `unattributed`.
- The cap is company-wide: one Manager can use all of it. Each use is listed
  by name in the brief, the inbox and the chat, and the Owner lowers the cap
  or sets it to 0.
- A chat button and a board move carry no reason, so they never declare an
  emergency; the review form does.
- Teams renders a markdown subset in a `FactSet` value; the reason goes there
  as the record's other values already do (bounded, one line).
- An after-the-fact approval accepts what was done; one found wrong is undone
  through the existing paths (send back, undo a delivery).

## Next (designed, not built)

Nothing from this design remains. Intake requesters and S13 were built in
issue #871.
