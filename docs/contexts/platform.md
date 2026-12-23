# The platform context

The infrastructure every context may use: audit writes, locks, Glassroom,
tokens, health, the knowledge graph reader, and the people side (sign-in,
teams, segregation of duties, company settings). Read this before changing
`backend/app/services/platform/`; each module's docstring has the detail. It
knows nothing of tasks, runs or a company's decisions.

- **Folder:** `backend/app/services/platform/`
- **May import:** [contracts](contracts.md). Every context but contracts may import it.
- **Interface:** `access_review`, `acknowledgements`, `agent_service`, `audit_anchors`, `company_limits_setting`, `company_standards_proposals`, `company_standards_setting`, `egress`, `emergency_changes`, `engram_processor`, `forge_policy_setting`, `glassroom`, `hooks`, `in_process_principal`, `locks`, `mail`, `memory_graph`, `notifications`, `orchestration_metrics`, `protected_paths_setting`, `rework_mentions`, `rfc3161`, `run_window_setting`, `sod`, `standard_exceptions`, `teams`, `wstg_catalogue`.
- **Modules:** `access_review`, `acknowledgements`, `agent_service`, `anchor_keys`, `api_tokens`, `audit_anchor_export`, `audit_anchor_git`, `audit_anchors`, `audit_checkpoints`, `audit_git_tag`, `capabilities`, `company_creation`, `company_limits_setting`, `company_removal`, `company_standards_proposals`, `company_standards_review`, `company_standards_setting`, `directory_client`, `dns_client`, `egress`, `emergency_changes`, `engram_processor`, `forge_policy_setting`, `glassroom`, `healthcheck`, `hooks`, `idempotency`, `in_process_principal`, `invitations`, `locks`, `login_signals`, `login_throttle`, `mail`, `memory_graph`, `notifications`, `oidc`, `oidc_client`, `orchestration_metrics`, `password_change`, `protected_paths_setting`, `readiness`, `registration`, `rework_mentions`, `rfc3161`, `run_secrets`, `run_window_setting`, `scim_directory`, `scim_group_protocol`, `scim_group_sync`, `scim_groups`, `scim_marks`, `scim_protocol`, `scim_schemas`, `scim_tokens`, `scim_users`, `service_accounts`, `sessions`, `sod`, `sso_connections`, `sso_directory`, `sso_directory_reader`, `sso_directory_sync`, `sso_domains`, `sso_flow`, `sso_group_approvals`, `sso_group_config`, `sso_group_review`, `sso_group_sync`, `sso_groups`, `sso_link`, `sso_metrics`, `sso_team_control`, `standard_exceptions`, `teams`, `token_usage`, `wstg_catalogue`.
- **HTTP adapters:** `healthcheck` (the LLM proxy's probe), `oidc_client`, `directory_client` (Microsoft Graph and the Google Directory API, fixed hosts, for the directory group sync; issue #716). `dns_client` is the DNS resolver adapter, held to the same shape (returns data, raises `DnsNameNotFound` or `DnsUnavailable`).

## How it works

Routers in `backend/app/routers/` resolve the caller, check the company role
and call these modules. Every write that matters is an audit row
(`agent_service.py`), and a company setting changes only through an audited
setter that records both values and who acted. Work that several backend
replicas could run is guarded by advisory locks (`locks.py`). The platform
also owns the pieces outside `services/` listed under Infrastructure.

## Rules

- All data is scoped by `company_id`. Company ownership is resolved from the
  caller's membership and existing records, never from payload metadata.
- Roles are Owner > Manager > Viewer. Access is checked against the
  **effective role**: the higher of the membership role and the roles of the
  person's teams in that company. A team never makes anyone a member and
  never reaches another company.
- Who may call each route is data, `docs/architecture/authorization.json`;
  `tests/test_authorization_matrix.py` fails on an undeclared route.
- Owner-only settings (SSO, teams, SoD policy, access review, protected
  paths, forge policy, run window, limits, standards) need a signed-in human
  Owner. An API token is refused whatever its role. An API token acts for its
  creator and is refused once it exceeds the creator's current effective role
  or the creator has left.
- Secrets (SSO client secret, run secrets, credentials) are Fernet-encrypted
  and never returned. Refresh tokens, CSRF values, invitation tokens and SSO
  states are stored only as hashes.
- A hash is computed here over the bytes received, never taken from a file,
  request or daemon (standards sets, audit anchors).
- An outgoing request to a URL a company chose goes through `egress.py`:
  resolved once, refused unless every address is public, connected to by
  that address so DNS rebinding cannot steer it.
- Memory (pgvector, Neo4j) is prompt context, never evidence. A reviewer's
  rework text is a claim; metrics built from it say what reviewers wrote.
- A company setting is never inferred from the project (protected paths in
  particular). Closed history rows (team periods, access reviews, audit
  chain) are never edited or deleted, except audit rows the operator archived
  below a verified chain checkpoint (`audit_checkpoints`, issue #872).
- The audit encodings are stored formats: the row signature
  (`audit_signing.canonical_payload`), the chain (`audit_chain.CHAIN_VERSION`)
  and the anchor statement (`audit_anchors.STATEMENT_VERSION`) each have
  known-answer vectors in `test_audit_chain.py` and `test_audit_anchors.py`
  (issue #901). A change to one needs a new version and its own vector, and
  every older version stays verifiable; a vector is never edited to make a
  test pass.

## Components

### Infrastructure

- `backend/app/main.py`: the FastAPI app, its lifespan, middleware and routers.
- `backend/app/off_loop.py`: a route or dependency that uses the database is a
  `def`, so FastAPI runs it on a thread; what it awaits goes to the event loop
  with `on_loop`. An `async def` with a session fails `test_process_state.py`,
  and a query a request runs on the loop fails the test that made it
  ([decision](../design/worker-process-role.md)).
- `backend/app/request_database.py`: at most 15 requests hold a session at
  once; the next waits on the loop, 10 s, then 503 `database_busy`. In a
  request a statement ends after 30 s and a silent server is cut after 35 s:
  503 `database_unavailable`. A signed body is read by a dependency declared
  before the session, so a slow sender holds no slot.
- `backend/app/rate_limit.py`: one request budget per caller over the whole
  API (`RATE_LIMIT_DEFAULT`, issue #954), a plain ASGI middleware inside CORS
  that passes streams on untouched. `caller_key` names the caller; a route
  that limits itself per caller passes it to `security.limiter`.
- `backend/app/migrations.py`, `backend/alembic/`: Alembic owns the schema.
  Startup refuses a database behind head unless `DB_AUTO_UPGRADE=true`. How
  to write a migration: `CONTRIBUTING.md` §5. `migration_lock.py` runs one
  migration at a time across replicas, with a bounded wait.
- `backend/app/nats_client.py`: JetStream work-queue streams
  (`task.assign`, `workspace.deliver`, `workspace.delivered`) with durable
  pull consumers; core NATS with a warning when JetStream is missing.
  Credentials and TLS come from `app/nats_auth.py`. `app/nats_connection.py`
  keeps the connection's state for `/health`, logs each change and has the
  library reconnect for as long as the backend lives.
- `backend/app/lifecycle.py`: starts the background workers and keeps them
  running: one that ends is logged and started again after 5 s, doubling to
  5 minutes.
- `backend/app/worker_runtime.py`: the thread and event loop the workers run
  on, apart from the API's, with their own NATS connection
  ([decision](../design/worker-process-role.md)). A query that hangs there
  leaves the API answering; `/health` then says `workers: stalled`.
- `backend/app/process_roles.py`, `backend/app/worker.py`: what a process does
  (`BACKEND_ROLES`) and the entry point of the workers alone. A new background
  loop must be safe in two processes at once: a lock, a lease or a queue group.
- `backend/janitor/main.py`: the daily maintenance container (retention,
  pgvector reindex); `heartbeat.py` records each cycle for the container's
  healthcheck. `scripts/backup.sh` backs up and restores Postgres.
- `readiness.py`: `/health/ready`, 503 while Postgres does not answer or the
  schema is behind the code, on a thread and a connection of its own with a
  bound on every wait. NATS and the LLM proxy never make the backend unready,
  and a schema ahead of the code does not either. `/health/live` asks nothing.
- `healthcheck.py`, `capabilities.py`: `/health` and `/health/deep`, with
  each capability `on`, `off` or `degraded` and a reason, never a setting's
  value. `verification` is `degraded` while delivery tests are off or the
  default sandbox is `host`, whatever a company acknowledged.

### Locks and replicas

`locks.py` holds a Postgres session-level advisory lock that never waits: a
replica that does not get it skips, and a dead replica's lock goes with its
connection. `replicas.py` is a module of [loop](loop.md) that uses it: a task
is claimed by a conditional `UPDATE … WHERE status = 'todo'`, the task lock
is the worker's lease, and only unheld `in_progress` tasks are recovered. A
task recovered `TASK_RECOVERY_LIMIT` times (default 3) with no progress
between is blocked for manual triage instead, so a task that stops its
backend is not redispatched forever (issue #901). A sprint closes once.

### A repeated creation (`Idempotency-Key`)

`idempotency.py` (issue #998): `POST /v1/init_company`,
`POST /v1/companies/import` and `POST /v1/start_sprint` accept an `Idempotency-Key` header
(`routers/idempotent.py`), and the same request sent again with it gets the
first result. Without the header nothing changes. It follows the IETF draft
`draft-ietf-httpapi-idempotency-key-header-09` and Stripe's idempotent requests.

- **Scope:** one caller (an account, or one API token) and one endpoint. The
  caller's role is checked before the key is looked at. With authentication
  off, every caller is the same one.
- **One transaction:** the key's row in `idempotency_keys` is committed with
  the work, with the result and the sha256 of the request. A failure stores
  nothing, so its key can be sent again. A route that takes the header must
  commit once, after `Attempt.keep`: a helper that commits earlier breaks this.
- **The guarantee** is the unique constraint on caller, endpoint and key: a
  second transaction cannot store the key and rolls back with its work.
  `locks.held_by_transaction` only refuses a repeat early, while the first runs.
- **Answers** (`{"code", "message"}`): 400 `idempotency_key_invalid` (1 to 255
  printable characters, quoted or not), 409 `idempotency_in_progress`, 422
  `idempotency_key_reused` (the same key with other content).
- **Retention:** at least 24 hours; the janitor deletes older rows once a day,
  and a company's rows go with the company. A key sent after that is new.

`test_replicas.py` races the three routes on Postgres (the e2e workflow), with the
lock and without it.

### Memory architecture

- **pgvector** (`vector_memory`): semantic memory for retrieval. Without the
  table the memory routes answer 503. A search compares only rows embedded
  by the query's model.
- **Neo4j** (optional, `NEO4J_ENABLED`): immutable Engram nodes for file
  lineage. Off, nothing is written and `memory_graph.py` answers "not
  recorded". `engram_processor.py` writes the engrams (step 10 of
  [the sprint loop](../SPRINT_LOOP.md)).

### Auth and multi-tenancy

- **Passwords and sessions** (`backend/app/passwords.py`, `sessions.py`,
  `login_throttle.py`): bcrypt, at least `PASSWORD_MIN_LENGTH` at
  registration. Login starts a refresh-token family and sets HttpOnly
  cookies; each refresh token rotates exactly once, and reuse revokes the
  family. A cookie-authenticated unsafe request needs `X-Fabrique-CSRF`.
  Login is rate-limited per address and per account. Design:
  [`SESSIONS.md`](../archive/design/SESSIONS.md). Refused sign-ins and
  backoff locks are signals (`login_signals.py`, issue #836): counted in
  `/metrics` by a fixed reason, one `WARNING` line per lock naming the user
  id or a hash of the email, and a `login_backoff_locked` audit row per
  company of an existing account, written after the answer is sent.
- **Changing a password** (`password_change.py`): `POST /v1/auth/password`
  for the signed-in person (an API token or an owner action gets 403). The
  current password is checked under the sign-in's backoff, the new one by
  `check_new_password` and must differ. Every session family of the person
  is revoked and a browser session gets a new one; the change, the
  revocations and the audit rows are one commit. A forgotten password is
  reset on the server (`backend/app/reset_password.py`, audited as
  `password_reset_by_operator`). One audit row per company of the person,
  never a password or hash. Either way the person gets one security notice,
  `password_changed` (in their first company, by mail where SMTP is set;
  OWASP ASVS 4.0.3 V2.2.3). No Owner resets another member's password.
  [Design](../design/change-password.md).
- **Step-up** (`backend/app/step_up.py`): a fresh re-authentication in the
  request that starts a dangerous owner action (a protected `land_branch`,
  `push_main`, `close_issue`):
  the password, checked with bcrypt and the same per-account backoff as the
  sign-in, or for an SSO-only account a session whose SSO sign-in is under
  five minutes old. The password is never stored or audited; the start's
  audit row names the proof (`password`, `sso_recent`).
  [Design](../design/owner-actions.md), threat L1.
- **Operators of the deployment** (`auth_policy.operator_refusal`,
  `require_operator`): the accounts of `OPERATOR_EMAILS`, for the owner
  actions on the deployment's own repository. Empty: nobody. Where the email's
  domain is verified by DNS for an enabled SSO connection, the account must
  hold an identity of that provider for the same address.
- **Email addresses** are compared by one rule, `contracts/emails`.
  Registration answers alike for a new and a taken address.
- **Invitations** (`invitations.py`): an invite adds nobody and answers the
  same whether the address exists. Only acceptance creates a membership; an
  invitation is used once. A Manager invites up to Manager; only an Owner
  invites an Owner. It is accepted with its token; without it only when an
  identity provider verified the address (`registration.email_proved`).
- **Registration** (`registration.py`, issue #952): `REGISTRATION_MODE`
  (`open`, `invite`, `closed`) decides who may register; the first account of
  an empty instance is claimed under `locks.REGISTRATION`. A refusal depends
  on the mode, the token and whether any account exists, never on the
  address. SSO and SCIM provision in every mode. `/v1/capabilities` tells the
  sign-in pages the mode, whether anyone may register now and the password
  rule.
- **Creating companies** (`company_creation.py`): unless the mode is `open`,
  an Owner of a company or the instance's first account; reading folders on
  the daemon's computer outside a company also admits a Manager
  (`auth_policy.require_company_creation`, `require_folder_access`).
- **Single sign-on** (`sso_connections.py`, `sso_flow.py`, `oidc.py`,
  `oidc_client.py`, `sso_link.py`): one OIDC connection per company. The ID
  token is validated here (signature against JWKS, `iss`, `aud`, expiry,
  nonce). An IdP is trusted only within its company: an existing account is
  linked by email only when it belongs to this company and no other.
  Requiring SSO leaves break-glass Owners (`SSO_BREAK_GLASS_EMAILS`). Design:
  [`SSO.md`](../archive/design/SSO.md).
- **Domain verification** (`sso_domains.py`, `dns_client.py`,
  `sso_metrics.py`): only a domain proved by a DNS TXT record lets SSO
  create or link an account. A transient DNS failure changes nothing; 14
  days without a definite positive answer (since `verified_at`) set a
  verified domain unverified (`lapsed_unconfirmed`), audited with that
  reason and notified to the Owners in the same commit. The legacy grace is
  off for a deployment with no legacy domain, 14 days elsewhere. Re-check
  and lapse counts go to `/metrics`, never by company, domain or person.
  So do the directory group sync's runs, requests, membership changes,
  cycles and stale connections. Every failed periodic re-check (a scheduled
  domain re-check or a directory sync run) is also counted in
  `fabrique_sso_recheck_failures_total` by provider and reason class
  (issue #684).
- **Group mapping** (`sso_groups.py`, `sso_group_sync.py`,
  `sso_group_config.py`, `sso_group_approvals.py`, `sso_team_control.py`,
  `sso_group_review.py`): IdP groups mapped to SSO-managed teams, capped at
  Manager. Only a present empty claim removes; an absent, overage or
  malformed claim changes nothing. A Manager mapping needs a second Owner's approval
  (or the only Owner's reasoned confirmation).
  Design: [`SSO_GROUP_MAPPING.md`](../archive/design/SSO_GROUP_MAPPING.md).
- **Directory group sync** (`sso_directory.py`, `sso_directory_reader.py`,
  `sso_directory_sync.py`, `directory_client.py`; router `sso_directory.py`;
  issue #716): a background loop, never the sign-in path, reads each
  enabled connection's groups from Microsoft Graph (`getMemberGroups`) or
  the Google Directory API (`groups.list`) with the connection's own
  read-only credential (Fernet-encrypted, never returned, refused without a
  key), by the person's directory id that the sign-in recorded from the
  validated token (Entra `oid` of the connection's tenant, Google `sub`).
  It applies the mapping through `sso_group_sync.evaluate_for` and
  `record`, as a sign-in does, with `sso-directory-sync:<id>` as the actor
  and `source = directory_sync`. Nothing applies until every read of the
  run succeeded; a failure names its reason, is counted in `/metrics` and
  backs off (5 minutes doubling to 6 hours, `Retry-After` honoured); a run
  that would remove over 20% of the mapped memberships is held until an
  Owner releases it. One replica at a time (`locks.SSO_DIRECTORY_SYNC`),
  each person under `locks.SSO_GROUPS`. Design and threat model:
  [`sso-group-sync.md`](../design/sso-group-sync.md).
- **SCIM 2.0** (`scim_tokens.py`, `scim_users.py`, `scim_directory.py`,
  `scim_marks.py`, `scim_protocol.py`; routers `scim.py` and `sso_scim.py`;
  issue #717): one endpoint per SSO
  connection, `/v1/scim/v2/{connection_id}`, authenticated by that
  connection's own bearer token (an Owner issues and rotates it; only its
  sha256 is stored; it is refused under any other connection's path).
  Deactivating a User (`active: false` or DELETE) removes the membership and
  its teams, revokes the API tokens the person created in the company and
  every session they hold, with one audit row naming the token and the
  request as observed (sha256 of the bytes received, never the body). The
  last Owner and break-glass accounts are out of reach. Provisioning follows
  the sign-in's rules (auto-join, a DNS-verified domain, the default role,
  never an existing account, never Owner). A connection sees only its
  company's people (`scim_directory`: one set-based query for visibility,
  count and page). A SCIM deactivation is marked (`scim_marks`): the
  person's SSO sign-in does not rejoin through auto-join, and an Owner's own
  membership change (invitation, removal, access review) clears the mark.
  Every Owner removal takes `locks.COMPANY_OWNERS` before counting Owners;
  token issue and revocation take `locks.SCIM_TOKEN`; a resource write takes
  `locks.SCIM_USER` and is a conditional update on its version (412 on a
  lost race). Design and threat model: [`scim.md`](../design/scim.md).
- **SCIM Groups and discovery** (`scim_groups.py`, `scim_group_sync.py`,
  `scim_group_protocol.py`, `scim_schemas.py`; router `scim_groups.py`;
  issue #717): a pushed Group is the provider's claim (`scim_groups`,
  `scim_group_members`, migration `0074`). Its members are resolved only
  among the connection's live SCIM Users (never break-glass; anything else
  refuses the request), at most 1000 groups per connection and 5000 members
  per group. It reaches teams only through the group mapping:
  `scim_group_sync` evaluates the people whose groups changed, when the
  group's value is mapped, through `sso_group_sync.evaluate_for` and
  `record` (cap, SSO-managed teams only, exclusions and manual exceptions
  kept), with `source = scim` and `scim-token:<id>` as the actor. A team is
  emptied of someone only when every value mapped to it is a pushed group's
  (`group_not_pushed`); a DELETE forgets the group and removes nobody. A
  write takes `locks.SCIM_GROUP`, then each person's `locks.SSO_GROUPS` in
  account order. `Schemas` and `ResourceTypes` describe only what is read.
- **Teams** (`teams.py`): `effective_role` is pure. Every membership change
  opens or closes a history period. Design:
  [`TEAMS_AND_USAGE.md`](../archive/design/TEAMS_AND_USAGE.md).
- **API tokens** (`api_tokens.py`): checked against the creator on every use;
  refusals audited `api_token_refused`. Prefer them to Bearer logins for
  automation. Each minting is audited `api_token_created` with the sign-in
  method of the session that made it (the server-side family's, never the
  caller's word). While a company requires SSO, only an SSO session mints
  (403 `sso_session_required`, audited `api_token_create_refused`); older
  tokens keep working and the access review flags them "created without
  SSO".
- **In-process principal** (`in_process_principal.py`, issue #701): an owner
  action ([management](management.md#owner-actions)) calls the API in-process
  as the Owner who started it, with no token: the ASGI scope carries an
  `InProcessPrincipal`, which `auth_deps` honours only as an instance of that
  class and only while its run is live. A header cannot forge it; every route
  still checks the person's current roles. Design:
  [`owner-actions.md`](../design/owner-actions.md) (boundary B15).
- **Public routes**: `/health`, the auth and SSO flow endpoints, the signed
  GitHub and chat webhooks, support reporting, `/v1/models`,
  `/v1/capabilities`. Glassroom SSE takes a five-minute ticket for one
  sprint and re-checks membership.
- **Proxies**: `TRUSTED_PROXY_IPS` names the proxies whose
  `X-Forwarded-For` is read; empty trusts none.

### Segregation of duties and access review

- `sod.py`: `decide` is pure. An approval by the account that asked for or
  wrote the work is refused (a committed `sod_refused` row and a 403). The
  single-person exception is an Owner's audited grant, honoured only while
  exactly one member can approve. Design:
  [`SEGREGATION_OF_DUTIES.md`](../archive/design/SEGREGATION_OF_DUTIES.md).
- `emergency_changes.py` (issue #831; COBIT 2019 BAI06.02, ITIL 4
  emergency change): with a person's reason, `sod.enforce` lets a refused
  release or held delivery through as an emergency change, recorded on its
  own row with a deadline (72 hours by default) and committed before the
  change. Never from an API token, within the company's cap per rolling 30
  days (`emergency_cap`, 0 turns it off), and only while another person can
  approve it afterwards. That approval goes through `sod.enforce` too
  (`approve_emergency_change`, held in every mode, never excepted), with the
  requesters and the declarer as conflicts. `pending`, `approved` or
  `overdue`; an overdue one or a late approval is a violation.
- `access_review.py`: every member's own, team and effective role and every
  working API token, confirmed or removed; removals apply at once. While SSO
  is required, a token with no `api_token_created` row from an SSO session
  is `created_without_sso`. The open emergency changes are shown beside it,
  not decided in it; `reminder` (the review `due` or `missed`) is what the
  Owner's inbox and the brief show.
- `service_accounts.py`: the company's machine credentials with owner,
  scope and age, never a value.

### Company settings

Each is a column read and changed by one module, audited only on a change.

- `protected_paths_setting.py`: whether a company hosts the factory. The
  Manager agent never changes it (`ALWAYS_ESCALATE`). What it does is
  [evidence](evidence.md)'s.
- `forge_policy_setting.py`: `none`, `fetch` or `publish`, capped by
  `FORGE_POLICY_MAX`; a refused publication, or a refused
  import of pull requests, is a 409 `forge_disabled`.
- `run_window_setting.py`: when work that can wait may start, with holiday
  calendars from `holiday_calendars/<name>/<year>.json` (each cites its
  source). The gate is [loop](loop.md#the-run-window).
- `company_limits_setting.py`: the Developer's limits within the floors and
  ceilings of `contracts/company_limits`. `stored` logs once per process
  each stored value that was clamped toward the strict side or names an
  unknown limit, and `GET` shows them under `adjusted` (issue #925).
- `company_removal.py`: renaming a company, and deleting it with every row it
  holds (found from the models' foreign keys, children first, in one
  transaction); a signed-in Owner types the name back, a running sprint or
  owner action holds it back, and the deployment's audit row records it.
  Files and branches are left alone.
- `acknowledgements.py`: an Owner's time-bound acknowledgement of a weaker
  guarantee (tests off, host sandbox); withdrawing keeps the row. A renewal
  is another row, and the one that ends last counts. Recorded in Settings >
  Sandbox.

### Company standards

`company_standards_setting.py`, `standard_exceptions.py`,
`company_standards_review.py`: imported versions of `.fabrique/standards.toml`
with the sha256 computed here. Activation is four-eyes whatever the SoD mode;
the only Owner may activate alone, flagged in the access review until a
second Owner confirms. A draft with a refusal is refused, and so is a
`command` standard unless commands run isolated. An exception is the only
way around a standard: reasoned, compensated, 1 to 90 days, approved by a
second Owner. Design: [`COMPANY_STANDARDS.md`](../archive/design/COMPANY_STANDARDS.md).

A draft's `origin` (migration 0069) says who wrote it: a person's `import`,
the ScrumMaster's `agent` proposal, the platform's `revert`, or the
`every_delivery` migration; `origin_evidence` is what the platform recorded,
`origin_claim` an agent's words, never in the same field. An agent's or the
platform's draft has no person as its importer, so any Owner may activate it;
a migration a person asked for is that person's import for four-eyes.
Activation fixes the baseline sprints. `company_standards_proposals.py` (part
3) is what may happen without an Owner: a measurement stored, a version
flagged with a `revert` draft copied from the version it replaced (same bytes
and hashes) and a `standards_flagged` notice to the Owners, a
`standards_proposed` notice for a draft no person wrote, and the Owner's
`unverifiable` tolerance, audited. Activating a revert ends the flagged
version as `reverted` and is audited as `company_standards_reverted` (ISO/IEC
27001:2022 A.8.32: a control changes only through a recorded human decision).

### Personal notifications

`notifications.py`, `mail.py`: one row per receiver who is still a member,
written in the producer's transaction (a rollback notifies no one). A row
never copies a title, reason, domain or address; the link is read again
through routes the receiver may call. A security notice is always shown in
the app and snoozed at most 24 hours. Email is a copy, queued only while
`SMTP_HOST` is set. Producers: [integrations](integrations.md#personal-notifications);
in platform, `password_change` (`password_changed` to the person), the SSO
break-glass team exclusion and `sso_domains.notify_lapsed`
(`sso_domain_lapsed` to every Owner: a re-check's definite negative, or 14
days without a definite positive answer, `lapsed_unconfirmed`). The loop's
`workflow_revert` (issue #829, slice 6) sends `workflow_reverted` and
`workflow_flagged` to the Owners, and its `workflow_proposals` sends
`workflow_proposed` when the ScrumMaster's proposed version waits for one. Its
`acknowledgement_expiry` (issue #966) sends `acknowledgement_expiring` to them.

### Audit anchors

`audit_anchors.py`, `rfc3161.py`: the chain's head recorded outside the
factory (webhook, RFC 3161 timestamp, customer signature, signed git tag).
`coverage` re-checks every anchor against the chain as it is now; a webhook
anchor stays a claim. `anchor_keys.py`: the customer's Ed25519 and ECDSA P-256
public keys (PEM, OpenSSH, raw), fingerprinted here; an ECDSA signature in DER
or `r || s`. `audit_git_tag.py` (issue #830): a `git_tag` anchor's tag object,
its id recomputed from the bytes the daemon sent, its message the rebuilt
statement and its SSH signature (`PROTOCOL.sshsig`, namespace `git`) checked
with a registered key, never the one the signature carries;
`audit_anchor_git.py` records the daemon's answer (reached through
`audit_anchors.record_git_tag`). Issue #872: each verified anchor names its
authority (a TSA certificate's SHA-256 or a customer key), and the coverage
counts a row verified once the Owner's quorum of distinct authorities vouch
for it; `audit_checkpoints.py` makes a chain checkpoint from an anchor a key
the factory does not hold verified, so archived rows can leave the table and
`audit_chain.verify_chain` walks the live chain from it, checking the anchor
again on every read; `audit_anchor_export.py` is an anchor's statement and
proof, for the export route and the documentation pack's extract. Sending them:
[integrations](integrations.md#audit-anchors); the tag at sprint close:
[release](release.md).
Design: [`AUDIT_ANCHORS.md`](../archive/design/AUDIT_ANCHORS.md).

### Refused requests

`backend/app/exception_handlers.py` answers a refusal said through
`services/contracts/refusals.py` with `detail` as the text it always was, and
`code` and `params` beside it; the page words the code (issue #1010). A 422
adds the limit the field declares, never the value sent. Raise a refusal a
person can meet with `refusals.say`: `backend/tests/uncoded_refusals.json`
counts those still said with a bare text, per file, and only shrinks. Sign-in,
registration, invitation, password, single sign-on and SCIM answers stay out of
it, so none says more than it did.

### Metrics and the rest

- `agent_service.py`: publishes `workspace.generate` and writes audit rows.
- `orchestration_metrics.py`: agent turns, and the gate's refutations by
  problem; never mixed with QA rework.
- `rework_mentions.py`: rework requests naming a missing module, by source.
- `token_usage.py`: cost, see [models](models.md).
- `run_secrets.py`: values that live for one task run, encrypted.
- `glassroom.py`, `hooks.py` (`sprint.closed`), `wstg_catalogue.py` (the
  OWASP WSTG tests for the security plan in [planning](planning.md)).

## See also

- Every setting: [configuration](../CONFIGURATION.md).
- Deploy, proxies, backups, replicas: [operations](../OPERATIONS.md).
- The usage report over teams: [models](models.md#who-used-what-the-usage-report).
