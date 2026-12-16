# Trust boundaries and existing controls

The standing trust boundaries of La Fabrique, for the `threat-model` skill.
Name boundaries by these ids in a threat model; add a new id for a new one.
Controls were read from `main` on 2026-11-15; check the file before relying on
a row. The wider picture is `SECURITY.md` §2 and §8 and `docs/threat_model.md`.

```
 Browser ──B1── Backend (FastAPI) ──B2── NATS ──B2── Workspace daemon ──B3── User's disk
                  │   │   │                                  │
                  │   │   └──B6── GitHub / webhooks          └──B3── Sandbox (container | bwrap | host)
                  │   └──B4── LLM proxy ──B4── Model providers
                  └── Postgres / Neo4j (inside the backend's trust zone)
 Agent and producer output enters at B5, wherever it is read.
 CI on the self-hosted runner is B7; a company's identity provider is B8;
 Slack and Microsoft Teams (approvals in chat) are B9; the desktop app's
 local server on 127.0.0.1, which other local software can reach, is B10; an
 RFC 3161 timestamping authority (audit anchors) is B11; the
 self-improvement runner and the container that grades candidate code is B13;
 the backend and DNS, where a company's allowed SSO domains are verified, is B14.
```

## B1 — Browser ↔ backend

- **Crosses:** REST and SSE from the React frontend; API tokens from external
  callers.
- **Threats to look for:** missing auth on a new route, cross-company reads,
  role escalation, XSS from rendered model output, token theft, CSRF.
- **WSTG:** WSTG-v42-ATHZ-02, ATHZ-04, ATHN-03, ATHN-06, IDNT-04, SESS-01 to
  SESS-07, CLNT-01, CLNT-09, ERRH-01, ERRH-02, CONF-05; latest@87cf4a4
  APIT-02, APIT-04, SESS-10, INJT-20, CONF-12, CONF-14. A new route is
  declared in `docs/architecture/authorization.json`.
- **Controls:** JWT (HS256, `JWT_SECRET_KEY`) resolved by
  `backend/app/auth_deps.py`, Bearer first, else the browser's
  `HttpOnly; Secure; SameSite=Strict` session cookie with a signed
  double-submit CSRF header on unsafe methods; 15-minute access tokens and
  rotated refresh-token families with reuse detection
  (`services/platform/sessions.py`, `docs/archive/design/SESSIONS.md`); CORS
  credentials only with explicit origins (`backend/app/security.py`); `AUTH_REQUIRED` on by default; roles Owner >
  Manager > Viewer and company scoping (`docs/contexts/platform.md`, Auth and
  multi-tenancy); API tokens hashed with role and expiry
  (`services/platform/api_tokens.py`); Glassroom SSE by five-minute ticket;
  security headers (`backend/tests/test_security_headers.py`); bcrypt
  (`backend/app/passwords.py`); `safeReturnPath()` for redirects
  (`frontend/src/lib/returnPath.ts`).

## B2 — Backend ↔ NATS ↔ daemon

- **Crosses:** requests the backend sends (`workspace.generate`,
  `workspace.execute`, `workspace.hash`, …), the daemon's replies on
  `_INBOX.backend.>`, deliveries on JetStream.
- **Threats:** anyone on the bus commanding the daemon; the daemon answering
  itself; replayed or forged replies; secrets on the wire.
