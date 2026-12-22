# Operations runbook

How to run La Fabrique from this repository, commands first. Every variable
is in [`CONFIGURATION.md`](CONFIGURATION.md).

## Deploy

1. Copy `.env.example` to `.env`. Set at least `POSTGRES_PASSWORD`,
   `NEO4J_PASSWORD` (unless you run [without Neo4j](#neo4j)),
   `JWT_SECRET_KEY`, `FERNET_SECRET_KEY`, `AUDIT_SIGNING_KEY`,
   `LLM_PROXY_INTERNAL_TOKEN` and `DEEPSEEK_API_KEY` (the default team runs
   on DeepSeek alone;
   `QWEN_API_KEY` is optional). DeepSeek processes requests in China: read
   `DEEPSEEK_API_KEY` in `CONFIGURATION.md` before personal or client data
   goes through it.
2. `docker compose up -d` starts Postgres, NATS, the LLM proxy, the backend,
   the frontend, the janitor and [Neo4j](#neo4j).
3. Start the workspace daemon on the computer that holds the projects:
   `./scripts/start-daemon.sh` (`.ps1` on Windows). On a server instead
   (`docker compose --profile docker-daemon up`), also set
   `DELIVERY_SANDBOX=container` and `FABRIQUE_SANDBOX_REQUIRED=container`.
   Projects outside your home folder need `FABRIQUE_PROJECT_ROOTS`.
   Keep `NATS_BIND=127.0.0.1` unless the daemon is on another machine
   ([Securing the bus](#securing-the-bus)).
4. Check `GET /health` and the model keys (below). Register the first user
   and create a company, before other people can reach the instance: the
   first account needs no invitation, every later one does
   ([Who may join](#who-may-join)).

Every service restarts after a crash or a reboot, except one you stopped
(`docker compose stop`), and keeps at most 30 MB of container logs.
`docker compose ps` shows each one's health. `up` stops with
`dependency failed to start` when the backend cannot: read
`docker compose logs backend`.

Also:

- Serve the frontend and API over https on one site (sessions use
  `Secure; SameSite=Strict` cookies). List the frontend's origins in
  `CORS_ORIGINS`, never `*`.
- The backend container runs `alembic upgrade head` on start, over the
  migrations `docker-compose.yml` mounts from `backend/alembic/` (a new one
  needs no rebuild of the image). By hand, run
  it yourself or set `DB_AUTO_UPGRADE=true`.
- Set `API_DOCS_ENABLED=false` on a stack that faces users.

### Who may join

`REGISTRATION_MODE` decides ([`CONFIGURATION.md`](CONFIGURATION.md)); the
default is `invite`.

- **Invite a person.** A Manager or an Owner invites the address in Members
  and sends the link it shows, once, to that person (La Fabrique sends no
  invitation mail). The link leads to signing in or registering with that
  address, and then to joining the company.
- **`closed`** suits an instance whose people all come from single sign-on:
  register the first account under `invite`, set up the connection, then
  close it.
- **`open`** suits a workshop on a machine that holds nothing else.
- **Who creates companies.** With `invite` and `closed`, an Owner of a
  company on the instance or its first account; an invited Viewer or Manager
  works in the company that invited them.

### Check the model keys

The proxy asks for `LLM_PROXY_INTERNAL_TOKEN` on every route but `/health`.

```bash
TOKEN=$(grep '^LLM_PROXY_INTERNAL_TOKEN=' .env | cut -d= -f2-)
proxy() { curl -s -H "X-Internal-Token: $TOKEN" "$@"; }
proxy localhost:5100/v1/providers | jq              # status per provider
proxy 'localhost:5100/v1/providers?refresh=1' | jq  # check again after a top-up
proxy localhost:5100/v1/models | jq -r '.models[] | "\(.provider) \(.id)"'
proxy localhost:5100/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model": "<a role model id>", "max_tokens": 1,
       "messages": [{"role": "user", "content": "ping"}]}' \
  | jq '{requested_model, served_model, provider, fallback_from, error, status, message}'
```

- A key works when `served_model` equals `requested_model` and there is no
  `fallback_from`. Try each model the team uses (`deepseek-v4-pro`,
  `deepseek-flash`).
- `/v1/providers` status: `ok`, `no_credit`, `invalid_key`, `rate_limited`,
  `unreachable`, `unexpected` or `not_configured`. The proxy logs the same at
  startup.
- A 429 or 5xx from one DeepSeek model moves to the other. No other provider
  is tried unless `LLM_FALLBACK_PROVIDERS` names one.

### Use the app from another device

Compose publishes every port on this computer only (`127.0.0.1`). The app
needs the frontend and the backend; the databases, Jaeger, NATS and the LLM
proxy never need to be opened for it. Sign-in needs https or `localhost`
(`Secure` cookies), so opening a port and browsing plain http by address does
not work.

**From another computer, with nothing opened.** Tunnel both ports over SSH
and open `http://localhost:5173` there:

```bash
ssh -N -L 5173:localhost:5173 -L 8000:localhost:8000 you@this-computer
```

**From any device (a phone, a headset), over https.** Serve the page and the
API on one address:

1. In `.env`: `VITE_API_SAME_ORIGIN=true` and
   `FRONTEND_ALLOWED_HOSTS=fabrique.example.com` (the name you will open), then
   `docker compose up -d frontend`.
2. On this computer, run an https proxy to `127.0.0.1:5173`: Caddy
   (`fabrique.example.com { reverse_proxy 127.0.0.1:5173 }`), `tailscale serve
   --bg 5173`, or another. The ports stay on loopback.
3. Rate limits then see the frontend container's address for everyone: set
   `TRUSTED_PROXY_IPS` ([below](#behind-a-reverse-proxy)).

**With the https proxy on another machine or in its own container.** Also set
`APP_BIND_ADDRESS=<this computer's address on that network>`: it opens 5173
and 8000 and nothing else. Leave `BIND_ADDRESS` alone, and let a firewall
admit only the proxy.

### Behind a reverse proxy

The sign-in limits, and the request budget of whoever is not signed in, key on
the client address, which behind a proxy is the proxy.

1. Find the proxy's address or subnet:
   `docker network inspect <project>_default`. Never list `0.0.0.0/0`.
2. Make the proxy append the header. nginx:
   `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`.
   Traefik: `forwardedHeaders.trustedIPs` lists only the hops in front of it.
3. Set `TRUSTED_PROXY_IPS=<address or subnet>`, then
   `docker compose up -d backend`.
4. Check: ten wrong passwords from one machine get `429`; another still
   signs in.

Running uvicorn by hand, pass `--no-proxy-headers`.

### The email migration stops on duplicates

Migration `0045` fails with `migration 0045 stopped: … (ana@example.com:
user ids 12, 31)` when two accounts differ only by case. Nothing changed.

1. Back up: `scripts/backup.sh`.
2. Inspect: `SELECT id, email, full_name FROM users WHERE id IN (12, 31)`
   and their `company_members` rows.
3. Keep one. Rename the others
   (`UPDATE users SET email = 'ana+old@example.com' WHERE id = 31`), or move
   their memberships and delete them.
4. `alembic upgrade head`.

### The SSO identity migration stops on duplicates

Migration `0050` fails with `migration 0050 stopped: … (user 7 at
https://idp.example.com: identity ids 3, 9)` when an account has two
identities at one provider. Nothing changed.

1. Back up: `scripts/backup.sh`.
2. Inspect: `SELECT id, subject, email, created_at, last_login_at FROM
   sso_identities WHERE id IN (3, 9)`.
3. Keep the most recent `last_login_at`; delete the rest
   (`DELETE FROM sso_identities WHERE id = 9`).
4. `alembic upgrade head`.

## Upgrade

1. `scripts/backup.sh`. Migrations do not roll back; the backup is the
   rollback. Once, when upgrading past issue #951, read
   [what changed in the defaults](#ports-the-proxys-token-and-passwords-issue-951) first.
2. `docker compose stop backend janitor`.
3. `git pull && docker compose build backend janitor llm-proxy frontend`.
   Once, when upgrading from an image that ran as root (before issue #842):
   the backend now runs as UID 10001 and cannot write the audit log's
   volume a root process created. Hand it over:
   `docker compose run --rm --no-deps --user 0 --entrypoint chown backend -R 10001:10001 /app/.factory`.
   Once, when upgrading past issue #950: the owner actions on La Fabrique's
   own repository are unavailable until `OPERATOR_EMAILS` in `.env` names the
   account, already registered, of whoever runs the deployment.
   Once, when upgrading past issue #955, set in `.env` before starting:
   - `GITHUB_TOKEN_REPOSITORIES`, if companies import pull requests of private
     repositories: `<company id>:<owner>/<repo>` for each one
     (`SELECT company_id, owner, repo FROM github_repo_bindings`).
   - `PROVIDER_PRIVATE_HOSTS`, if a company uses a model server on this
     computer or network: its `host:port`
     (`SELECT company_id, name, base_url FROM provider_connections`).
   Build backend and llm-proxy together: the proxy refuses a connection from
   an older backend.
4. `docker compose up -d`. With several replicas, start them together: one
   migrates while the others wait, up to 10 minutes, then start on the new
   schema. One that waited longer logs `another process has been migrating
   this database`, changes nothing and is restarted.
5. Check `GET /health/deep`, a running sprint, and the startup log for
   `is set but no longer does anything` (remove those settings).
6. Once, when upgrading from a version without `REGISTRATION_MODE` (issue
   #952): accounts, memberships and sessions are unchanged, but new accounts
   now need an invitation. Set `REGISTRATION_MODE=open` in `.env` to keep
   taking registrations from anyone. A pending invitation is accepted with
   its link; if the link was not kept, invite the address again.

Roll back: stop everything, `scripts/backup.sh restore <file> --yes`, check
out the previous release, build and start.

### What the daemon may do, set once

When the workspace daemon is from before issue #953, set on its computer what
it needs before starting it (its startup log and the New company and Sandbox
pages say what applies):

- projects outside your home folder, in a hidden folder or in La Fabrique's
  own checkout: `FABRIQUE_PROJECT_ROOTS` with every folder;
- a company or `DELIVERY_SANDBOX` in `host` mode:
  `FABRIQUE_SANDBOX_REQUIRED=host`, or move them to `container`;
- companies that list sandbox variables, or a console producer's key:
  `FABRIQUE_SANDBOX_ENV_ALLOW` with those names.

### Ports, the proxy's token and passwords (issue #951)

Defaults that changed; check each before `docker compose up -d`:

| If you... | Now | Do |
|---|---|---|
| reached the app, or any other port, from another machine | Every port is on `127.0.0.1` | [Use the app from another device](#use-the-app-from-another-device). For the databases or Jaeger, an SSH tunnel; `BIND_ADDRESS=<address>` opens them all |
| run a reverse proxy in a container or on another machine | It no longer reaches the published ports | `APP_BIND_ADDRESS`, or join it to the compose network and use `frontend:5173` and `backend:8000` |
| have `LLM_PROXY_INTERNAL_TOKEN` set | The proxy asks for it on every route but `/health` | Rebuild and restart backend and `llm-proxy` together; add the `X-Internal-Token` header to your own scripts |
| have it empty | Nothing changes; the proxy warns at start | Set it (`python -c "import secrets; print(secrets.token_urlsafe(32))"`) and restart both |
| have `POSTGRES_PASSWORD` empty | Compose stops: `set POSTGRES_PASSWORD in .env` | Set the password the volume was created with |
| never set `NEO4J_AUTH` | It comes from `NEO4J_PASSWORD`; with neither, only the Neo4j container fails, and keeps restarting | Set `NEO4J_PASSWORD`. The volume keeps the password it was created with: change it there first with `cypher-shell` (`ALTER CURRENT USER SET PASSWORD FROM '<old>' TO '<new>'`) |

### On Kubernetes

`deployment/k8s/backend.yaml` replaces one replica at a time. The first new
one migrates while the old ones keep serving (`schema: ahead` in
`/health/ready`). A release whose migration removes something the old code
reads needs the old replicas stopped first: `kubectl scale
deployment/fabrique-backend --replicas=0`, then apply.

The startup probe allows 15 minutes for the migration and the start. Before a
longer migration, raise its `failureThreshold` and
`progressDeadlineSeconds`; otherwise the pod is killed, Postgres rolls the
migration back, and it starts over.

### Stopping a backend

On SIGTERM the backend finishes open requests for up to 10 s (a live stream is
cut, and the page reconnects), stops its workers, releases their locks and
closes the bus. A task it was running is not lost: it returns to `todo` and
another replica, or this one when it starts again, takes it within a review
cycle. The model call in progress is thrown away and paid for, and while it
lasts the process stays until the grace period ends (30 s in compose, 45 s in
Kubernetes) and is then killed; by that time everything else is closed. A
migration in progress is rolled back.

## Releasing

A release is a `vX.Y.Z` tag on `main`. Only a tag publishes.

1. On a branch from `main`: `python3 scripts/release_notes.py release X.Y.Z`.
   It folds `changelog.d/` into `CHANGELOG.md` under a dated `[X.Y.Z]`.
   Commit with the deleted fragments, fix the link references by hand, read
   the section, and land it as `chore(release): X.Y.Z`.
2. Tag as a person (a tag pushed by `GITHUB_TOKEN` starts no workflow):

   ```bash
   git fetch origin main
   git tag -a vX.Y.Z -m "vX.Y.Z" origin/main
   git push origin vX.Y.Z
   ```

3. Check the `Release` and `Publish Images` runs and the GitHub Release.

`release_notes.py notes vX.Y.Z` previews the notes. Pre-releases
(`vX.Y.Z-rc.N`) are tagged straight from `main` and never move `latest`.

The tag runs `release.yml` (GitHub Release, component SBOMs, `SHA256SUMS`)
and `images.yml` (six images to `ghcr.io/<owner>/<repo>/<service>:X.Y.Z`,
`linux/amd64`, each signed with keyless cosign and with an SBOM attestation).
A new GHCR package is private until you change it.

Verify an image before deploying it, by digest when you can:

```bash
image=ghcr.io/<owner>/<repo>/backend:X.Y.Z
cosign verify "$image" \
  --certificate-identity-regexp '^https://github\.com/<owner>/<repo>/\.github/workflows/images\.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
cosign verify-attestation "$image" --type cyclonedx \
  --certificate-identity-regexp '^https://github\.com/<owner>/<repo>/\.github/workflows/images\.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  | jq -r '.payload' | base64 -d | jq '.predicate.metadata.component'

gh release download vX.Y.Z --pattern '*.cdx.json' --pattern SHA256SUMS
sha256sum -c SHA256SUMS
```

If verification fails, do not deploy the image.

For the browser sandbox, paste the `DELIVERY_BROWSER_IMAGE` and
`DELIVERY_BROWSER_IMAGES` digests the run's summary prints, never tags.

## Single sign-on

An Owner connects the identity provider at `/company/sso`
([`design/SSO.md`](archive/design/SSO.md)). The operator:

1. Sets `SSO_CALLBACK_URL` (public URL of `/v1/auth/sso/callback`),
   `SSO_FRONTEND_URL` and `FERNET_SECRET_KEY`.
2. Lists at least one Owner per company in `SSO_BREAK_GLASS_EMAILS` before
   anyone turns on **Require SSO**.

| Provider | Setup |
|---|---|
| Google Workspace | OAuth client ID, type *Web application*; *Google* preset. |
| Microsoft Entra ID | Single-tenant app, *Web* redirect URI, client secret, optional `email` claim; preset with the tenant GUID. |
| Other OIDC | *Generic* preset, https issuer; PKCE (S256) and asymmetric ID-token signatures. Private issuer: `SSO_ALLOW_PRIVATE_ISSUERS=true`. |

Then **Test connection**, enable, and sign in once as an Owner. Only then
can Require SSO be turned on.

Verify each allowed domain: publish the TXT record the page shows, press
**Check**, and leave the record in place (a daily re-check unverifies it if
gone). The backend needs outbound DNS: a domain whose checks get no definite
answer for 14 days (DNS unreachable, timeouts) is unverified too
(`lapsed_unconfirmed`), audited, and every Owner is notified. A failure on
one day changes nothing. To bring it back, fix DNS and press **Check**.

While **Require SSO** is on, an API token can be created only from a session
that signed in through SSO; any other sign-in (a break-glass password, a
Bearer login) gets 403 `sso_session_required`. Tokens created before keep
working until they expire or are revoked; the access review flags them
"Created without SSO" so an Owner confirms or revokes each.

Legacy domains (listed before DNS verification existed) keep working
unverified for `SSO_LEGACY_DOMAIN_GRACE_DAYS` (14) after the upgrade. A new
deployment has none, so the grace is off unless `SSO_LEGACY_DOMAIN_GRACE` is
set.

```
_la-fabrique-verify.acme.com.  TXT  "la-fabrique-domain-verification=<token>"
```

### Groups mapped to teams

Mapped teams change at SSO sign-in
([`design/SSO_GROUP_MAPPING.md`](archive/design/SSO_GROUP_MAPPING.md)) and,
where an Owner enabled it, at the directory group sync. If nothing
changes, read the last observation's `state` (`absent`, `malformed`,
`overage`, `skipped`). For Entra overage (over 200 groups), use app roles,
*groups assigned to the application*, or the directory sync. To remove
someone at once, use the break-glass exclusion on the team page.

### Directory group sync (Microsoft Graph, Google Directory)

Off the sign-in path, every `SSO_GROUP_SYNC_INTERVAL_MINUTES` (60)
([`design/sso-group-sync.md`](design/sso-group-sync.md)). The Owner stores a
read-only credential with `PUT /v1/companies/{id}/sso/directory-sync`
(`FERNET_SECRET_KEY` must be set). Least privilege:

| Provider | Setup |
|---|---|
| Microsoft Entra ID | A separate app registration with only the **application** permissions `User.ReadBasic.All` and `GroupMember.Read.All`, admin consent, a client secret. The mapping uses the `groups` claim with group object ids. |
| Google Workspace | A service account key (JSON). In the Admin console, domain-wide delegation for its client id with only `https://www.googleapis.com/auth/admin.directory.group.readonly`, acting as (`subject`) an admin whose role only reads groups. Mappings name group addresses. |

A person is synced once they have signed in through SSO after the upgrade
(the sign-in records their directory id). `GET …/directory-sync` shows the
state and the last runs: `failing` with a reason (`token_refused`,
`unauthorized`, `forbidden`: fix the credential or its permissions;
`throttled`: it waits on its own; `unreachable`: outbound HTTPS to the
provider's hosts), `skipped` (`claim_not_groups`, `groups_disabled`,
`no_mappings`, `connection_disabled`, `provider_mismatch`), `held`
(`removal_guard`: a run would remove over 20% of the mapped memberships;
check the directory, then `POST …/directory-sync/release-guard`) or `stale`
(no successful run for 24 hours). A failure changes no membership.

### Break-glass: the provider is down or misconfigured

1. An Owner in `SSO_BREAK_GLASS_EMAILS` signs in with a password (audited).
2. If none can, add one and restart the backend.
3. The Owner fixes the connection or turns Require SSO off. Remove the
   address again.

Last resort, not audited (note it in the incident record):
`UPDATE sso_connections SET require_sso = false WHERE company_id = <id>;`

## Personal notifications

Each person's notifications are at `/notifications`. Security notices cannot
be muted. Email copies need `SMTP_HOST`. Failed sends:
`SELECT id, retry_count FROM outbox_events WHERE event_type =
'notification_email' AND status = 'failed';`

## Approvals in Slack and Teams

Managers approve held deliveries from Slack or Teams
([`design/CHAT_APPROVALS.md`](archive/design/CHAT_APPROVALS.md)). Set
`FERNET_SECRET_KEY`, `PUBLIC_API_URL` (public https) and `CHAT_APP_URL`.
Expose only `/v1/integrations/` to the internet.

**Slack** (one app per company):

1. Bot scopes `chat:write` and `commands`. Install; copy the bot token;
   `/invite` the bot to the channel. Copy the Signing Secret.
2. On the Chat approvals page, enter workspace id, channel id, token and
   secret. Save; copy the **Request URL**.
3. Use that URL for *Interactivity* and a `/fabrique` slash command.
4. **Test connection**.

**Teams**:

1. Channel *Workflows* → "Post to a channel when a webhook request is
   received". Copy the URL (a bearer credential).
2. On the page, enter the tenant id and that URL. Save; copy the
   **Request URL**.
3. *Manage team* → *Apps* → *Create an outgoing webhook* with that URL.
   Paste its one-time security token as the signing secret.
4. **Test connection**.

Members link their account with `/fabrique link CODE` (Teams:
`@Fabrique link CODE`).

**Rotating** (Owner, on the page; an empty field keeps the value):

| Secret | New one from | Meanwhile |
|---|---|---|
| Slack signing secret | *Basic Information* → *Regenerate* | Clicks refused until saved. |
| Slack bot token | Reinstall the app | Posts retried (5 attempts). |
| Teams outgoing token | Recreate the outgoing webhook | Mentions refused until saved. |
| Teams incoming URL | Recreate the workflow | Posts retried. |

After a leak, rotate first, then read the `chat_approval_*` audit rows.

## A person forgot their password

La Fabrique sends no email, so there is no reset link: someone with a shell
on the computer that runs the backend container sets a new password. A person
who still knows the password changes it under **Account** in the app.

```bash
docker exec -it factory-backend python -m reset_password
# or, from a checkout on that computer:
python3 scripts/reset_password.py            # --container NAME for another name
```

The reset lives in the image (`backend/app/reset_password.py`); the
repository's `scripts/` folder is not copied into it, so
`scripts/reset_password.py` only runs the command above. It asks for the
email, then for the new password twice, hidden (`getpass`); it never takes the
password from an argument or the environment, so it stays out of the shell
history and `ps`. Then it:

1. applies the same rule as the app (at least `PASSWORD_MIN_LENGTH`
   characters, at most 72 bytes) and stores a bcrypt hash;
2. ends every session of that person (they sign in again everywhere);
3. writes the audit row `password_reset_by_operator`, by `operator:cli`, in
   the hash chain of each of the person's companies. The row carries the
   user id and how many sessions ended, never the password or hash.

It refuses an unknown email and an account that signs in only with single
sign-on (it has no password; use the identity provider). If the person also
failed to sign in many times, the sign-in backoff of that backend process
still applies until it runs out (at most `LOGIN_BACKOFF_MAX_SECONDS`). Give
the new password to the person by a channel other than the one the request
came on, and ask them to change it under Account.

Do not write the hash with SQL: that leaves no audit row and no revoked
sessions.

## Rotate keys

Generate keys as `CONFIGURATION.md`, Required Environment Variables, says.

| Key | Effect | How |
|---|---|---|
| `JWT_SECRET_KEY` | All sessions end. API tokens keep working. | Change, restart **all** replicas at once. At least 32 bytes (`secrets.token_urlsafe(48)`). |
| `FERNET_SECRET_KEY` | Nothing re-encrypts: stored secrets become unreadable. SSO-only companies need break-glass. | Note what each company stored, change, restart, re-enter. |
| `AUDIT_SIGNING_KEY` | Older rows report `hash_mismatch`. | Only after a leak. [Archive each chain](#archiving-the-audit-chain) with the old key first. |
| `LLM_PROXY_INTERNAL_TOKEN` | Every model call fails (403 `internal_token_required`) while values differ. | Same value on backend and llm-proxy; restart both. |
| `DEEPSEEK_API_KEY`, `QWEN_API_KEY` | None. | Change, restart `llm-proxy`. |

End every browser session without rotating:
`UPDATE session_families SET revoked_at = now(), revoked_reason = 'operator' WHERE revoked_at IS NULL;`

## MCP servers

HTTPS MCP servers on public addresses need nothing. **stdio servers are off**
until allowed (SECURITY.md §8.7):

1. Install the server in the backend image as a fixed program in a directory
   the backend cannot write (a wrapper that `exec`s it is fine). Never allow
   `npx`, `uvx`, `node`, `python` or a shell.
2. Set `MCP_STDIO_ALLOWED_COMMANDS=/opt/mcp/bin/github-server`
   (comma-separated) and restart the backend.
3. The Manager saves the server with exactly that `command` and checks
   `GET /v1/mcp/servers/{id}/tools`.

To withdraw one, remove its path and restart. Plain http needs
`MCP_HTTP_ALLOWED_HOSTS`; private addresses are always refused.

Every MCP call raises a delivery's risk tier to at least `medium` unless the
Manager lists the tool as read-only in the server's definition
(`"readOnlyTools": ["search"]`; audited as `mcp_read_only_tools_set`). A
tool's own `readOnlyHint` does not count (issue #934). Listed tools also run
side by side with other reads.

## Read `/health` and `/metrics`

| Endpoint | Meaning |
|---|---|
| `GET /health` | Liveness. `workers.state`: `running`, `stalled` (their loop has not turned for 15 s, usually a database that hangs; the API still answers), `stopped` (restart) or `elsewhere` (this process runs none). `nats.state`: `connecting`, `connected`, `disconnected` (lost, reconnecting until the broker answers) or `closed` (the server ended it for good: restart the backend), with `jetstream`, `authenticated`, `tls`. |
| `GET /health/live` | The process answers. Nothing else is asked. For a liveness probe. |
| `GET /health/ready` | 200: this backend can serve. 503 with a `reason`: `postgres_unreachable`, `postgres_timeout` or `schema_behind` (the migrations have not run). `nats` is information: without the bus agents pause and the board still works. `schema: ahead` means a newer replica migrated. For a load balancer or a readiness probe; the cause is in the log. |
| `GET /health/deep` | `down`: Postgres or LLM proxy unreachable. `degraded`: NATS, or Neo4j while enabled. Each component has a `reason`; `nats` at the top repeats `nats.state`. |
| `capabilities` in `/health/deep` | Each `on`, `off` or `degraded` with a reason. Off by configuration is not a fault. |
| `GET /metrics` | Prometheus text, per replica: scrape all and add up. |

**The janitor is `unhealthy`.** Its last cycle failed, or the next is
overdue: `docker compose logs janitor`. It tries a failed cycle again every
five minutes.

With DeepSeek alone expect `llm.embeddings: on`, `memory: on` and
`llm.failover: on, same_provider`. If embeddings are `degraded`, memory still
works on a hash vector. Fix: `docker compose build llm-proxy`, or
`EMBEDDING_PROVIDER=local-hash` if short of memory (about 400 MB per proxy
worker).

Periodic SSO re-checks, one series to alert on:
`fabrique_sso_recheck_failures_total{check, provider, reason_class}` counts
each failed scheduled domain re-check (`check="domain"`) and each failed
directory sync run (`check="directory"`), by the connection's provider and a
class that says who acts: `definite_negative` and `configuration` (an Owner
fixes the record or the connection), `transient` (DNS or the directory did
not answer: check the network and resolvers), `bad_answer` and `internal`
(read the detailed counters below and the logs). A rising
`increase(...[1h])` on any class is the alert; the detailed counters say
exactly why.

SSO domain re-checks: alert on rising
`fabrique_sso_domain_rechecks_total{reason="unavailable"}` (DNS broken), any
`fabrique_sso_domain_recheck_cycles_total{outcome="failed"}`, and
`reason="not_found"` or `"no_match"` (a domain was unverified; details in
`sso_domain_checks`). `fabrique_sso_domain_lapses_total{reason}` counts the
verified domains set unverified without an Owner asking:
`definite_negative` (the record is gone or wrong) or `lapsed_unconfirmed`
(14 days without a definite answer; check the resolvers and
`SSO_DNS_NAMESERVERS`).

Password sign-in (issue #836): `fabrique_login_failures_total{reason}`
counts refused sign-ins on `POST /v1/auth/login`, `bad_credentials` (an
unknown email and a wrong password are one reason), `locked` (the account's
backoff was running) and `rate_limited` (the per-address limit);
`fabrique_login_lockouts_total` counts the backoff locks started. Alert when
`sum(increase(fabrique_login_lockouts_total[15m]))` exceeds 10 (many
accounts locked at once: password spraying or credential stuffing), or when
`sum(increase(fabrique_login_failures_total{reason="bad_credentials"}[15m]))`
exceeds 5 times its usual value for the hour. Each lock logs one `WARNING`
line `security_event=login_backoff_locked account=... client=...` (a user
id, or `email-sha256:` and 12 hex digits for an address without an account)
and, for an existing account, a `login_backoff_locked` row in each of its
companies' audit chains. Block the client addresses at the proxy; the
accounts unlock on their own.

Directory group sync: alert on `fabrique_sso_group_sync_stale_connections`
above 0, on rising `fabrique_sso_group_sync_runs_total{outcome="failed"}`
(the `reason` label names why), on `outcome="held"` (an Owner must look),
and on `fabrique_sso_group_sync_cycles_total{outcome="failed"}`.
`fabrique_sso_group_sync_requests_total{outcome="throttled"}` shows the
provider throttling; `fabrique_sso_group_sync_memberships_total{action}`
counts what the sync changed. Which company is in the runs and the audit
chain, never in a label.

## Run La Fabrique on itself

`scripts/self_host/self_host.py` builds a "La Fabrique" company on a snapshot
of this repository ([`scripts/self_host/README.md`](../scripts/self_host/README.md)).
After a container-mode run (the owner action `self_host_container_run`, or
`--container-mode`), record it with `scripts/self_host/run_record.py record`
and commit the file under `scripts/self_host/runs/` (README, The run's
record): its ids and sandbox are re-read through the API, never copied from
the run's report.

### Run a self-improvement cycle

`scripts/rsi/cycle.py` measures a pull request against `main`. It never
merges ([`scripts/rsi/README.md`](../scripts/rsi/README.md)).

1. Save `GET /v1/findings?company_id=<id>` to `findings.json`.
2. `git fetch origin pull/<n>/head`, export `GITHUB_TOKEN` and the bench
   settings, and dry-run:

   ```bash
   python3 scripts/rsi/cycle.py run --dry-run --pr <n> --repository <owner>/<repo> \
     --spec scripts/self_host/specs/<name>-specification.json --findings findings.json \
     --cycle-id cycle-<n>-<name> --work /tmp/rsi/cycle-<n> --out /tmp/rsi/cycle-<n>.json \
     --python "$(cd backend && poetry env info -p)/bin/python" \
     --grading-image fabrique-grading:backend
   ```

3. Run without `--dry-run` (hours). Exit: 0 keep, 1 revert, 2 unmeasured,
   3 refused.
4. Keep: merge pinned to `candidate_sha`, then
   `python3 scripts/rsi/cycle.py record --record /tmp/rsi/cycle-<n>.json
   --merged-sha <merge commit> --out rsi/cycles/<cycle id>.json` and land
   that file. Otherwise close the pull request.
5. `python3 scripts/rsi/cycle.py verify --record /tmp/rsi/cycle-<n>.json`.

### Grading in the sandbox

Grading runs in the daemon's container sandbox. The host needs Docker or
Podman (`docker info`; not `bwrap`), room for 2 CPUs and 2 GB per grade,
`vscode-daemon/sandbox.py` from the same checkout, and a local grading image:

```bash
docker compose build backend
printf 'FROM %s\nRUN pip install --no-cache-dir "pytest>=8.1.1,<10"\n' \
  "$(docker compose images -q backend | head -1)" | docker build -t fabrique-grading:backend -
export FABRIQUE_GRADING_IMAGE=fabrique-grading:backend   # the bench: BENCH_GRADING_IMAGE
```

Without these the result is `unmeasured`.

## Documentation export (DOCX and PDF)

### Stopping the workspace daemon

On SIGTERM, SIGINT (Ctrl-C) or SIGHUP the daemon kills the commands it runs and
removes their containers, tells whoever asked that it is stopping (no exit
code: the run reads as unverified), reports the queued delivery it was
writing, and leaves the bus. This takes well under a second when nothing else
is in flight; a file or git request in progress is let finish, and its reply
is waited for up to 30 s. Deliveries still in the queue wait for the next
daemon. A second signal does not wait for the replies. If the log says
`The runtime did not remove container <name>`, remove it with `docker rm -f
<name>`. SIGKILL cannot be handled: after one, look for leftovers with
`docker ps --filter name=fabrique-`.

PDF needs `libpango-1.0-0`, `libpangoft2-1.0-0` and `fonts-dejavu-core`
(about +100 MB in the image, estimated). Outside the image the PDF route
answers 503 until you install them and restart.

## When something is wrong

**The daemon is absent.** `GET /v1/workspace/status` says `absent` or
`unknown`. Run `./scripts/start-daemon.sh` on the projects' computer.
Deliveries wait in JetStream; nothing to replay. Other fields
([`PROTOCOL.md`](../vscode-daemon/protocol/PROTOCOL.md)):

- `liveness: offline`: no heartbeat for 90 s. Start the daemon.
- `state: incompatible`: `reason` says which side to update.

**A sprint is stuck.** In order:

1. `planned`: `POST /v1/sprints/{id}/start`. `paused`: read `pause_reason`,
   then `POST /v1/sprints/{id}/resume`.
2. `GET /v1/inbox`: tasks waiting for a person.
3. `todo` tasks never start: `POST /v1/sprints/{id}/dispatch`; check
   `/health` says `connected` and the log says
   `Task Worker consuming task.assign`.
4. `in_progress` tasks of a crashed replica return to `todo` within 30 s.
5. A task blocked with "The platform failed 3 times in a row on this task's
   review" (or retry, or dispatch): the review cycle raised on it, not the
   delivery. The backend's log has the traceback (`grep 'Review cycle:'`).
   Fix the cause, then send the task back to work.

**A background worker keeps restarting.** The log says `Background worker
'<name>' ended unexpectedly`, with the error, at most every five minutes. The
rest of the backend goes on; fix the error it names.

**A provider is out of credit.** The sprint pauses, naming the provider. Add
credit or change the role's model, re-check with
[Check the model keys](#check-the-model-keys), then resume.

**The nightly real-model bench spends too much (the kill switch).** Set the
repository variable `BENCH_REAL_MODELS` to anything but `true`, or disable
the Bench workflow. Each run stops at `BENCH_TOKEN_BUDGET` (300000).

**A revert pull request opened.** The nightly `watch` job found a merged
self-improvement cycle regressed. Nothing merges it automatically. Read the
numbers, then merge it, or close it and record a finding.

**The runners stop taking jobs, or their disk fills up.**

```bash
df -h /
gh run list --status in_progress     # wait until empty, or cancel
systemctl --user restart 'actions-runner-lafabrique*'
```

Never prune the named volumes `la-fabrique_*`.

### Outbox messages that failed

An outbox row that could not be delivered six times is `failed` and is never
tried again on its own. An outage of NATS does not count as a try. To see
them:

```sql
SELECT id, event_type, payload->>'subject' AS subject, aggregate_id,
       retry_count, created_at
FROM outbox_events WHERE status = 'failed' ORDER BY created_at;
```

`POST /v1/admin/outbox-events/{id}/replay` (a support admin) sends one again.
Decide by its subject, and never replay them all:

- `task.assign`: nothing to do. The review cycle queues every task that is
  still `todo` and can start. A replayed one is harmless: only a `todo` task
  is claimed, and only once.
- `workspace.generate`: the opening conversation of a sprint. **Do not replay
  an old one**: with `AGENT_GRAPH_ENABLED=true` it starts that conversation
  now, with the backlog of then, and spends model turns. The sprint's tasks
  never waited for it.
- `company.owner_notice`: a live event only. The Owners' notification was
  written with the change itself.
- Any other `event_type` (a webhook, a chat message, an email): fix the
  receiver, then replay the ones still worth telling.

**Upgrading from a release where every `nats_publish` row failed (issue
#959).** Until then no such row could be sent, so expect one `failed` row per
task assignment and per sprint started. They are kept as they are, on purpose:
the upgrade sends none of them. Rows created in the last minutes before it
are still `pending` and do go out. The failed ones may stay; retention only
deletes delivered rows.

### From an error id to the log line

A 500 returns an `error_id`. Search every replica:

```bash
docker compose logs backend --since 24h | grep 'error_id=<id>'
```

### CI failures on the shared runners

| Symptom | Action |
|---|---|
| Port in use in e2e | `docker ps`, remove the leftover container, rerun. |
| Image missing right after a green build | Another job removed a fixed tag; tag with the run id. |
| A timing test fails | Rerun; failing twice on a quiet machine is real. |
| `exit code 137`, `Killed` | OOM: `dmesg -T \| grep -i 'out of memory'`; see [Runner capacity](#runner-capacity). |
| Job stuck with no log lines | Cancel, then restart the runners (above). |
| `auth.docker.io` answers `401 incorrect username or password` or `429 too many failed login attempts` | The runner's stored Docker Hub login is rejected. The image builds and e2e run `scripts/docker_anonymous_pulls.sh` first, so they pull public images without it; its log lists the registries the runner's config names. A job that still fails this way needs that step. |

## Landing locally

Changes reach `main` through `scripts/land.sh`; GitHub is a mirror
([`design/LOCAL_LANDING.md`](archive/design/LOCAL_LANDING.md)).

```bash
scripts/land.sh my-branch            # merge, check, fast-forward local main, record
scripts/land.sh my-branch --push     # the same, then mirror main and the notes
scripts/land.sh --push               # mirror main and refs/notes/verification only
scripts/land.sh --verify <sha>       # re-run the checks on <sha>, compare with its record
```

It merges `main` and the branch in `<checkout>.land-worktree` (never a
rebase), runs `scripts/check.sh full`, then writes a record under
`refs/notes/verification` and fast-forwards `main`. The record is an
unsigned claim by that machine. A change to a protected path needs
`LAND_OWNER=1` (a guard, not a security boundary).

Exit: 0 done; 1 checks failed or conflict (`main` untouched); 2 usage;
3 refused (protected path, diverged, nothing to land); 4 lock held.

When it goes wrong:

- Lock held, nothing running: check `.git/fabrique/land.lock/owner`, then
  remove the folder.
- Diverged: merge `origin/main` into local `main` by hand (never force),
  then land again.
- Push refused: fetch, `git notes --ref=verification merge`, push again.

## Protected paths

`.github/workflows/protected-paths.yml` fails a pull request that touches a
path in `backend/app/services/contracts/protected_paths.py` unless a code
owner approved the head. It gates nothing until the owner makes
`protected-paths` a required check and turns on "Require review from Code
Owners" for `main`.

## Third-party CLIs on the daemon's computer

A terminal CLI works on tasks only as a console producer a Manager chose
(SECURITY.md §7.4). `GET /v1/companies/{id}/console_producers` answers
`{"producers": {}}` when none is set. Remove the old
`CONSOLE_ASSISTANT*`, `COPILOT_CLI_*` and `CLAUDE_CLI_*` settings from
`.env`.

## Forge policy

A company's git reaches an outside forge only as its policy allows: `none`,
`fetch` or `publish` ([`contexts/release.md`](contexts/release.md)).

- Lower it: `PUT /v1/companies/{id}/forge_policy` with
  `{"forge_policy": "none"}`, or *Local only* in Settings → Forge policy.
- Air-gapped: `FORGE_POLICY_MAX=none` on the backend and every daemon.
- Upgrade the daemons with the backend so both enforce it.

### Bring a local copy up to date

`POST /v1/companies/{id}/git/sync_base` only fast-forwards. If it refuses:

| Outcome | Action |
|---|---|
| `dirty` | Commit or stash in the checkout. |
| `operation_in_progress` | `git rebase --abort` or `git merge --abort`. |
| `diverged` | Decide by hand. |
| `remote_unreachable` | Run `git fetch` there to see why. |
| `forge_disabled` | The policy is `none`. |

## Run window

A company can start deferrable work only in chosen hours
([`contexts/loop.md`](contexts/loop.md)):

```http
PUT /v1/companies/{id}/run_window
{"run_window": {"timezone": "America/Montevideo", "preset": "provider_off_peak:deepseek"}}
```

`null` turns it off. To skip it, a Manager ticks *Urgent* on the board. When
a new year's Chinese holidays are published, add `<year>.json` to
`backend/app/services/platform/holiday_calendars/cn/`.

## Runner capacity

Every workflow runs on GitHub-hosted runners (`ubuntu-latest`; the browser
image's arm64 probe on `ubuntu-24.04-arm`). The self-hosted runners were
retired on 2026-12-07; the repository is public, so standard hosted runners
carry no minute charge. The repository variables `E2E_RUNS_ON` and
`SECURITY_RUNS_ON` are no longer read and can be deleted.

- **Which jobs run**: `.github/workflows/changes.yml`.
- **Backend test workers**: `gh variable set BACKEND_TEST_WORKERS --body 2`
  (default 4).
- **e2e memory caps**: `E2E_POSTGRES_MEMORY`, `E2E_NATS_MEMORY`.

## Backups

```bash
scripts/backup.sh                                                     # back up
scripts/backup.sh restore backups/postgres-factory-<time>.dump --yes  # restore
```

- Writes a Postgres dump with a `.sha256` (and a Neo4j export while
  enabled) to `backups/`, keeping `BACKUP_KEEP_DAYS` (14).
- Backups hold every company's data and credentials. Keep them outside the
  checkout and copy them to another machine.
- Run it daily:
  `17 3 * * * cd /srv/la-fabrique && scripts/backup.sh >>backups/backup.log 2>&1`

**Restore.**

1. `docker compose stop backend janitor`.
2. Run the restore. It restores into a new database, then swaps it in; the
   old one is kept as `<db>_pre_restore_<time>`. A failed restore changes
   nothing.
3. Start the backend; it migrates to head.
4. Drop `<db>_pre_restore_<time>` once checked.

Always restore the whole database, never single tables.

## Retention

The janitor applies these daily. `0` keeps everything.

| Setting | Default | Deletes |
|---|---|---|
| `RETENTION_OUTBOX_DAYS` | 7 | delivered outbox events |
| `RETENTION_AGENT_RUNS_DAYS` | 0 | superseded run versions nothing points at |
| `RETENTION_KPI_TURNS_DAYS` | 0 | KPI rows outside a hash chain |
| `RETENTION_NOTIFICATIONS_DAYS` | 90 | notifications |

Results stored for an `Idempotency-Key` are deleted after one day; there is no
setting for it.

There is no audit or task-event retention: each row is a link of a hash
chain.

### Archiving the audit chain

Archive a company's whole chain, never part of it:

1. Back up.
2. `\copy (SELECT * FROM audit_log WHERE company_id = <id> ORDER BY chain_seq) TO 'audit-<id>.csv' CSV HEADER`
3. Keep with it the `GET /v1/audit/chain` answer, each
   `GET /v1/audit/anchors/{id}/export`, and the `AUDIT_SIGNING_KEY` used.
4. Store it read-only. The live rows stay.

To let the archived rows leave the table (issue #872,
[`design/AUDIT_ANCHORS.md`](archive/design/AUDIT_ANCHORS.md#chain-checkpoints)):

1. An Owner makes a checkpoint from a verified anchor at `/company/audit-anchors`
   (or `POST /v1/audit/checkpoints` with `anchor_id`). The backend refuses
   unless the chain is intact, the anchor's proof verifies with a key the
   factory does not hold (never a webhook claim) and the quorum covers it.
2. Archive as above, through the checkpoint's number `<seq>` at least, and
   keep its anchor's export with the archive.
3. Delete the archived rows nothing references (a referenced row stays and is
   checked on its own):

   ```sql
   DO $$ DECLARE r record; BEGIN
     FOR r IN SELECT id FROM audit_log WHERE company_id = <id> AND chain_seq <= <seq> LOOP
       BEGIN DELETE FROM audit_log WHERE id = r.id;
       EXCEPTION WHEN foreign_key_violation THEN NULL; END;
     END LOOP; END $$;
   ```

4. `GET /v1/audit/chain` should read `intact` with `archived_through` = `<seq>`
   and the checkpoint `verified`. `checkpoint_unverified` is an incident
   (SECURITY.md §9).

### Anchoring the audit chain outside

An Owner turns on anchors at `/company/audit-anchors`
([`design/AUDIT_ANCHORS.md`](archive/design/AUDIT_ANCHORS.md)).
`GET /v1/audit/anchors` should read `covered`. `undelivered`: fix the webhook
or authority URL, then `POST /v1/audit/anchors`. `anchor_mismatch` is an
incident (SECURITY.md §9).

The coverage monitor sends the Owners an `audit_anchors_uncovered` notice
(and the webhook an `audit_anchor_coverage` event, when anchors go there)
when the status leaves `covered`: an anchor no longer matches, or rows have
stayed uncovered past the cadence and 15 minutes. A `git_tag` anchor that is
`undelivered` with `not_configured` needs, on the daemon's computer, `git
config --global fabrique.auditSigningKey <SSH key>` and that key's public half
registered by an Owner; `signing_failed` with `needs_interaction` needs the
key in the ssh agent. Push the tags from the customer's side (`git push origin
'refs/tags/fabrique/audit/*'`): the daemon never pushes them.

## How many workers may run

Several backend replicas may share one Postgres and NATS, with the same
`.env` and `NATS_NAMESPACE`. Locks make it safe
(`services/loop/replicas.py`). The compose file's fixed container name means
`--scale backend=2` does not work: add a service or a host.

- Set Postgres `tcp_keepalives_idle` (e.g. 60) so a vanished host's tasks
  are released.
- Size `max_connections` for `replicas × (25 + 3)`: up to 25 pooled
  connections (`backend/app/database.py`), 3 for the integration locks.

### When the database is slow or does not answer

A process serves at most 15 requests with the database at once
(`backend/app/request_database.py`). `/health`, `/health/live` and
`/health/ready` use none of that and keep answering.

| What a person or a log sees | Meaning |
|---|---|
| 503 `database_busy`, "No database slot in 10 s" | 15 requests held the database for 10 s: slow queries, or long requests (a plan, an integration) at once |
| 503 `database_unavailable`, "Database unavailable on …" | The driver's reason follows: a statement over 30 s (with the locks it waited for), no connection, or a connection cut |
| "Postgres said nothing for 35 s: connection cut" | The server is up in the network and silent: stopped, frozen, or packets lost |

One wait for the database ends within 35 s, and a new connection is given up
after 10 s, so a request against a stopped Postgres ends in about 45 s. A
request that waits for a model or the daemon is not cut.

### Run the workers in their own process

By default one process serves the API and runs the agents, the outbox and the
schedules. To give the workers a container of their own, set both lines in
`.env` and run `docker compose up -d`:

```bash
BACKEND_ROLES=api
COMPOSE_PROFILES=workers
```

- Check: `curl -s localhost:8000/health` says `"workers": {"state":
  "elsewhere"}`, and `docker compose ps backend-worker` is healthy. With only
  the first line, no agent runs. With only the second, both processes run
  workers, which is safe.
- The worker's `/health`, `/health/live`, `/health/ready` and `/metrics` are on
  port 8001 inside the compose network. Watch
  `fabrique_worker_loop_lag_seconds` and
  `fabrique_outbox_last_round_timestamp_seconds`. `fabrique_agent_runs_*` and
  other counters of the agents' work are counted there.
- The backend migrates the schema; the worker waits for it.
- To go back, remove both lines, then `docker compose --profile workers rm -sf backend-worker`
  and `docker compose up -d`.
- On Kubernetes, `deployment/k8s/backend.yaml` runs both roles in each
  replica. For a second Deployment copy it with the command
  `uvicorn app.worker:app --host 0.0.0.0 --port 8001 --no-proxy-headers`,
  its probes on that port, labels the Service does not select, and
  `BACKEND_ROLES: api` on the first one.

## Neo4j

Optional and on by default. The backend does not wait for it. The compose
image is Enterprise under an evaluation licence: in production license it,
use Community, or turn it off:

```bash
NEO4J_ENABLED=false docker compose up -d --scale neo4j=0
```

Memory then runs on pgvector alone. Nothing is backfilled later.

With it on, `NEO4J_PASSWORD` is required: without it the container stops and
`docker compose logs neo4j` says so. The rest of the stack is not affected.

## Securing the bus

Anything that can publish on NATS can make the daemon run commands
(SECURITY.md §8.6).

1. In `.env`, set `NATS_BACKEND_PASSWORD` and `NATS_DAEMON_PASSWORD`
   (`python -c "import secrets; print(secrets.token_urlsafe(32))"`), then
   `docker compose up -d`. Start the daemon with
   `NATS_DAEMON_PASSWORD=... ./scripts/start-daemon.sh`.
2. Check: `curl -s localhost:8000/health` shows `"authenticated": true`.
3. After changing NATS subjects, run `python3 scripts/nats_config.py` and
   commit `nats/nats-server.conf`.
4. TLS, on the broker's machine:

   ```bash
   mkdir -p nats/certs && cd nats/certs
   openssl req -x509 -newkey rsa:4096 -sha256 -days 825 -nodes \
     -keyout ca.key -out ca.crt -subj "/CN=Fabrique NATS CA"
   openssl req -newkey rsa:4096 -nodes -keyout server.key -out server.csr -subj "/CN=nats"
   printf 'subjectAltName=DNS:nats,DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' > server.ext
   openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
     -days 825 -sha256 -extfile server.ext -out server.crt
   ```

   Keep `ca.key` offline. Set `NATS_TLS=true`, run
   `docker compose up -d nats`, and start the daemon with
   `NATS_TLS=true NATS_TLS_CA=/path/to/ca.crt`. `/health` shows `"tls": true`.
5. Client certificates (optional): sign with `extendedKeyUsage=clientAuth`,
   set `NATS_TLS_VERIFY=true`, and name the files with `NATS_TLS_CERT` /
   `NATS_TLS_KEY` (daemon) or `NATS_BACKEND_TLS_*` (backend).
6. Rotate a password: change it and restart broker, backend and daemon
   together.
