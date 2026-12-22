# Security Policy

**Owner:** the repository owner accepts risk; every contributor and agent meets this policy.
**Applies to:** the FastAPI backend, the React frontend, the LangGraph agents, the workspace daemon and NATS, PostgreSQL, Neo4j, the LLM proxy and the Kubernetes manifests.
**Last reviewed:** 2026-12-08, the whole file, by the security programme maintainer role (an agent running the `sdl-program` skill, issue #833); the owner accepts it.

A control that cites a file is built. A control without a file, or marked
**target**, is a rule the code does not meet yet.

## Reporting a vulnerability

Report it privately: this repository's **Security** tab → **Advisories** →
**Report a vulnerability** (GitHub private vulnerability reporting). Do not
open a public issue, pull request or discussion. Include the component, the
version or commit, the impact and the steps to reproduce.

Private reporting is **off** (read on 2026-12-08; #835): the owner turns it
on in Settings → Code security. Until then, open a public issue that says only
"security report, please contact me", with no detail.

We triage against the severity table in §9.2, fix on `main` and cut a patch
release (§15).

## 1. Purpose and Scope

This policy is binding for every agent, service and pull request that touches
the API, the frontend, agent graphs, prompts and tools, the databases, the
workspace daemon and its bus, container images, Kubernetes manifests
(`deployment/k8s/`) and CI.

## 2. Threat Model Overview

Trust boundaries:

1. **User ↔ frontend:** XSS, CSRF, token theft.
2. **Frontend ↔ API:** authentication, authorization, injection, TLS.
3. **API ↔ agents:** prompt injection, unsafe tool choice, exfiltration.
4. **Agents ↔ external tools:** tool-call abuse, leaked secrets.
5. **Services ↔ PostgreSQL/Neo4j:** unauthorized queries, data leaks.
6. **CI ↔ registry and cluster:** malicious images, leaked secrets. The self-hosted runners, on the daemon's machine, were retired on 2026-12-07; since #820 (2026-12-08) every workflow runs on GitHub-hosted runners (§5.3).
7. **Backend ↔ NATS ↔ daemon ↔ the user's disk:** whoever can publish a request can make the daemon write files and run commands (§8.3, §8.6).
8. **Backend ↔ identity providers and DNS:** forged ID tokens, cross-company assertions, SSRF (`docs/archive/design/SSO.md`). The directory group sync calls Microsoft Graph and the Google Directory API at hosts fixed in code, with each connection's own read-only credential (Fernet-encrypted, never returned), off the sign-in path; a failure changes nothing and a run removing too many at once is held (`docs/design/sso-group-sync.md`, issue #716). The provider's SCIM 2.0 calls come in with the connection's own bearer token, stored as sha256, shown once and rotated by issuing it again; it cannot reach another connection or the last Owner (`services/platform/scim_tokens.py`, `docs/design/scim.md`, issue #717).
9. **Backend ↔ Slack and Teams:** forged or replayed interactions (`docs/archive/design/CHAT_APPROVALS.md`).
10. **Local software ↔ the desktop app's local server:** DNS rebinding, cross-origin calls (`docs/archive/design/SESSIONS.md`).
11. **Backend ↔ timestamping authority and customer anchors:** an insider re-signing the audit chain (`docs/archive/design/AUDIT_ANCHORS.md`). The signed git tag at sprint close crosses boundary 7: the daemon signs only a canonical anchor statement with the key the customer named for it, never moves or pushes a tag, and the backend recomputes the tag's id and checks its signature with a key the Owner registered; a coverage monitor alerts the Owners when the anchors stop covering the chain (issue #830). Several timestamping authorities with an Owner-set quorum of distinct authorities, and chain checkpoints that let archived rows leave the table only from an anchor a key the factory does not hold verified, checked again on every read (issue #872).
12. **An owner action's job ↔ the API, in-process:** a background job acts as the Owner who started it without a token, through an `InProcessPrincipal` in the ASGI scope that a request cannot forge and that holds only while the run is live; only catalogue code with typed parameters runs, a signed-in Owner starts it after a confirmation, and start, cancel and finish are audited (`docs/design/owner-actions.md`, B15). The actions on La Fabrique's own repository also need an operator of the deployment (`OPERATOR_EMAILS`; empty, nobody runs them) and widen boundaries 7 and B6: `land_branch` runs `scripts/land.sh` on the daemon's computer for a branch the daemon lists (an argument list, never a shell, never `--push`), and sets `LAND_OWNER=1` for that one process only after the Owner's step-up in the same request (`backend/app/step_up.py`: password with the sign-in backoff, or an SSO sign-in under five minutes); `push_main` fast-forwards the public `main` with the daemon machine's own git credentials, never forced and never with a `+` refspec, after the same step-up and a preview that lists every commit it makes public; `close_issue`, after the same step-up, posts exactly the confirmed text with the backend's `GITHUB_TOKEN` and refuses when the fix is not on `origin` unless the Owner overrides it, which is audited. No credential crosses the backend or the bus for the push.

Frameworks: OWASP Top 10 for LLM Applications, OWASP ASVS 4.0, NIST SSDF.
The generated threat model is `docs/threat_model.md`.

## 3. Authentication and Authorization

### 3.1 Identity

Settings are in `docs/CONFIGURATION.md`; designs in `docs/archive/design/SESSIONS.md`
and `docs/archive/design/SSO.md`.

- **Passwords:** bcrypt, cost 12, at least 12 characters (`backend/app/passwords.py`).
  Login is rate-limited per address and backs off per account
  (`services/platform/login_throttle.py`). Login, registration and
  invitations answer the same for known and unknown emails. Refused
  sign-ins and backoff locks are counted in `/metrics`, logged and audited
  without the password or the email (`services/platform/login_signals.py`,
  `docs/OPERATIONS.md`).
- **Changing a password:** `POST /v1/auth/password`, for a signed-in person
  only (an API token gets 403). The current password is checked under the
  sign-in's backoff; the new one follows the same rule and must differ.
  Every session of the person ends and the browser that asked gets a new
  one. Audited as `password_changed`, with no password or hash
  (`services/platform/password_change.py`).
- **Forgotten passwords:** no email is sent, so an operator resets the
  password on the server with `backend/app/reset_password.py` (password read
  twice with `getpass`, never from argv or the environment). It ends every
  session and is audited as `password_reset_by_operator` in the person's
  companies' hash chains (`docs/OPERATIONS.md`, "A person forgot their
  password"). Writing the hash with SQL leaves no audit row.
- **Access tokens:** HS256 JWT under `JWT_SECRET_KEY`, 15 minutes by default
  (`backend/app/auth_tokens.py`). Signature, algorithm, `exp`, `iss`, `aud`
  and `typ` are checked. A key shorter than the hash counts as unset.
- **Browser sessions:** `HttpOnly; Secure; SameSite=Strict` cookies. Refresh
  tokens are stored as HMAC, rotate once, revoke their family on reuse and
  end 7 days after sign-in (`services/platform/sessions.py`). Unsafe cookie
  requests must send `X-Fabrique-CSRF`.
- **API tokens:** one company, a role no higher than Manager or the
  creator's, an expiry (90 days default, 365 max), stored as sha256, audited
  as `api-token:<id>` (`services/platform/api_tokens.py`).
- **Registration:** `REGISTRATION_MODE` (`services/platform/registration.py`,
  issue #952). `invite` by default: the instance's first account, decided
  under a lock, then only with the token of a pending invitation to that
  address. `closed` leaves single sign-on and SCIM, which create accounts in
  every mode only where a company's Owner enabled them and proved the domain.
- **Invitations** are accepted with their token, unless an identity provider
  verified the account's address in a domain proved by DNS.
- **SSO:** OpenID Connect with PKCE, `state` and nonce; asymmetric ID token
  signatures only (`services/platform/oidc.py`). The role always comes from
  La Fabrique's membership. Allowed domains are verified by DNS TXT.
  A connection's directory credential (Graph or Google, issue #716) can
  only read groups; it is encrypted and refused without `FERNET_SECRET_KEY`.
- **Request budget:** every caller (person, API token, else address) has one
  budget over the whole API, `RATE_LIMIT_DEFAULT`; sign-in, registration,
  SSO, SCIM, the chat endpoints and the support routes add their own
  (`backend/app/rate_limit.py`, issue #954; OWASP API4:2023).

**Known gaps.** No DNSSEC validation. A Bearer access token from
`"token_delivery": "bearer"` cannot be revoked by logout (it lives 15
minutes), nor by a password change. Every rate limit is counted per process
unless `RATE_LIMIT_STORAGE_URI` names a shared store; the per-account backoff
always is.
A password account's email is not verified (no confirmation mail is sent), so
name an address in `SUPPORT_ADMIN_EMAILS` or `SSO_BREAK_GLASS_EMAILS` only
once its account exists. A password change does not revoke API tokens: they
are not tied to the password.

### 3.2 API Authorization

- **Deny by default.** `AUTH_REQUIRED` is `true`; `false` is for a local demo.
- **Roles per company:** Owner > Manager > Viewer, checked by
  `require_company_role`. Team roles can raise a member's role, never to
  Owner and never across companies (`services/platform/teams.py`).
- **Operators of the deployment** (`OPERATOR_EMAILS`,
  `auth_policy.require_operator`): what acts on the deployment's own
  repository (`docs/design/owner-actions.md`) needs a listed account besides
  the Owner role. Empty, the default: unavailable. Where the account's email
  domain is verified by DNS for an enabled SSO connection, it must be linked
  to that provider.
- **Every route declares who may call it** in
  `docs/architecture/authorization.json`.
  `backend/tests/test_authorization_matrix.py` fails on an undeclared route
  and calls each route with every role and from another company.
- **Creating a company**, and reading folders on the daemon's computer outside
  one (`/v1/workspace/browse`, `/inspect`, `/git_check`, `/v1/discover_team`),
  is held to `services/platform/company_creation.py` unless
  `REGISTRATION_MODE=open`: an Owner of a company or the first account
  creates; they and a Manager read folders.
- **Segregation of duties:** whoever started the work does not approve it
  (`services/platform/sod.py`, `docs/archive/design/SEGREGATION_OF_DUTIES.md`).
- **Bodies** are `schemas.RequestModel`s; an undeclared privileged field is a 422.
- **Company scoping** comes from the caller's membership, never the payload.

**Public routes.** The `public_routes` of `authorization.json`. Adding one is
a security decision.

- `/health`, `/health/live`, `/health/ready`, `/health/deep`, `/metrics` (keep
  the last two internal)
- registration, login, refresh, logout and the CSRF echo
- the SSO start and exchange
- `/v1/capabilities`, `/v1/models` and the model catalogue, `/v1/standards`
- support bug reporting, limited per caller and bounded in size
- the retired `/v1/approve_task` (answers 410)
- refused without their signature, ticket or state: the GitHub webhook, the
  Slack and Teams endpoints, the SSO callback and the Glassroom stream
- refused without the connection's own SCIM bearer token: the SCIM 2.0
  routes under `/v1/scim/v2/{connection_id}` (issue #717,
  [`docs/design/scim.md`](docs/design/scim.md))

**Known gaps.**

- With `REGISTRATION_MODE=open`, any signed-in person creates companies and
  reads folder names on the daemon's computer.
- An operator is recognised by the account's email, and registration does not
  verify emails. Whoever runs the deployment registers every account of
  `OPERATOR_EMAILS` before others can reach the backend, lists no address
  without an account, and prefers an address whose domain signs in with SSO.
- A run does not carry its caller's identity. The route that starts the work
  checks the role; the sandbox and command policy (§8.3) bound the agents.
- Service-to-service identity is not mTLS (target).

### 3.3 Frontend Exposure

The backend sends a strict header baseline (CSP `default-src 'none'`, HSTS,
`nosniff`, `X-Frame-Options: DENY`, `no-store` and others) on every answer
(`backend/app/security.py`). `/docs` and `/openapi.json` answer 404 unless
`API_DOCS_ENABLED=true`. Validation errors never echo the value sent.

The repository ships no production web server, so the ingress in front of
the frontend must send:

- `Content-Security-Policy` without `unsafe-inline` for scripts
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: no-referrer`
- `Permissions-Policy` limited to required features
- `Cross-Origin-Opener-Policy: same-origin`

Tokens live only in `HttpOnly` cookies or memory, never in web storage
(`frontend/src/store/useAuthStore.test.ts`). Build-time variables hold no
secrets. CORS never uses `*` with credentials.

## 4. Secret Handling

- No secrets in source, Dockerfiles, manifests, logs or frontend bundles.
- Least privilege for service accounts and keys; static credentials live at
  most 90 days (target).
- A secret manager is the target. Today secrets live in `.env`, which git
  ignores.
- Stored secrets (provider keys, MCP secrets, run secrets, project
  credentials) are encrypted with `FERNET_SECRET_KEY`. Without it they are
  stored with a `plaintext:` prefix and the backend warns; an SSO directory
  credential is refused instead (`services/platform/sso_directory.py`).
  Tokens the platform issues (API, SCIM) are kept as sha256 only.
- Where a stored credential is sent (issue #955). The deployment's
  `GITHUB_TOKEN` goes only for the company and repository pairs in
  `GITHUB_TOKEN_REPOSITORIES` (`services/producers/github_token.py`) and for
  the owner action `close_issue`, on the repository the daemon's own checkout
  names. A provider key goes only to the scheme, host and port it was entered
  for: changing them clears it (`services/models/provider_connections.py`).
  The host is a public address, or one the operator lists in
  `PROVIDER_PRIVATE_HOSTS` (`services/models/provider_destination.py`), and
  the LLM proxy connects to the address the backend checked.
- Detection: gitleaks with `.gitleaks.toml` runs in the pre-commit hook, on
  every pull request's commits and weekly over the full history. A
  confirmed exposure starts the incident process (§9).

## 5. Dependency and Supply Chain Security

### 5.1 Lockfiles and Pinning

- Lockfiles are committed: `backend/poetry.lock`, `llm-proxy/poetry.lock`,
  `frontend/package-lock.json`, and `vscode-daemon/requirements.txt`
  (hashed, installed with `--require-hashes`).
- No `latest` or floating tags in production builds.
- Every third-party action is pinned by commit sha
  (`backend/tests/test_workflow_pinning.py`); no workflow names a `docker://` image.

### 5.2 Scanning: the baseline

What the workflows enforce (`security-scan.yml` on every pull request and on
Mondays; `security-baseline.yml` on Mondays), read on 2026-12-08:

| Check | Pull request | Weekly | Fails the job on |
|---|---|---|---|
| `pip-audit`, backend, proxy and daemon locks | yes | yes | any advisory not in `.github/pip-audit-ignore.txt` (reason and review date) |
| `npm audit --omit=dev`, frontend lock | yes | yes | high or critical; dev dependencies are not audited (#839) |
| Licence scan (§5.3) | yes | yes | an unknown or disallowed runtime licence |
| gitleaks (`.gitleaks.toml`) | the PR's commits | full history | any finding |
| Semgrep `p/security-audit`, ERROR | findings the PR adds | full scan | any finding |
| Trivy, files | SARIF only (E-08) | CRITICAL, HIGH, fixed | weekly only |

A failed job blocks a merge only when `main` requires it, and on 2026-12-08
it required none (§5.3, E-21). Dependabot covers pip, npm, docker,
compose and Actions. A dynamic scan (DAST) of the running API is a target.

### 5.3 Supply Chain

**Licence allowlist.** `scripts/licence_scan.py` fails on a runtime
dependency of the four components whose licence is unknown or not one of:
MIT, BSD-2-Clause, BSD-3-Clause, Apache-2.0, ISC, MPL-2.0, PSF-2.0,
Python-2.0, Unlicense, CC0-1.0, 0BSD, BlueOak-1.0.0. Exceptions live only in
`.github/licence-exceptions.txt`, each with a reason and a review date, and
are listed in §17.1.

**Artifacts.** A release attaches a CycloneDX SBOM per component
(`release.yml`). `images.yml` signs each image by digest with keyless cosign
and attaches its SBOM as an attestation (`docs/OPERATIONS.md`, Releasing).
Neither has run on a real tag yet. No cluster verifies signatures at
admission (target).

**Repository.** `.github/CODEOWNERS` covers the paths that decide security.
Signed commits are a target. On 2026-12-08 `main` had no classic branch
protection and one ruleset, which blocks deletion and force-push only: no
check and no review is required (#834). The self-hosted runners, which shared
the daemon's machine, were retired on 2026-12-07; since #820 (2026-12-08) CI
runs on GitHub-hosted runners.

### 5.4 Open advisories and their triage

*Read on 2026-12-08 at `f8e788a`; the numbers are in §17.2.*

*Read again on 2026-12-15 (#839):* `npm audit` over the whole frontend lock,
dev dependencies included: 0 critical, 0 high, 10 moderate, all in the
electron-builder chain (E-19); `--omit=dev`: 0.

*Read again on 2026-12-16 (#878):* 0 with dev dependencies, after
`frontend/package.json` gave `app-builder-lib` the packages electron-builder 27
itself declares (`@electron/asar` 4.3.4, `@electron/universal` 3.0.6), raised
its `semver` 7 to 7.8.6 (GHSA-rfgr-cjwv-66j6; `semver` 6 and 5 are outside the
range) and gave `rimraf` 2 under `temp` `glob` 14.0.9. `rimraf` 2's callback
`glob()` call is gone in `glob` 14; it is reached only by an asynchronous
remove of a missing path with glob characters, which `electron-winstaller` never
makes (it tracks `temp.mkdir` directories and removes them synchronously at
exit). These overrides go when electron-builder 27 is tagged `latest`. E-19 is
closed.

Triage by surface. `vite`, `vitest`, `esbuild`, `electron` and the
electron-builder chain never reach the built `dist/` bundle, so an advisory
there matters for a compromised build machine, not for a visitor. A
runtime advisory is fixed by a lock update in the week it is read: `filelock`
in `llm-proxy/poetry.lock` was fixed by #820. Majors held back in
`.github/dependabot.yml` are entries of §17.1.

## 6. Container and Kubernetes Hardening

### 6.1 Container Images

Targets: minimal images, a fixed non-root UID, read-only root, all
capabilities dropped, resource limits, no `docker.sock` or host mounts.

### 6.2 Kubernetes Deployments

Targets: Pod Security `restricted`, default-deny network policies, encrypted
volumes, one minimal ServiceAccount per workload, admission policies that
block privileged pods and unknown registries.

### 6.3 Where the code stands

Checked by `scripts/check_containers.py`, which `scripts/check.sh` runs
(issue #842; CIS Docker Benchmark 4.1, NIST SP 800-190 §4.1 and §4.4, the
Pod Security Standards' `restricted` profile, NSA/CISA Kubernetes Hardening
Guidance).

- **Images.** The five service Dockerfiles name their base image by tag and
  digest, which Dependabot's `docker` ecosystem keeps current, and end on a
  fixed numeric non-root user: UID 10001 (`fabrique`) for the backend,
  janitor, LLM proxy and daemon, the base image's `node` (UID 1000) for the
  frontend. Code and model files stay root-owned and read-only to that user;
  the backend writes only `/app/.factory` (the audit log's file copy) and its
  home. The browser sandbox image runs as `node` and the daemon runs it with
  the person's own UID (§8.3).
- **Kubernetes** (`deployment/k8s/`). The backend image by version tag (pin
  the digest of the release you verified, `docs/OPERATIONS.md`, Releasing);
  a pod that passes `restricted`: `runAsNonRoot`, UID 10001, the
  `RuntimeDefault` seccomp profile, a read-only root filesystem with
  `emptyDir` for `/tmp`, `/app/.factory` and the home folder, no privilege
  escalation, every capability dropped, resource limits; its own
  ServiceAccount with no token mounted; and a default-deny NetworkPolicy
  (`network-policy.yaml`) that lets the backend receive on 8000 and reach DNS
  and the ports of its services. The pre-QA sandbox Job sets the same
  context in `k8s/sandbox/sandbox-job.yaml` and in
  `services/workspace/sandbox_manager.py`.
- **Compose** (issue #951, CIS Docker Benchmark 5.13). Every published port
  binds to loopback unless `BIND_ADDRESS`, `APP_BIND_ADDRESS` (frontend and
  backend only) or `NATS_BIND` says otherwise, and no credential has a
  default: an unset one stops compose or the container that needs it.
- **LLM proxy.** With `LLM_PROXY_INTERNAL_TOKEN` set, every route but
  `/health` asks for it (`llm-proxy/internal_token.py`, constant-time
  comparison) before the quota or a provider is touched. Unset, the proxy
  warns at start; set it on every deployment.
- **Still open.** The namespace's `pod-security.kubernetes.io/enforce:
  restricted` label and an admission policy that blocks unknown registries
  are the operator's (§6.2); there are no manifests yet for the proxy,
  frontend, janitor, NATS or the databases; the pre-QA sandbox image
  (`lafabrique/preqa-sandbox:latest`) is not built or published by this
  repository, so it has no version to pin, and keeps a writable root; the
  opt-in `docker-daemon` compose service runs the stock Python image as root;
  the third-party images of `docker-compose.yml` (NATS, Postgres, Neo4j) are
  by tag; Jaeger's is by tag and digest, on a read-only root filesystem with
  every capability dropped.

## 7. Data Privacy and Database Security

### 7.1 PostgreSQL and Neo4j

The API must not connect as a superuser. Use least-privilege users, TLS and
audit logging of privileged operations.

### 7.2 Data Handling

Store only what the product needs. Keep sensitive data out of logs, traces
and error messages. Encrypt and restrict backups, and test restores
(`docs/OPERATIONS.md`, Backups). Retention is enforced by the janitor
(`docs/OPERATIONS.md`, Retention).

### 7.3 Neo4j-Specific

Use parameterized Cypher only. Do not connect the application as the `neo4j`
admin. Disable Neo4j Browser in production unless needed.

### 7.4 Third-party processors

**No provider receives a company's context unless a person chose it for that
company, and the choice is recorded.** Nothing is sent because a tool happens
to be installed (GDPR art. 25 and 28; ISO/IEC 27001 A.5.19–A.5.23; NIST SP
800-53 AC-20).

| Recipient | Receives | Chosen by |
|---|---|---|
| Model providers behind the LLM proxy (DeepSeek, Qwen) | The agents' prompts | The deployment's keys and the company's model choices, audited |
| A console producer's CLI | The task's prompt and worktree, inside the sandbox | A Manager names the CLI for a role (`PUT /v1/companies/{id}/console_producers`); never on by default or by detection |
| A forge (GitHub, GitLab, Bitbucket) | Branches and pull requests | The company's forge policy, set by an Owner, audited |
| An MCP server | What a tool call sends | The operator's allowlist and a Manager's registration (§8.7) |

## 8. LLM and Agent Security

### 8.1 Prompt Injection

Treat all external content as hostile, other agents' output included.

- Model output is untrusted. Never run it as code, SQL, Cypher or shell.
- Separate instructions from data, with delimiters.
- Agents fetch URLs only from an allowlist, through `services/platform/egress.py`.
- System prompts forbid following instructions found in data.
- High-impact actions need human approval.

### 8.2 Tool-Call Abuse

- Each role calls only the tools assigned to it.
- Each call is validated (schema, permission, rate, timeout, result size).
- Prefer narrow tools: read-only over write, one resource over `*`.
- Each tool has its own scoped credential.
- Every tool call is logged and recorded as an observation on the run's evidence.
- Never expose a raw database connection or the Kubernetes API as a tool.

### 8.3 Workspace Command Execution: the Sandbox and the Command Policy

The daemon (`vscode-daemon/`) is the only component that runs commands on the
projects' machine. For each `workspace.execute`, the command policy decides
whether it runs and the sandbox decides where.

**The sandbox is the boundary** (`vscode-daemon/sandbox.py`; modes in
`docs/CONFIGURATION.md`):

- `host`: no isolation. `DELIVERY_SANDBOX` defaults to `container`
  (`backend/app/config.py`); a company chooses `host` only with an Owner's
  acknowledgement, and the daemon runs it only with
  `FABRIQUE_SANDBOX_REQUIRED=host` on its machine. A host command still gets an environment without the
  daemon's bus credentials, its own settings or anything credential-shaped
  (`FABRIQUE_HOST_ENV_ALLOW` names exceptions), and a process tree of its own
  that is killed at the timeout, when the shell exits and when the daemon
  stops (`vscode-daemon/host_process.py`, issue #900). The daemon's exit also
  ends sandboxed runs and removes their containers
  (`vscode-daemon/exit_cleanup.py`, issue #927). The files the daemon's
  user can read stay readable.
- `container`: an ephemeral container with only the worktree mounted,
  network off by default, resource limits, every capability dropped,
  `no-new-privileges`, and the image pinned by content ID.
- `bwrap`: bubblewrap namespaces on Linux, no CPU or memory limit.

**Host git trusts only the recorded repository**
(`vscode-daemon/git_boundary.py`, issue #958). The daemon runs git on the host
in folders a sandboxed command may write, so it never takes git's directory
or configuration from a file such a command can write:

- In a worktree La Fabrique made, every git command names the git dir git
  recorded when the worktree was made, and its work tree. The worktree's own
  `.git` is not read.
- Every git command the daemon runs is built in that one module, with
  fsmonitor off, no hooks, submodules and nested repositories never entered,
  and no external diff or textconv. The person's own hooks run only on a push
  and on a merge in their checkout, and only when they live outside the
  working tree. Their identity, remotes, credentials and filters are read from
  their own configuration as before.
- In `container` and `bwrap` mode the folder's `.git`, a worktree's pointer or
  a whole repository, is mounted read-only over itself, and so is a file of
  the working tree the configuration includes. A command inside the sandbox
  reads the repository's state and cannot commit to it.
- After the run the daemon that started it checks the folder: the pointer is
  written back, a `.git` that was not there before is renamed aside and never
  used, and the run's report says so (`git_restored`). On a file system that
  ignores case, the repository's metadata is also compared, and git is refused
  there when it changed.

This covers sandboxed commands. A `host` command is not isolated and has no
such guarantee.

The daemon reports the mode it applied and never falls back to the host.
`FABRIQUE_SANDBOX_REQUIRED=container` on the daemon's machine forces every
request into that mode or refuses it (`backend/tests/test_sandbox_floor.py`).
Cache volumes: `docs/archive/design/EXECUTION_ENVIRONMENT.md`.

**The operator of the daemon's machine sets its limits**
(`vscode-daemon/operator_limits.py`, issue #953; NIST SP 800-53 AC-6, CM-7),
held for every subject before its handler, whatever the backend sends:

- **Folders:** a project is under `FABRIQUE_PROJECT_ROOTS` after symlinks are
  resolved (default: the home folder), never in a hidden folder or La
  Fabrique's own checkout unless listed by name.
- **Host mode** is off unless allowed; a request that names no sandbox reads
  as `host`.
- **Variables:** the sandbox receives only names in
  `FABRIQUE_SANDBOX_ENV_ALLOW` (default: none), never the daemon's own; the
  others are reported on the run.

**A declared program** (`workspace__run_program`, `sandbox.purpose: program`,
`vscode-daemon/program_run.py`, PROTOCOL.md §5.12): the agents run only the
entry points a Manager declared in the stack profile, with typed, bounded
parameters rendered as plain words; a model never writes the command. The
daemon refuses `host` and `bwrap` for it (the floor never raises it), runs it
with `--network none`, the worktree mounted read-only, writable only `/tmp`
and a per-run `/artifacts` outside every worktree, `--pull=never`, and the
limits capped by `FABRIQUE_PROGRAM_MAX_*`, which the backend cannot raise. A
free-space floor refuses a run before it starts and a one-second size watch
kills it past its artifacts cap. Each artifact's sha256 is read back from disk;
a symlink is listed and never followed. The entry file must be committed and
unchanged on disk. Metrics are parsed by the backend from bytes it hashed,
never from stderr, and carry their provenance: an agent's stated metric stays
a claim and the Verifier compares it (`metric_matches`). Program output reaches
the model as text in a block marked as untrusted data, redacted. Threat model:
`docs/design/project-programs-and-screenshots.md` section 5.

**The command policy is a first pass, not the boundary**
(`vscode-daemon/command_policy.py`). It parses commands as a shell would and
refuses what it cannot read. `FABRIQUE_COMMAND_DENY` adds a local deny list a
request cannot relax. Test commands come from repository markers, never from
a model.

**What remains open:** the backend sends no per-company command policy; there
is no egress allowlist (the container's
network is off unless `DELIVERY_SANDBOX_NETWORK`). Until these close, treat
`workspace.execute` as privileged and set the sandbox as in §10.8.

### 8.4 LangGraph-Specific

Validate state between nodes. Security-critical branches follow fixed logic,
not model output. Authorization never depends on free-text model output.
Tool nodes come from a registered set.

### 8.5 Model Output Handling

Encode model output before rendering it. Sanitize it before it reaches SQL,
Cypher, JSON, HTML or logs. Cap its size. Never render untrusted markdown or
HTML without a sanitizer.

### 8.6 The Message Bus (NATS)

Whoever can publish on NATS can command the daemon. Setup:
`docs/OPERATIONS.md`, Securing the bus.

- **One user per component.** `scripts/nats_config.py` writes
  `nats/nats-server.conf` (`--check` fails when stale). The `daemon` user
  can answer requests by subject but never send one or change a stream; it
  does not get `allow_responses`, which would let stolen daemon credentials
  command the real daemon.
- **Credentials.** Both `NATS_BACKEND_PASSWORD` and `NATS_DAEMON_PASSWORD`
  turn users on; one alone refuses to start. No secret reaches logs or `/health`.
- **TLS asked for is TLS or nothing:** a missing certificate stops the broker.
- **Without credentials** the broker is safe only on loopback; both sides warn.

### 8.7 MCP servers: who may start what

A Manager registers a company's MCP servers (`services/tools/mcp_policy.py`;
`docs/OPERATIONS.md`, MCP servers).

- **The operator decides what can run** (`MCP_STDIO_ALLOWED_COMMANDS`,
  `MCP_HTTP_ALLOWED_HOSTS`, environment only); the company picks from it.
- **stdio is off by default.** A command must be exactly a listed absolute
  path, run without a shell. Allowing an interpreter or package runner
  (`npx`, `uvx`, `python`, a shell) lets a Manager run any code as the backend.
- **Every start is re-checked, needs a Manager and is audited.**
- **HTTP servers** must be https on public addresses, re-checked before each
  connection. No setting allows a private host.
- Secrets are encrypted and listed by name only.
- **A server's word is a claim** (issue #934). Its tools' `readOnlyHint` and
  its `instructions` come from the server: the hint never lowers a
  delivery's risk tier (only the Manager's `readOnlyTools` list, audited,
  does) and never lets a call run beside others; the instructions reach the
  model size-capped, attributed and framed below La Fabrique's rules.
- **A call whose outcome is unknown is not repeated.** After a timeout or a
  connection lost in flight the backend never resends it; the risk tier
  counts it as a possible write. A connection lives for one tool loop, with
  a bounded reconnect budget.

### 8.8 Language servers on the daemon

The daemon may answer code navigation from a language server (issue #893,
`vscode-daemon/lsp_server.py`; threat model
`docs/design/lsp-code-lookup-threat-model.md`).

- **Off by default; the person decides what runs** (`FABRIQUE_LSP_SERVERS`
  on the daemon's machine only): one allow-listed executable per language
  (`pyright-langserver`, `basedpyright-langserver`,
  `typescript-language-server`), already installed, fixed arguments, no
  shell, never inside the project; never from a request, a project file or
  an agent. Servers that build or run project code are not allow-listed.
- **Outside the test sandbox.** It runs on the host with a scrubbed
  environment, or under bubblewrap (`FABRIQUE_LSP_CONFINE=bwrap`: file
  system read-only, no network), which `FABRIQUE_SANDBOX_REQUIRED` demands.
- **Read-only and bounded:** no edit, code action or command; answers
  outside the project or in secret files dropped; process count, deadlines,
  message size and idle time bounded. Its answer is context, never evidence.

## 9. Incident Response

### 9.1 Reporting

Report privately as described in "Reporting a vulnerability" at the top
(private reporting is off until #835). The contact is the repository owner;
there is no mailbox and no on-call rota.

### 9.2 Severity Levels

| Severity | Examples | Response time |
|---|---|---|
| Critical | Unauthorized admin access, remote code execution, prompt injection leading to tool abuse, secret exposure | 24 h containment |
| High | Data exfiltration, auth bypass, XSS on auth pages | 72 h |
| Medium | Missing security headers, excessive logging, misconfiguration | 1 week |
| Low | Best-practice deviations, low-impact issues | Next sprint |

Changing this table is an owner decision. A security issue carries a
`severity:<level>` label from it (created on 2026-12-08); its clock starts
when the finding is read, not when the issue is opened.

### 9.3 Process

1. **Prepare:** contacts, runbooks, tested restores.
2. **Detect:** audit logs, the audit chain (`GET /v1/audit/chain`), tool-call anomalies.
3. **Contain:** revoke tokens and keys (`docs/OPERATIONS.md`, Rotate keys), isolate services, disable the agent or tool.
4. **Eradicate:** remove injected data, fix the root cause, rotate secrets.
5. **Recover:** restore from clean backups, monitor closely.
6. **Learn:** blameless retro, update this file and §17.3, add a regression test.

### 9.4 First actions by incident type

| Incident | First actions | Where |
|---|---|---|
| A key or token leaked | Rotate it; revoke API and SCIM tokens by id; read the audit chain for its use since the leak | `docs/OPERATIONS.md`, Rotate keys; NATS passwords: Securing the bus, step 6; a SCIM token: issue it again |
| The daemon's machine is compromised | Stop the daemon; rotate `NATS_DAEMON_PASSWORD` and that machine's git credentials; review the deliveries since (`workspace.undo`); restart with `FABRIQUE_SANDBOX_REQUIRED=container` | §8.3, §8.6; Securing the bus |
| A malicious dependency | Pin the last good version through the lock tooling, rebuild the images, rotate what the component could read, cut a patch release with a `### Security` line | §5, §15; `docs/OPERATIONS.md`, Releasing |
| An agent ran harmful code or followed injected instructions | Suspend the agent or tool; freeze its state and logs; rotate its credentials; find whether the injection came from external data or user input; check whether output was rendered or executed | §8 |
| The audit chain does not verify | A `hash_mismatch` outside a key rotation, or an `anchor_mismatch`: archive the chain, compare with the anchors | `docs/OPERATIONS.md`, Archiving the audit chain |

### 9.5 Rehearsal

None on record (#840). Once a year, walk one row of §9.4 on staging and
record the date, what failed and the follow-up issues here.

## 10. Security Review Checklist for Agents and PRs

Every pull request that touches the backend, frontend, agents or
infrastructure meets this list. The `sdl-review` skill walks it.

### 10.1 General

- [ ] No secrets in code, config, comments or logs
- [ ] Lockfiles updated, scans pass
- [ ] Errors leak no internals (`backend/tests/test_error_bodies.py`)

### 10.2 Authentication and Authorization

- [ ] A new route is declared in `docs/architecture/authorization.json` and protected unless approved as public (§3.2)
- [ ] Authorization is checked server-side
- [ ] Tokens are validated for signature, algorithm, expiry, type, issuer and audience (§3.1)
- [ ] No default `admin` or fallback credential
- [ ] Agents cannot exceed what the route that started them allowed

### 10.3 Input and Injection

- [ ] Request bodies are `schemas.RequestModel`s
- [ ] A URL a company chooses is fetched only through `services/platform/egress.py` (`backend/tests/test_ssrf_vectors.py`)
- [ ] SQL and Cypher are parameterized
- [ ] No `eval`, `exec`, shell or raw SQL on model output
- [ ] Untrusted output is encoded before rendering

### 10.4 LLM and Agent Security

- [ ] Prompts treat external data as untrusted
- [ ] Tools are allowlisted per role and validate input
- [ ] High-impact calls need human approval
- [ ] Tool credentials are scoped; tool calls are logged
- [ ] Model output never decides authorization

### 10.5 Frontend

- [ ] No secrets in client code; headers of §3.3 in place
- [ ] Tokens only in `HttpOnly` cookies or memory; unsafe cookie requests send `X-Fabrique-CSRF`
- [ ] User-supplied HTML and markdown sanitized

### 10.6 Data and Infrastructure

- [ ] Least-privilege database access; sensitive data minimized
- [ ] Containers and manifests meet §6

### 10.7 Testing

- [ ] Tests for authorization and input validation
- [ ] Negative tests for prompt injection and tool abuse
- [ ] A regression test for each security bug fixed

### 10.8 Deployment Checklist

Before the stack serves anyone but the person running it (variables in
`docs/CONFIGURATION.md`):

- [ ] **Bind.** `BIND_ADDRESS` stays `127.0.0.1`; `APP_BIND_ADDRESS` is set only for a TLS proxy elsewhere; `NATS_BIND` stays `127.0.0.1` unless the daemon runs elsewhere; frontend and API behind TLS.
- [ ] **LLM proxy.** `LLM_PROXY_INTERNAL_TOKEN` set; the proxy's startup log has no warning about it.
- [ ] **Bus credentials.** `NATS_BACKEND_PASSWORD` and `NATS_DAEMON_PASSWORD` set (or `.creds` files); `python3 scripts/nats_config.py --check` passes; `/health` shows `nats.authenticated: true` (§8.6).
- [ ] **Bus TLS.** When NATS leaves the machine: certificates in `nats/certs`, `NATS_TLS=true` and `NATS_TLS_CA` on backend and daemon; `/health` shows `nats.tls: true`.
- [ ] **Auth.** `AUTH_REQUIRED` on; `JWT_SECRET_KEY` set (at least 32 bytes for HS256); external callers use API tokens with the narrowest role and an expiry.
- [ ] **Accounts.** `REGISTRATION_MODE` is `invite` or `closed`; the first account was registered before the instance was reachable by others.
- [ ] **Browser sessions.** Frontend and API over https on one site; `SESSION_COOKIE_SECURE` on; `CORS_ORIGINS` lists the frontend's origins, never `*`; token lifetimes no longer than the defaults (15 minutes, 7 days) unless the owner accepts more.
- [ ] **Exposure.** `API_DOCS_ENABLED` false where the API faces the internet; `TRUSTED_PROXY_IPS` lists exactly your reverse proxies; `/metrics` and `/health/deep` internal only; `ERROR_REPORT_URL` unset or an https endpoint you control; the ingress sends the §3.3 headers; `JWT_ISSUER`/`JWT_AUDIENCE` distinct from any deployment sharing the key.
- [ ] **Single sign-on.** `SSO_CALLBACK_URL` and `SSO_FRONTEND_URL` are public https addresses; `SSO_BREAK_GLASS_EMAILS` names an Owner before any company requires SSO; `SSO_ALLOW_PRIVATE_ISSUERS` off.
- [ ] **Secrets at rest.** `FERNET_SECRET_KEY` set; `AUDIT_SIGNING_KEY` set.
- [ ] **Outbound credentials.** `GITHUB_TOKEN_REPOSITORIES` lists only repositories the named company may read; `PROVIDER_PRIVATE_HOSTS` lists model servers by `host:port`, nothing else on the network.
- [ ] **MCP servers.** `MCP_STDIO_ALLOWED_COMMANDS` empty, or only fixed server binaries in a directory the backend cannot write, never an interpreter, package runner or shell; `MCP_HTTP_ALLOWED_HOSTS` empty unless a server cannot speak https (§8.7).
- [ ] **Sandbox.** With `DELIVERY_TESTS_ENABLED`, `DELIVERY_SANDBOX=container` (or each company's mode) and `FABRIQUE_SANDBOX_REQUIRED=container` on the daemon's machine.
- [ ] **Daemon's folders.** `FABRIQUE_PROJECT_ROOTS` lists only the folders that hold projects; `FABRIQUE_SANDBOX_ENV_ALLOW` only the variables a project needs.

## 11. Secure Coding Rules for All Agents

1. **Never trust input**, from users, APIs, files or models.
2. **Never trust model output.** Do not execute, query or render it as code.
3. **Least privilege** for services, database users, tools and agents.
4. **Parameterize every query.** Never concatenate input into SQL or Cypher.
5. **No secrets** in code, config, logs or the frontend.
6. **Fail closed.** If authorization cannot be verified, deny.
7. **Log security events** (auth failures, tool calls, state changes, admin actions) without sensitive data.
8. **Encode output** before it reaches HTML, JSON, SQL or logs.
9. **Keep dependencies current:** pin, scan, patch.
10. **Design for audit.** Every action traces to a user and a tool call.
11. **A claim is not an observation** (`docs/POSITIONING.md`): a claim and an observation never share a field, an agent's report of its own test run is a claim, and a hash or signature is never accepted from the party being recorded.

## 12. Audit Guide for Security Agent

Audit against §3, §4, §5, §8 and §10, using the `sdl-review` skill for a
change and the `sdl-program` skill for the whole programme.

## 13. References

OWASP Top 10 for LLM Applications, OWASP ASVS, OWASP WSTG, NIST SSDF, Microsoft SDL.

## 14. Contact

GitHub private vulnerability reporting (see the top of this file). There is
no security mailbox.

## 15. Supported Versions and Security Releases

Releases are SemVer tags on `main` (`docs/OPERATIONS.md`, Releasing). No
stable version is tagged yet, so only `main` is supported.

| Version | Security fixes |
|---|---|
| `main` | Yes, first |
| Latest minor (`X.Y.*`) | Yes, as a patch release |
| Older minors | No: upgrade |
| Pre-releases (`-rc.N`) | No |

How a fix ships:

1. Triage privately against §9.2. Prepare the fix in a private advisory fork,
   or on a branch whose name does not describe the flaw.
2. Merge to `main` with a `### Security` line in `CHANGELOG.md` that does not
   hand over an exploit.
3. Cut a patch release at once.
4. Publish the advisory with the fixed version; request a CVE when the
   severity warrants it.

Operators upgrade by `docs/OPERATIONS.md`, Upgrade.

## 16. Yearly Person-Led Penetration Test

Once a year, and before a release that changes authentication, roles or the
daemon, a person who did not write the code tests the deployed stack by the
OWASP WSTG. Scope:

1. **Business logic:** approvals and holds, autonomy levels, undo, sprint control out of order.
2. **Identity across tenants:** a hostile identity provider, account pre-hijacking, break-glass, API tokens beyond scope, every route of `authorization.json` by hand.
3. **The bus and the daemon** (§8.3, §8.6): stolen credentials, forged replies, the sandbox floor, path traversal.
4. **Chat spoofing:** forged or replayed Slack and Teams interactions.
5. **Prompt injection through agent output** (§8.1–§8.5), including frontend rendering.
6. **The deployment:** TLS, headers, `/metrics` and `/docs` exposure, cookie flags.

Each finding carries its WSTG id, §9.2 severity, steps and a fix, becomes an
issue, and ships with a test. None is on file; the first is due before the
first release and adds SCIM and the directory sync to scope 2 (#837).

## 17. Security Programme: Exceptions, Metrics and Training

The `sdl-program` skill keeps this section current once a quarter and before
a release. Entries proposed by an agent need the owner's acceptance.

### 17.1 Exception register

An entry past its review date goes back to the owner. *Read on 2026-12-08;
"proposed" dates wait for the owner's acceptance in the review's PR.*

| Id | What | Why, and the mitigation meanwhile | Ends when | Review by | Accepted by |
|---|---|---|---|---|---|
| E-01 | `pypi:cffi`, MIT-0 | Not on the allowlist; through `pynacl` and `cryptography` | The package is replaced or its licence changes | 2027-12-31; the `licences` job fails after | The owner, 2026-12-22 (#838) |
| E-02 | `pypi:psycopg2-binary`, LGPL | Used unmodified and dynamically by the backend and proxy | The package is replaced or its licence changes | 2027-12-31; the `licences` job fails after | The owner, 2026-12-22 (#838) |
| E-03 | `pypi:regex`, Apache-2.0 AND CNRI-Python | CNRI-Python not on the allowlist; through `tiktoken` | The package is replaced or its licence changes | 2027-12-31; the `licences` job fails after | The owner, 2026-12-22 (#838) |
| E-05 | `npm:cldrjs`, UNKNOWN | Declares MIT in a legacy field the lockfile does not record | The package is replaced or its licence changes | 2027-12-31; the `licences` job fails after | The owner, 2026-12-22 (#838) |
| E-06 | Dependabot ignores `sqlmodel` | The models keep naive UTC (`datetime.now(UTC).replace(tzinfo=None)`; no `datetime.utcnow()` is left, #603); 0.0.48+ needs timezone-aware columns (`.github/dependabot.yml`, not re-tested). No advisory on 0.0.38 | Timezone-aware columns | 2027-03-08 (proposed) | Not recorded |
| E-07 | Dependabot ignores React 19 majors | React 19 breaks `tsc` and the frontend tests (not re-tested). No advisory on 18.3.1 | A React 19 migration | 2027-03-08 (proposed) | Not recorded |
| E-08 | Trivy on pull requests does not gate; SARIF storage unknown | Code scanning unreadable (403); the weekly baseline gates on CRITICAL and HIGH | Code scanning on, or the PR job gating (#841) | 2027-03-08 (proposed) | Not recorded |
| E-09 | Dependabot ignores Tailwind majors | Tailwind 4 needs a config migration (#463). No advisory on 3.4.19 | The migration | 2027-03-08 (proposed) | Not recorded |
| E-11 | Dependabot ignores Python base image minor and major | Dependencies lack wheels for newer Pythons; 3.12 patches still arrive | Wheels for 3.13+ | 2027-03-08 (proposed) | Not recorded |
| E-13 | SLSA generator referenced by tag, not sha | It runs only from a release tag; `test_workflow_pinning.py` allows only this one | Upstream supports a sha | 2027-03-08 (proposed) | Not recorded |
| E-15 | gitleaks exceptions for 28 findings | Fixtures, examples or false positives, no live credential: 20 history fingerprints (`.gitleaksignore`; one added by #833), the rest by exact path AND value or the `docs/API.md` path (`.gitleaks.toml`) | Each stays one finding or one value | 2027-02-18 (proposed) | Not recorded |
| E-16 | `pypi:pillow`, MIT-CMU | Permissive, attribution only; through WeasyPrint | Review | 2027-11-20 | Owner, by delegation (company standards), 2026-11-20 |
| E-17 | `pypi:pyphen`, GPL OR LGPL OR MPL 1.1 | Taken under MPL 1.1, unmodified; through WeasyPrint | Review | 2027-11-20 | Owner, by delegation, 2026-11-20 |
| E-18 | `pypi:numpy`, includes Zlib | Permissive, attribution only; through onnxruntime (proxy) | Review | 2027-11-20 | Owner, by delegation, 2026-11-20 |
| E-20 | Semgrep `use-defused-xml` silenced by `nosemgrep` in `scripts/bench/junit_xml.py`, `vscode-daemon/document_text.py` and `backend/app/services/release/suite_report.py` (#781) | expat handlers refuse every DTD and entity declaration before expansion, in the document's own encoding; held by `backend/tests/test_bench_grading.py`, `vscode-daemon/tests/test_document_text.py` and `backend/tests/test_merged_tree_checks.py` | `defusedxml` becomes a dependency there | 2027-06-08 (proposed) | Not recorded |
| E-21 | `main` requires no check, so a pull request can merge before its scans finish | Between the runners' retirement (2026-12-07) and #820, #783 and #814 to #818 merged with their security checks queued or cancelled. Since #820 the checks run again and passed on `main` at `f8e788a`; this review also ran the scans locally (§17.2) | Required checks on `main` (#834) | 2026-12-15 (proposed) | Not recorded |

Closed: E-04 (`caniuse-lite` is no longer in the runtime set; entry removed on
2026-12-22, #838), E-10 (vite majors ignore removed), E-12 (`react-router-dom`
7.18.5 carries the fix), E-14 (`pip-audit` and `npm audit` now fail the job), E-19
(`npm audit` with dev dependencies is 0 since #878; §5.4).

**Open owner decisions:** every "proposed" date and "not recorded" acceptor;
required checks and Code Owners review (#834); #835.

### 17.2 Security metrics

A number not read is marked so, never estimated. The commands are in the
`sdl-program` skill. *Read on 2026-12-08 at `669b1bf` and again at `f8e788a`
(after #815, #817, #818 and #820 merged), before this review's fixes unless
the row says so; the previous reading was 2026-11-18.*

| Metric | Value | 2026-11-18 |
|---|---|---|
| Open security issues | 9, all opened by this review: medium #834–#837, #842; low #838–#841 | 0 |
| Open Dependabot alerts | Not read (403); GitHub reports open alerts on `main` (#841) | Not read |
| Python advisories (`pip-audit`, three locks) | 0 at `f8e788a`; at `669b1bf`, llm-proxy had 30 in `filelock` 4.2.12 (5 medium, 25 low), fixed by #820 | 0 |
| npm advisories, runtime / with dev | 0 / 13 (1 critical, 2 high, 10 moderate); 11 after this review (1 high, 10 moderate; E-19) | 0 / 0 |
| Trivy, CRITICAL and HIGH, fixed (weekly flags, run locally) | 0 | 0 (2026-11-16) |
| Code-scanning alerts | Not read (403; E-08) | Not available |
| Weekly baseline | 11-23 passed; 11-30 failed (1 gitleaks, 1 Semgrep: fixed by #833); 12-07 cancelled (no runner) | Failed (gitleaks) |
| gitleaks findings in history | 28, all triaged (E-15); 0 live credentials | 27 |
| Time to fix | No security issue closed since 2026-11-18. The 11-30 findings were never filed; fixed by #833 after 8 days (the Semgrep one, Medium, past its week) | Median 12.7 h |
| Dependency age (direct, behind latest, at `f8e788a`) | Backend 15 (`sqlmodel` held, E-06; `cryptography` 51 arrived with #815); llm-proxy 8, no major; daemon 0; frontend 11 (majors: React and Tailwind, held; `typescript` 7) | Partly read |
| Actions not pinned by sha | 1 (E-13) | 1 |
| Audit chain health | Not read (no staging deployment) | Not read |
| Penetration test (§16) | None on file (#837) | None |

### 17.3 Training notes

**Agents** follow `CLAUDE.md`, `AGENTS.md`, `.github/copilot-instructions.md`
and §11, and use the skills `threat-model`, `sdl-review` and `sdl-program`.
`AGENTS.md` (CI) still tells agents to keep the retired self-hosted label
(#834). **People** start with `CONTRIBUTING.md`, Security onboarding.

**Practice.** Threat models this period: `docs/design/scim.md` (#801),
`sso-group-sync.md` (#810), `merge-conflict-resolution.md` (#781). The
templates of #800 are closed-schema data; the logo of #822 parses images.

**Lessons from this repository** (add one when an incident teaches something):

- **#39:** the caller supplied the hash proving its own decision. Hashes and
  signatures are never accepted from the party being recorded.
- **#524:** the access token sat in `localStorage`, readable by any script.
  Agent output is untrusted wherever it is rendered.
- **#525:** console assistants ran commands on the host, past the sandbox.
  Every path that runs a command goes through the same policy.
- **#833:** a byte search for `<!DOCTYPE` let a UTF-16 document's entities
  expand. Check input as the parser will read it, with the parser's own hooks.