- **WSTG:** WSTG-v42-BUSL-02, BUSL-03 (forged and replayed messages),
  CRYP-01 (the bus's TLS); otherwise outside the guide (a message bus), so
  the yearly test covers it (`SECURITY.md` §16).
- **Controls:** one NATS user per component with fixed subjects, no
  `allow_responses` for the daemon (`scripts/nats_config.py`,
  `nats/nats-server.conf`, `--check`, `backend/tests/test_nats_security_config.py`);
  passwords or `.creds`/NKey from the environment; TLS that refuses to fall
  back (SECURITY.md §8.6; `docs/OPERATIONS.md`, Securing the bus); loopback
  bind by default with a startup warning otherwise.

## B3 — Daemon ↔ user's disk and sandbox

- **Crosses:** files the daemon writes and reads, commands it runs, agent code
  executed for tests.
- **Threats:** path traversal or symlinks out of the project; reading secret
  files; arbitrary commands; agent code reaching the network, the user's home
  or the host; resource exhaustion.
- **WSTG:** WSTG-v42-ATHZ-01 (directory traversal), INPV-12 (command
  injection), BUSL-08, BUSL-09 (unexpected and malicious files).
- **Controls:** sandbox modes `container` / `bwrap` / `host`, the applied mode
  reported and recorded by the Verifier, `FABRIQUE_SANDBOX_REQUIRED`
  (`vscode-daemon/sandbox.py`, `sandbox_image.py`,
  `services/workspace/sandbox.py`; `docs/threat_model.md`, sandbox table);
  command policy with a machine-side deny list the request cannot relax
  (`vscode-daemon/command_policy.py`); read tools that refuse secret files and
  symlinks out of the project and redact secret-looking lines
  (`docs/contexts/tools.md`); deliveries in a Git worktree, never the person's
  checkout (`vscode-daemon/git_workspace.py`); sha256 read back from disk.
  The audit tag (`workspace.git.tag`, issue #830) signs only a canonical
  anchor statement for its own tag, with the key the person named in
  `fabrique.auditSigningKey`, and never moves, replaces, deletes or pushes a
  tag; the backend recomputes the tag's id and checks its signature with a
  registered key (`vscode-daemon/git_audit_tag.py`,
  `docs/archive/design/AUDIT_ANCHORS.md` T13 to T17).
- **Known gap:** `host` mode runs with the user's privileges and is the
  default (`FABRIQUE_SANDBOX_REQUIRED` on the daemon's machine raises every
  `workspace.execute` to its mode, a request without `sandbox` included,
  #525); the backend sends no
  per-company command policy (SECURITY.md §8.3, "What remains open").

## B4 — Backend ↔ LLM proxy ↔ providers

- **Crosses:** prompts (which can include repository content), company
  provider keys, model responses.
- **Threats:** a company's key used by another; keys in logs; prompt content
  leaking secrets to a provider; cost exhaustion.
- **WSTG:** WSTG-v42-ATHZ-02 (a connection used across companies),
  BUSL-05 (limits on use), CRYP-01 (provider TLS).
- **Controls:** company connections only with `LLM_PROXY_INTERNAL_TOKEN`
  compared in constant time, no fallback to deployment keys
  (`llm-proxy/connections.py`); provider keys encrypted with
  `FERNET_SECRET_KEY`; budgets per agent; the proxy is the only place that sees
  deployment keys (`.github/CODEOWNERS` header).

## B5 — Agent and producer output as untrusted input

- **Crosses:** everything a model or a third-party producer returns: code,
  file lists, test reports, digests, tool calls, research requests.
- **Threats:** prompt injection steering tools; an agent's claim stored as an
  observation; a producer-supplied hash or exit status trusted; model output
  executed or rendered.
- **WSTG:** WSTG-v42-BUSL-03 (integrity checks), CLNT-01, CLNT-03 (output
  rendered), INPV-19 (research fetches, latest@87cf4a4 INJT-19); prompt
  injection itself is outside the guide (OWASP Top 10 for LLM Applications).
- **Controls:** claims and observations in separate fields, the Verifier
  judging from observations, `unverifiable` as a verdict, no model deciding a
  claim (`docs/POSITIONING.md`, rules 1–7; `docs/contexts/evidence.md`);
  research fetches only from an allowlist, without credentials
  (`services/tools/research_*`); tool loop bounded in rounds; SECURITY.md §8.

## B6 — GitHub and webhooks

- **Crosses:** incoming GitHub webhooks; outgoing notification webhooks;
  publishing branches and pull requests with the person's credentials.
- **Threats:** forged webhooks; replay; SSRF through a webhook URL; leaking
  the signing secret; publishing to the wrong repository.
- **WSTG:** WSTG-v42-BUSL-02 (forged requests), INPV-19 (latest@87cf4a4
  INJT-19; `backend/tests/test_ssrf_vectors.py`), ATHZ-02 (publish needs
  Manager).
- **Controls:** incoming webhook HMAC checked with `hmac.compare_digest`
  (`services/producers/github_adapter.py`, `backend/tests/test_webhooks.py`);
  outgoing deliveries signed `X-Fabrique-Signature-256` with retries and an
  outbox (`docs/contexts/integrations.md`); publish requires Manager
  (`docs/contexts/release.md`).

## B7 — CI and the self-hosted runner

- **Crosses:** workflow code from pull requests, the repository token, actions
  and downloaded tools.
- **Threats:** a malicious PR or action running on a non-ephemeral runner that
  also hosts the daemon; token over-scope; secrets in logs; unpinned actions.
- **WSTG:** outside the guide (the build system); SDL practices 5 and 6.
- **Controls:** `permissions:` declared per workflow; CODEOWNERS on
  `.github/`; actionlint; Trivy pinned by sha; tools downloaded with checksum
  (`security-baseline.yml`); SLSA provenance on release.
- **Known gaps:** runner not ephemeral (actions are pinned by sha since #523); required
  Code Owner review pending (#182).

## B8 — The backend and a company's identity provider

- **Crosses:** the issuer URL an Owner configures, the discovery document and
  signing keys fetched from it, the ID token and the browser's redirects.
- **Threats:** forged or replayed ID tokens; login CSRF; one company's
  provider (any Owner can run one) asserting another company's people;
  account pre-hijacking; SSRF through the issuer URL; a company locking
  itself out.
- **WSTG:** WSTG-v42-ATHN-04, IDNT-02, SESS-05 (login CSRF), INPV-19
  (latest@87cf4a4 INJT-19), latest@87cf4a4 SESS-10 (ID token checks).
- **Controls:** the backend validates the ID token itself (asymmetric
  algorithms only, `iss`, `aud`, `exp`, nonce; `services/platform/oidc.py`);
  PKCE with a one-time `state` bound to the browser; identity by
  `(issuer, sub)`, the role from La Fabrique's membership; linking by email
  only for an account in this company alone, one company per domain
  (`services/platform/sso_flow.py`); https, public addresses re-checked per
  fetch, no redirects, a size cap (`services/platform/oidc_client.py`);
  "require SSO" only after an Owner signed in through it, with break-glass;
  audit rows; `docs/archive/design/SSO.md`.
- **Known gaps:** domains not verified by DNS; issued sessions not revoked.

## B9 — The backend and Slack or Microsoft Teams

- **Crosses:** approval messages the outbox posts with a company's bot token
  (Slack, the fixed `https://slack.com/api/`) or incoming webhook URL (Teams);
  interactions and commands those platforms post back to the public
  `/v1/integrations/{slack|teams}/{public_id}/…` endpoints.
- **Threats:** a forged or replayed interaction accepting a held delivery; a
  chat user acting as another person; a role or user id read from the
  payload; a click on an old message deciding a task that changed; one
  company's workspace deciding for another; SSRF through the Teams URL; the
  bot token, signing secret or webhook URL leaking through the API or logs.
- **WSTG:** WSTG-v42-BUSL-02, BUSL-04, BUSL-06 (forged, late and
  out-of-order decisions), ATHZ-02, INPV-19 (latest@87cf4a4 INJT-19, the
  Teams URL), latest@87cf4a4 INJT-20 (a role read from the payload).
- **Controls:** signature over the raw body before parsing, Slack v0 with the
  timestamp within 300 s, the Teams outgoing webhook's HMAC with the signed
  activity's timestamp within 300 s, `hmac.compare_digest`
  (`services/integrations/chat_signatures.py`); interaction ids stored once
  (`chat_interactions`, unique); the connection's workspace or tenant
  required; identity only from a link made by a one-time code typed in chat
  (`chat_links.py`), the role from `CompanyMember` through
  `require_company_role`, the decision through `run_review.submit_review`
  with `via`; the hold event's hash and the run's version re-checked and the
  message claimed by a conditional update (`chat_approvals.claim`);
  credentials Fernet-encrypted and never returned, Owner-only settings, API
  tokens refused (`routers/chat_approvals.py`); Teams URL on a Microsoft host
  with public addresses re-checked per post, Slack calls to one host
  (`chat_client.py`); `docs/archive/design/CHAT_APPROVALS.md`,
  `backend/tests/test_chat_inbound.py`.
- **Known gaps:** a stolen link code claimed within ten minutes binds the
  thief's chat account (the victim sees the link); Teams refusals are thread
  replies, not ephemeral.

## B10 — Other software on the user's computer and the desktop app's local server

- **Crosses:** HTTP to the packaged Electron app's server on
  `127.0.0.1:<port>`, which serves the frontend and forwards `/v1/*` to the
  backend; any local process or any browser page on the machine can reach it.
- **Threats:** requests that carry the app's session from another local
  origin (another port of 127.0.0.1 is the same site); DNS rebinding; an open
  proxy; a CORS grant reflected to another origin; path traversal; the
  identity provider's pages reaching the app's IPC.
- **Controls:** exact `Host`, `Origin` and `Sec-Fetch-Site` checks and the
  local `Origin` on unsafe methods; only `/v1/*`, only to `BACKEND_URL`;
  `Origin` not forwarded, `Access-Control-*` dropped; paths kept under
  `dist/`; the SSO window without preload and IPC checking the sender's origin
  (`frontend/electron/local-server.ts`, `navigation.ts`, `ipc-handlers.ts`;
  `docs/archive/design/SESSIONS.md`, Desktop app).
- **Known gaps:** a process running as the user can read Electron's cookie
  store on disk.

## B11 — The backend and an RFC 3161 timestamping authority

- **Crosses:** the audit chain's head (a statement's SHA-256 with a nonce) sent
  to the authority the Owner chose; the time-stamp token it answers
  (issue #542).
- **Threats:** a fake authority or a man in the middle back-dating or forging
  a token; a malformed or huge answer; SSRF through the authority's URL; the
  pinned certificate replaced by someone who can write the database.
- **Controls:** the token is checked against the certificate the Owner pinned,
  never against what the answer carries (signature, imprint, nonce, `genTime`
  within validity, time-stamping EKU, ESS certificate hash;
  `services/platform/rfc3161.py`); answers capped at 64 KiB, DER reader refuses
  indefinite lengths, high tags, trailing bytes and short values; the URL
  passes `webhooks.check_url` at save and before each request
  (`services/integrations/tsa_client.py`, no redirects); Owner-only settings,
  audited; `docs/archive/design/AUDIT_ANCHORS.md`, `backend/tests/test_rfc3161.py`.
- **Known gaps:** the in-product coverage report trusts the certificate stored
  in the factory's database; an auditor verifies with the authority's
  published certificate instead.

## B13 — The self-improvement runner and the grading container

(B12, the runner and the factory build under test, is defined in
`docs/design/rsi-loop.md` §6.)

- **Crosses:** candidate code the factory produced, imported by
  person-written checks from a pinned commit (the target measure, the bench's
  acceptance tests); the verdict coming back (exit status, output, pytest's
  report).
- **Threats:** a candidate `conftest.py`, ini file, `sitecustomize.py` or
  `pytest.py` shadow taking over pytest; a forged result file or output
  frame; imported code forging the result in-process; the network, the
  runner's files and credentials; resource exhaustion; a silent fallback to
  the host.
- **Controls:** the daemon's container sandbox reused by
  `scripts/bench/sandbox_grading.py` (network off, `--read-only`, the
  candidate and the graders mounted read-only, limits, `--pull=never`, a clean
  environment); the verdict read from the runtime's exit status and the
  runner's own output frame, never a file; every failure `unmeasured`;
  `isolation` on each result and `fitness.decide` refusing `in_process`;
  `docs/archive/design/SANDBOX_GRADING_THREAT_MODEL.md`,
  `backend/tests/test_sandbox_grading.py`.
- **Known gaps:** code written to forge pytest's result from inside the
  grading process is caught only by the consistency checks; a shared kernel.

## Data stores (inside the backend's zone)

Postgres (with pgvector) and Neo4j hold company data and the audit chain.
Integrity of the evidence: HMAC-SHA256 per row and a per-company hash chain
(`backend/app/audit_signing.py`, `backend/app/audit_chain.py`,
`AUDIT_SIGNING_KEY`, `GET /v1/audit/chain`). Retention by the janitor
(`backend/janitor/`); backups in `docs/OPERATIONS.md`.

## B14 — The backend and DNS (SSO domain verification)

- **Crosses:** TXT lookups of `_la-fabrique-verify.<domain>` for the domains
  a company's Owner listed, on the Owner's request and by the daily re-check,
  through the system's resolver or `SSO_DNS_NAMESERVERS`.
- **Threats:** a forged or poisoned answer verifying a domain the company does
  not hold; a domain that changed hands staying verified; the check used to
  query arbitrary names; DNS failure locking people out.
- **Controls:** a 256-bit token the backend issues per company and domain,
  compared exactly; only listed domains at the fixed prefix are looked up,
  by an Owner, rate-limited; every answer recorded in `sso_domain_checks`,
  status changes audited; a transient failure changes nothing, a definite
  negative unverifies; only creating and linking accounts are gated
  (`services/platform/sso_domains.py`, `dns_client.py`, `docs/archive/design/SSO.md`
  T16–T24). No DNSSEC validation in the backend.
