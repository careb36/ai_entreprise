# API reference

The FastAPI control plane on port 8000. This page is the map and the walkthrough
of one sprint; the exhaustive list, with request and response schemas, is
generated from the code:

- `GET /openapi.json` — the specification
- `GET /docs` — Swagger UI
- `GET /redoc` — ReDoc

Start the backend to read them:

```bash
cd backend && PYTHONPATH=.:app poetry run uvicorn app.main:app --reload --port 8000
```

`make dev-backend` runs the same command with the same `PYTHONPATH`. It fails
with `Address already in use` while the compose stack holds port 8000, so stop
`docker compose` (or the `backend` service) first.

## Base URL and authentication

```
http://localhost:8000
```

Most endpoints require a session cookie (a browser) or a bearer token (an
API token or a script):

```
Authorization: Bearer <access_token>
```

Auth is enforced by default (`AUTH_REQUIRED=true`). Login answers 503 until
`JWT_SECRET_KEY` is set.

### Getting a token

```bash
curl -X POST http://localhost:8000/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "user@example.com", "password": "securepass123", "full_name": "John Doe"}'

# With REGISTRATION_MODE=invite (the default) every account after the first
# also sends "invitation_token", the token of its invitation link; without it
# the answer is 403 with a code (invitation_required).
# The answer is the same whether or not the email already had an account:
# {"status": "accepted", "detail": "...", "email": "user@example.com"}

curl -X POST http://localhost:8000/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "user@example.com", "password": "securepass123", "token_delivery": "bearer"}'
```

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 900
}
```

`"token_delivery": "bearer"` is for scripts: a 15-minute access token in the
body, no cookies and no refresh. For automation that runs longer, create an
API token (`POST /v1/auth/tokens`), which is revocable. A browser omits the
field: login then sets the session in `HttpOnly` cookies (`fabrique_session`,
`fabrique_refresh`, `fabrique_csrf`) and the body carries only
`token_type: "cookie"`, the lifetimes and the CSRF value; a request
authenticated by the cookie must send `X-Fabrique-CSRF` on `POST`, `PUT`,
`PATCH` and `DELETE` (`docs/archive/design/SESSIONS.md`). A request with an
`Authorization: Bearer` header is never CSRF-checked.

Passwords are hashed with bcrypt directly, capped at 72 bytes, because bcrypt
silently ignores anything past that length. A longer password is rejected at
registration with 422 rather than accepted and truncated.

The authentication endpoints:

| Method | Path | Notes |
|---|---|---|
| `POST` | `/v1/auth/register` | Create a user, as `REGISTRATION_MODE` allows (403 with a `code`); the answer does not say whether the email already had an account (rate-limited) |
| `POST` | `/v1/auth/login` | Start a browser session (cookies), or issue a Bearer JWT with `"token_delivery": "bearer"` |
| `POST` | `/v1/auth/refresh` | Rotate the session's refresh cookie (CSRF header; rate-limited); 409 when another tab just did |
| `POST` | `/v1/auth/logout` | Revoke the session and clear its cookies (CSRF header) |
| `GET` | `/v1/auth/csrf` | The session's CSRF value, for a page that cannot read the API's cookie |
| `GET` | `/v1/auth/me` | The caller's identity and memberships |
| `DELETE` | `/v1/company/{id}/members/{user_id}` | Remove a member (Owner; the last Owner stays); ends their sessions |

### Roles and scope

Roles are Owner > Manager > Viewer, per company. Every company-owned row is
scoped by `company_id`; a token that is not a member of the company gets 403,
and a row that does not exist gets 404. A caller with several memberships should
pass the `company_id` query parameter where the endpoint accepts one.

### Public routes

A short, deliberate list: `/health`, `/health/live`,
`/health/ready`, `/health/deep`, `/metrics`,
`/openapi.json`, `/docs`, `/redoc`, register, login, refresh, logout and the
CSRF echo (they check the session cookie themselves), the HMAC-signed GitHub
webhook, the support bug form and chat, `/v1/models`, `/v1/capabilities`, and
the retired `/v1/approve_task` (410).

Glassroom SSE cannot carry an `Authorization` header, because `EventSource`
sends none. With `AUTH_REQUIRED` it takes a short-lived `ticket` for one sprint
from `POST /v1/sprints/{sprint_id}/stream_ticket`, and rechecks the holder's
membership when the ticket is used.

## Route index

72 route entries across 11 routers, which is 68 operations in the OpenAPI
schema (`/health` answers `HEAD` as well, and `HEAD` is not an operation).
Grouped here by the module that owns them, which is how the code is organised;
the OpenAPI tags do not follow the module boundaries.

### Core — `routers/sprint.py`, `routers/enterprise.py`

| Method | Path | Notes |
|---|---|---|
| `POST` | `/v1/init_company` | Bootstrap a tenant and its agents; the foundation sprint is planned unless the daemon observes a repository with code (`foundation_sprint` asks or declines) |
| `POST` | `/v1/plan_sprint` | Plan without starting |
| `POST` | `/v1/plan_self_improvement_sprint` | Plan from the factory's own findings |
| `POST` | `/v1/start_sprint` | Create a sprint with its backlog |
| `GET` | `/v1/sprints` | List |
| `GET` | `/v1/sprints/{sprint_id}/board` | Board state |
| `POST` | `/v1/sprints/{sprint_id}/dispatch` | Send the sprint through the outbox |
| `POST` | `/v1/sprints/{sprint_id}/pause` | |
| `POST` | `/v1/sprints/{sprint_id}/resume` | |
| `POST` | `/v1/sprints/{sprint_id}/stream_ticket` | Ticket for the SSE stream |
| `PATCH` | `/v1/backlog/{item_id}` | Move or edit a backlog item |
| `POST` | `/v1/discover_team` | Propose a team for a project |
| `POST` | `/v1/generate` | Free-form generation through the proxy |

### Agent runs and verification — `routers/agent_runs.py`

| Method | Path | Notes |
|---|---|---|
| `POST` | `/v1/agent_runs` | Ingest what an agent says it did (Manager); the factory's own producer names are refused (422) |
| `GET` | `/v1/agent_runs` | List |
| `GET` | `/v1/agent_runs/{run_id}` | One run |
| `POST` | `/v1/agent_runs/{run_id}/verify` | **Check another producer's run** (Manager); the evidence sent is the caller's claim; with none, a GitHub pull request's run is checked against the CI the platform reads; 409 for the factory's own runs |
| `GET` | `/v1/agent_runs/{run_id}/verifications` | Every verdict for the run |
| `POST` | `/v1/agent_runs/{run_id}/approve` | A person decides (Manager) |
| `GET` | `/v1/agent_runs/{run_id}/approvals` | The decisions |
| `GET` | `/v1/agent_runs/reviewer_record` | What the reviewer has ruled |

### Run logs — `routers/run_logs.py`

| Method | Path | Notes |
|---|---|---|
| `GET` | `/v1/agent_runs/{run_id}/logs` | The full logs the run's verifications recorded, with the recorded size and sha256 (Viewer) |
| `GET` | `/v1/agent_runs/{run_id}/logs/{log_id}` | One log read back (Viewer); `download=true` as an attachment; one byte range with `Range` or `offset`/`limit` |

The full read is hashed by the backend over the bytes it serves: `X-Log-Integrity: matched | mismatched`, `X-Log-Verified: true` only when matched, `X-Log-Sha256-Recorded`, `X-Log-Sha256-Observed`, `X-Log-Size`, `X-Log-Observed-By: backend`. A log the store no longer holds is a 410 (`missing`), one that cannot be read a 503 (`unavailable`), one never kept a 409.

**Byte ranges.** Send one `Range: bytes=a-b` (or `bytes=a-`, `bytes=-n`), or `?offset=<first byte>&limit=<bytes>` (not both: 400). The answer is a `206` with `Content-Range: bytes a-b/<recorded size>` and `Accept-Ranges: bytes`. A range that starts at or past the end is a `416` with `Content-Range: bytes */<recorded size>`. A header that is not one byte range is ignored, and a range covering the whole log is the full read. A piece cannot be checked against the whole log's sha256, so it is never presented as verified:

```
HTTP/1.1 206 Partial Content
Content-Range: bytes 1048576-1310719/5242880
X-Log-Integrity: unverified
X-Log-Verified: false
X-Log-Unverified-Reason: partial
X-Log-Sha256-Recorded: <the sha256 recorded for the whole log>
```

Only the chunks of the object store that the range touches are read. A store whose size differs from the record, or a record without a size, answers 409 for a range; read the whole log to check it.

### Agents — `routers/agents.py`

| Method | Path | Notes |
|---|---|---|
| `GET` `POST` | `/v1/agents` | List, create |
| `PATCH` `DELETE` | `/v1/agents/{agent_id}` | Update, remove |
| `POST` | `/v1/agents/generate_prompt` | Draft a role prompt |
| `GET` | `/v1/glassroom/stream` | SSE of agent events for a sprint |
| `GET` | `/v1/memory/search` | pgvector plus Neo4j |
| `POST` | `/v1/memory/store` | Persist content and embedding |
| `POST` | `/v1/audit` | Append a signed audit entry |
| `GET` | `/v1/audit/chain` | The hash chain |
| `GET` | `/v1/audit/verify` | Recheck the chain |
| `GET` `POST` | `/v1/procedures` | Learnt procedures |
| `POST` | `/v1/procedures/{procedure_id}/adopt` | |
| `POST` | `/v1/procedures/{procedure_id}/reject` | |
| `POST` | `/v1/procedures/{procedure_id}/retire` | |
| `GET` | `/v1/messages` | Message log |

### Enterprise — `routers/enterprise.py`

| Method | Path | Notes |
|---|---|---|
| `GET` | `/v1/enterprise/quotas` | Token budget per business unit |
| `POST` | `/v1/enterprise/quotas/{bu_id}/reset` | |
| `GET` | `/v1/enterprise/quota_usage_history` | |
| `GET` | `/v1/enterprise/lineage` | Decision lineage |
| `GET` | `/v1/analytics/summary` | |
| `GET` | `/v1/analytics/orchestration_health` | |
| `GET` | `/v1/analytics/gate_refutations` | Deliveries the gate before QA sent back, per problem and ISO week, for a company or one sprint over `since`..`until` (Viewer) |
| `GET` | `/v1/analytics/missing_module_mentions` | Rework requests whose text names a missing module, package or import, before and after `cutoff` (default: the grounded check's merge, #503), per source (`gate`, `person`, `agent_reviewer`) and ISO week (Viewer). It counts what reviewers wrote, not whether a module was missing; the matching rule is `MISSING_MODULE_RULES` in `services/platform/rework_mentions.py` |
| `GET` | `/v1/capabilities` | Which features are configured, and `request_limits`: the seconds a client should wait for each long request (planning, drafting, discovering a team, creating a company, starting a sprint), above the server's worst case at its settings. No company data |
| `GET` | `/v1/models` | Models the proxy exposes, by tier |
| `POST` | `/v1/company/invite` | A pending invitation (Manager, up to their role; `routers/invitations.py`): 202 with the same body whatever the address. The invitee accepts at `POST /v1/invitations/{id}/accept` or with the link's token at `POST /v1/invitations/accept`, declines at `.../decline`, lists at `GET /v1/invitations`; Managers list and revoke at `GET`/`DELETE /v1/companies/{id}/invitations` |

### Integration — `routers/integration.py`

| Method | Path | Notes |
|---|---|---|
| `GET` | `/v1/sprints/{id}/integration` | The merge plan, the latest integration and the earlier ones (Viewer) |
| `POST` | `/v1/sprints/{id}/integrate` | Merge the done tasks' branches into `fabrique/sprint-<id>` and run the suite on the result (Manager) |
| `POST` | `/v1/sprints/{id}/integration/publish` | One pull or merge request for the sprint, with every task's evidence (Manager) |

### GitHub — `routers/github.py`

| Method | Path | Notes |
|---|---|---|
| `POST` | `/v1/integrations/github/webhook` | HMAC-signed; public. `pull_request` records a run (409 `forge_disabled` when the company's forge policy is `none`); `check_suite` (completed) and `status` have the platform read the commit's checks and verify its runs (202 `verified_runs`, or 204) |
| `POST` | `/v1/integrations/github/bindings` | Link a repo to a company, with its own webhook secret; another company may link the same one |
| `POST` | `/v1/integrations/github/backfill` | Pull historical runs. 409 `forge_disabled` when the company's forge policy is `none`; 502 `github_not_readable` or `github_token_refused` when GitHub does not let the repository be read |

### Support — `routers/support.py`

| Method | Path | Notes |
|---|---|---|
| `POST` | `/v1/support/report_bug` | Public form; limited per caller |
| `POST` | `/v1/support/chat` | Signed-in callers; limited per caller. Up to 20 `user` and `assistant` turns, 4000 characters each, 16000 together |
| `GET` | `/v1/support/tickets` | Admins see all; others see their own |
| `GET` `PATCH` | `/v1/support/tickets/{ticket_num}` | |
| `GET` | `/v1/support/logs` | Admin only |
| `GET` | `/v1/support/agent_record` | What the support agent did |

### Workspace — `routers/workspace.py`

What the daemon reports about the folder the person opened. These are
observations, never agent claims.

| Method | Path | Notes |
|---|---|---|
| `GET` | `/v1/workspace/status` | Is a daemon reachable |
| `GET` | `/v1/workspace/inspect` | Trees, files |
| `GET` | `/v1/workspace/browse` | Browse a path |
| `POST` | `/v1/workspace/git_check` | The folder's remote, branches and checkout, read locally; with `contact_remote`, how far its base is behind (issue #745, `routers/company_sync.py`) |
| `GET` | `/v1/companies/{id}/project_folder` | The recorded folder, the work that holds it and, with `check=true`, what the daemon sees there (issue #966, `routers/project_folder.py`) |
| `PUT` | `/v1/companies/{id}/project_folder` | Change it once the daemon has seen it (Manager; audited); 409 `work_running`, or `open_work` until `leave_open_work` is sent |
| `POST` | `/v1/companies/{id}/git/sync_base` | Fast-forward the company's local base to its remote, held to the forge policy (Manager; recorded `base_sync_observed`) |

### Inbox and messages — `routers/inbox.py`, `routers/messages.py`

| Method | Path |
|---|---|
| `GET` | `/v1/inbox` |
| `GET` | `/v1/messages` |

### Operational — `main.py`

| Method | Path | Notes |
|---|---|---|
| `GET` | `/health` | Liveness, no auth |
| `GET` | `/health/live` | Liveness probe: a fixed answer |
| `GET` | `/health/ready` | Readiness probe: 503 when this backend cannot serve |
| `GET` | `/health/deep` | Dependency checks |
| `GET` | `/metrics` | Prometheus |

## Walking one sprint

### 1. Create the company

```bash
curl -X POST http://localhost:8000/v1/init_company \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"company_name": "Acme", "autonomy_level": 2, "project_path": "/home/you/acme"}'
```

Add `-H 'Idempotency-Key: "<a UUID>"'` to this request, to
`POST /v1/companies/import` or to the next one to make it safe to repeat: for at least 24 hours, the same request with the same key
returns the first result instead of creating a second one. The same key with
other content is a 422, and a repeat while the first still runs is a 409
([platform](contexts/platform.md#a-repeated-creation-idempotency-key)).

### 2. Start a sprint

```bash
curl -X POST http://localhost:8000/v1/start_sprint \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "company_id": 1,
    "sprint_name": "Sprint 1",
    "start_date": "2026-10-30",
    "scope_size": "M",
    "goal": "Ship the login screen",
    "backlog_items": [
      {"title": "Login form", "description": "Email and password, with the 72-byte cap"}
    ]
  }'
```

`scope_size` is `S` (up to 4 items), `M` (up to 8) or `L` (up to 12).

### 3. Let the agents work

`POST /v1/sprints/{sprint_id}/dispatch` sends the sprint through the
transactional outbox to NATS JetStream. The worker picks it up, calls the model
through the proxy, and hands the work to the daemon.

Watch it on `GET /v1/glassroom/stream?sprint_id=...&ticket=...`.

### 4. Feed the verification

The factory's own runs are verified by the platform, from what the workspace
daemon and the backend observed. This route checks a run of another producer.
Any evidence in the body is the caller's claim: it can refute the run or leave
it `unverifiable`, and never makes it `verified`. Send no evidence for the run
of a GitHub pull request (`external_ref` `github:<owner>/<repo>#<n>`) and the
platform reads the checks of its head commit itself, through the company's
binding and forge policy: that reading can verify the run
([producers](contexts/producers.md#the-ci-of-an-ingested-pull-request)).

```bash
curl -X POST http://localhost:8000/v1/agent_runs/7/verify \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "company_id": 1,
    "evidence": {
      "ci": {"source": "GitHub Actions", "conclusion": "success", "ref": "head"}
    }
  }'
```

For a documentation run whose `claims` are `{"summary": "docs/login.md added;
all tests pass"}` and whose artifact is that file's diff, sent with an API
token, the response is (the row's ids and dates left out):

```json
{
  "verdict": "unverifiable",
  "evidence_origin": {"kind": "api_token", "id": 4, "supplied": true},
  "evidence": {
    "supplied": {"ci": {"source": "GitHub Actions", "conclusion": "success", "ref": "head"}},
    "verdict_policy": {"version": "v3", "required": []}
  },
  "checks": [
    {"name": "artifact_nonempty", "outcome": "pass",
     "observation": "artifact contains 100 bytes"},
    {"name": "claimed_files_present", "outcome": "pass",
     "observation": "all 1 claimed file paths appear in artifact"},
    {"name": "claimed_tests_evidenced", "outcome": "pass", "basis": "supplied",
     "observation": "by the evidence API token #4 supplied: independent evidence from GitHub Actions reports success (head)"},
    {"name": "risk_tier", "outcome": "pass", "observation": "low",
     "tier": "low", "reasons": []},
    {"name": "observed_by_platform", "outcome": "unverifiable",
     "cause": "supplied_evidence",
     "observation": "the evidence was supplied by API token #4, not observed by the platform: it can refute this run, not verify it"}
  ]
}
```

- **`evidence_origin`** is computed by the backend from the authenticated
  caller and kept in the audit entry too: `platform`, `user`, `api_token` or
  `anonymous` (authentication off). It is `null` on a verification from before
  it was recorded: unknown.
- **`evidence.supplied`** holds what the caller sent, apart from what the
  platform observed, so nothing reads it as the daemon's report.
- **`basis`** says what a check rests on: `observation` (the platform's) or
  `supplied`. Without it, the check read what the producer sent, had nothing
  to check, or is a record.
- **`ci`** answers a claim that tests pass: `failure` or `timed_out` refutes
  it, and no `ci` block leaves it `unverifiable`.
- The paths the artifact's diff names count for the risk tier and for the
  tests a code change needs, whether or not the producer declared them.

Three verdicts, not two:

- **`verified`** — nothing is contradicted or missing, and at least one check
  rests on something the platform observed.
- **`refuted`** — the evidence contradicts a claim.
- **`unverifiable`** — there is nothing the platform observed to judge the claim
  against. It is a
  verdict of its own, not a soft pass: work nobody witnessed has not been shown.

`risk_tier` is a classification, not a verdict: its outcome is always `pass` and
the tier travels beside it, because deciding how much a delivery needs a person
is not the same as deciding whether it happened. See `services/risk.py`.

No model decides any of these. The checks are deterministic; see
[`ARCHITECTURE.md`](../ARCHITECTURE.md) and
`backend/app/services/evidence/verification.py`.

### 5. A person decides

```bash
curl -X POST http://localhost:8000/v1/agent_runs/7/approve \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"company_id": 1, "decision": "reject", "feedback": "The cap must count bytes, not characters"}'
```

The decision, the feedback and the rejection category are stored in
`AgentRunApproval` and signed in the audit log. The feedback reaches the agent
as a correction on the next attempt.

## Retired

`POST /v1/approve_task` was removed and answers **410 Gone**. Use
`POST /v1/agent_runs/{run_id}/approve`.

## Error codes

| Code | Meaning |
|---|---|
| 400 | Bad request |
| 401 | Missing or invalid token |
| 403 | Authenticated, not a member of that company, or role too low |
| 404 | Not found, or not visible to this caller |
| 409 | Conflict |
| 410 | Gone: the endpoint was retired |
| 413 | Payload too large: the artifact exceeds the size limit |
| 422 | Validation error |
| 429 | Rate limit exceeded |
| 500 | Internal error |
| 503 | Feature not configured (for example login before `JWT_SECRET_KEY`) |

A refusal a person can meet on a page also says why with a stable `code`, and
the values its sentence names in `params`. `detail` stays the same text:

```json
{"detail": "Only a planned sprint can start; this one is paused",
 "code": "sprint_not_planned", "params": {"status": "paused"}}
```

The codes are in `backend/app/services/contracts/refusals.py`; read `code`, not
the text. Some answers carry `code` and `message` inside an object `detail`
(`forge_disabled`, `database_busy`, `idempotency_…`), and keep that shape. A
refusal with no `code` is only its `detail`. SCIM answers follow RFC 7644.

A 422 for the request's own fields is a list: each entry has `type`, `loc` and
`msg`, with the limit the field declares in `params`
(`{"max_length": 200}`) or the `code` of a rule of its own. The value sent is
never repeated.

## Rate limiting

Each caller has 1200 requests per minute over the whole API
(`RATE_LIMIT_DEFAULT`). The caller is the signed-in person, else the API
token, else the client address. Some routes add a limit of their own
([`CONFIGURATION.md`](CONFIGURATION.md), Rate limits). The `/health` routes
and `/metrics` are not counted.

Past either, the answer is **429** with `Retry-After` in seconds:

```json
{"detail": {"code": "rate_limited", "scope": "api",
            "message": "Too many requests. Try again in 12 seconds.",
            "retry_after_seconds": 12},
 "error": "Rate limit exceeded: 1200 per 1 minute"}
```

`scope` is `api` (every request waits) or `route` (only this one). Wait that
long before asking again. The remaining budget is not sent on other answers.
