# Directory group sync, off the sign-in path: design and threat model

> **Status: built, 2026-12-01, for the owner's review.** Issue #716, owner
> decision 3 of #703 (`docs/archive/design/SSO_GROUP_MAPPING.md`, R2, R17,
> R21, G4, G5, G13). Builds on SCIM (#717, [`scim.md`](scim.md)). SDL
> practice 3; boundaries from the threat-model skill
> ([`reference.md`](../../.claude/skills/threat-model/reference.md)). A claim,
> like every design document here: a person reviews it.

## What is built

The group mapping of #703 reads groups from the ID token at sign-in. Entra
leaves the `groups` claim out past 200 groups (the overage, G4), and Google's
ID token carries no groups at all (G5), so in both cases the mapping cannot
apply. This adds a background sync that reads each mapped connection's
groups from the directory itself and applies the same mapping:

1. **Credential** (`services/platform/sso_directory.py`, route
   `PUT /v1/companies/{id}/sso/directory-sync`). An Owner stores, per
   connection, a credential that can only read groups and memberships:
   - *Entra*: an app registration's client id and secret, granted the
     application permissions `User.ReadBasic.All` and `GroupMember.Read.All`
     (the least-privileged pair Microsoft's documentation names for
     `getMemberGroups` on a user), with the token asked at the connection's
     own tenant;
   - *Google*: a service account key (the JSON file Google issues, or its
     PEM key with the account's address), asking only
     `admin.directory.group.readonly`, with an optional admin address to act
     as (domain-wide delegation, the scope limited to that one in the Admin
     console).
   The secret is Fernet-encrypted, refused without `FERNET_SECRET_KEY`, and
   never returned; the API says only whether one is set. Saving, removing
   and releasing the guard are audited with field names, never values.
2. **Adapter** (`services/platform/directory_client.py`, a new entry in
   `http_adapters`). Four operations at fixed hosts: the Entra token
   (`login.microsoftonline.com/{tenant}`), `getMemberGroups`
   (`graph.microsoft.com`), the Google token (`oauth2.googleapis.com`) and
   `groups.list` (`admin.googleapis.com`). It never takes a URL from data or
   from an answer (Google pages by `pageToken`, never a link), never follows
   a redirect, caps an answer at 4 MiB, and raises named errors.
3. **Sync** (`services/platform/sso_directory_reader.py`,
   `sso_directory_sync.py`). One replica at a time (lock
   `sso-directory-sync`), every `SSO_GROUP_SYNC_INTERVAL_MINUTES` (60) per
   connection, up to 2000 people per run (a cursor walks the rest), paced at
   `SSO_GROUP_SYNC_REQUESTS_PER_MINUTE` (120). A run reads everyone first
   and applies nothing until every read succeeded; then each person is
   applied in a short transaction of their own, under the same
   `sso-groups` lock as their sign-in, through the same `evaluate` and the
   same records as the sign-in, with the sync as the actor
   (`sso-directory-sync:<connection_id>`).
4. **Who.** The directory is asked by the person's immutable id, observed
   at their sign-in: Entra's `oid` (only when the token's `tid` is the
   connection's tenant), Google's `sub` (the Directory API's user id).
   `sso_identities.directory_id` holds it. A person who has not signed in
   since is not synced; nothing is matched by email.

## Decisions

- *Never on the sign-in path* (R2). The sign-in only records the `oid` it
  already validated; it makes no request and reads no sync state, so a
  directory outage or throttling cannot stop a sign-in. The sync waits for
  the person's sign-in lock only for one person's short transaction, and a
  sign-in waits for it no longer.
- *A failure changes nothing.* Any refused, throttled, unreachable or
  malformed answer during the read phase ends the run before anything is
  applied, records the run with a named reason, counts it in `/metrics`,
  and backs off. Only the per-person `404` is not a failure: that person is
  `absent`, which changes nothing for them (R7).
- *Same rules, same records.* `sso_groups.evaluate` decides (cap, SSO-managed
  teams of the company only, exclusions, manual exceptions, absent versus
  empty). Each change opens or closes a period with the observation id and
  the sync as `by`, and writes the `sso_group_sync` audit row, as a sign-in
  does. The observation has `source = directory_sync` (reserved by #703).
- *What is stored* (decision 4). Only the mapped values seen, the count and
  the backend's sha256 of the full, lower-cased, de-duplicated list. The
  rest is dropped as each answer is read, before it is held for the run.
  A reading that repeats the person's last directory observation (nothing
  to change, the same state, hash, matched values and skips) is not written
  or audited again; the run row counts it. An exclusion or an overage is
  recorded when it starts, not every hour.
- *Entra needs the `groups` claim.* `getMemberGroups` returns group object
  ids; the mapping must be of group ids (lower-cased GUIDs). With the
  `roles` claim (app roles), the sync is refused on save and skipped at run
  time (`claim_not_groups`), since every value would fail to match and
  empty every mapped team. App roles have no overage; the sign-in suffices.
- *Google's values are group addresses*, lower-cased and checked as an
  address on save; Google mappings are accepted once the sync is enabled
  (R17). Google's `groups.list` with `userKey` returns direct memberships;
  nested groups are not expanded.
- *Overage at the directory too.* `getMemberGroups` answers at most 11,000
  ids and refuses beyond (`Directory_ResultSizeLimitExceeded`); Google is
  paged up to 50 pages of 200. Beyond either, the state is `overage`, which
  changes nothing.
- *Removal guard.* A run that would remove more than 20% of the current
  memberships in the connection's mapped teams (and at least 3) applies
  nothing, records `held: removal_guard`, audits it and counts it. An Owner
  releases it once (`POST …/directory-sync/release-guard`, audited), and the
  next run applies what it then finds. A credential that quietly sees no
  groups (a delegation that lost its scope) would otherwise empty every
  team, which is G3 again.
- *Stale reads.* A person whose newer observation (a sign-in or a later
  read) was applied after this run read the directory is skipped
  (`stale_read`), so an old read never overwrites a newer one.
- *Throttling.* Requests are paced per connection. A `429` (or `503` with
  `Retry-After`) is waited out and retried twice when `Retry-After` is at
  most 10 s; otherwise the run ends `throttled` and the connection waits
  `max(Retry-After, backoff)`, where the backoff doubles from 5 minutes to
  6 hours with jitter. The access token lives in memory for one run.
- *Stale cache.* No group list is cached; each run reads afresh. A
  connection with no successful run for 24 hours (or three intervals) is
  reported `stale` on the Owner's page and counted in the gauge
  `fabrique_sso_group_sync_stale_connections`; memberships stay as last
  applied (fail static, as R7), never emptied.
- *R20 reads every source.* Removing a pair removes the people whose latest
  applied observation, of any source, matched only that pair.

**Not in this slice:** a settings panel in the frontend (the Owner uses the
API, as for SCIM), certificate credentials for Entra, sovereign clouds, and
Google nested groups.

## Assets

- The role boundary of a company: SSO-managed teams (capped at Manager).
- The directory credential: whoever holds it reads every group membership
  of the company's directory.
- Isolation between companies, and between directories (tenants).
- Availability of sign-in.
- The audit chain and the membership history.

## Data flow and trust boundaries

```
scheduler (one replica) ─> sso_directory_sync ─> sso_directory_reader
   └─ directory_client ──B8 (HTTPS, OAuth 2.0 client credentials / JWT bearer)──>
        login.microsoftonline.com/{tenant} · graph.microsoft.com
        oauth2.googleapis.com · admin.googleapis.com
   <── group ids / addresses (untrusted, bounded)
   ─> Postgres: observations, team_members, periods, audit rows, run rows
Owner's browser ──B1 (session)──> /v1/companies/{id}/sso/directory-sync
```

B8 already covers the company's identity provider. This is a third flow
across it (after sign-in and SCIM): the backend calls the provider's
directory API with the connection's own credential. The hosts are fixed in
code, never chosen by a company, so no SSRF path opens.

## Threats

| ID | Boundary | STRIDE | Threat | L | I | Severity | Mitigation |
|---|---|---|---|---|---|---|---|
| Y1 | B8 | I, E | **Token scope**: the stored credential can do more than read groups (`Directory.Read.All`, a Google admin with full rights), so a leak exposes or changes the directory | M | H | High | New: the only scope asked is fixed in code (`https://graph.microsoft.com/.default` against an app whose least-privileged grant, `User.ReadBasic.All` + `GroupMember.Read.All`, the API's `setup` and the runbook name; `admin.directory.group.readonly` for Google); only read operations exist in the adapter; the secret is encrypted, never returned, refused without a key. Residual: what the Owner granted at the provider is theirs to keep minimal |
| Y2 | B8 | S, T | **Tenant confusion**: the token is asked at `common` or another tenant, or the person is looked up in another directory, so another tenant's groups reach this company | M | H | High | New: the Entra token is asked at the connection's tenant GUID only (validated, never `common`); the `oid` is recorded only when the validated token's `tid` equals that tenant; Google is asked by the person's own `sub`. A directory that does not know the person answers 404, which changes nothing. Tests: `tid` mismatch records no id, the tenant in the token URL |
| Y3 | B8 | E | Another company's people or teams are changed | L | H | High | Existing control reused: `evaluate` writes only SSO-managed teams of `conn.company_id`; the run reads only members of that company with an identity on that connection. Test |
| Y4 | B8 | D | **Throttling**: a flood of requests gets the provider's app throttled for every company, or a throttled tenant stalls the others | M | M | Medium | New: pacing per connection, `Retry-After` honoured, backoff doubling to 6 h with jitter, short in-run retry only; a throttled run ends and the next connection proceeds. Tests |
| Y5 | B8 | D | **A failure or a blind credential empties teams**: a partial read, a 5xx, or a credential that sees no groups removes everyone | M | H | High | New: nothing is applied until every read succeeded; `404` is `absent`; only a successful, empty answer is `empty`; the removal guard holds any run removing over 20% (Okta's import safeguards, below). Tests |
| Y6 | B8 | T | **A stale cache or an old read** overwrites a newer state, or new pairs apply from stored lists | M | M | Medium | New: no list is stored or cached (R21 holds); a read older than the person's latest applied observation is skipped (`stale_read`); the access token lives one run. Stale connections are reported and counted |
| Y7 | B1 | E | A Manager, Viewer or API token stores a credential, enables the sync or releases the guard | L | H | High | Existing pattern: a signed-in human Owner only, API tokens refused, declared in `authorization.json`. Tests |
| Y8 | B1 | I | The credential leaks through the API, a log, an error or the audit row | L | H | Medium | New: write-only, `has_secret` only; adapter errors carry a status and a fixed reason, never a body or a token; the audit row names the fields changed. Test: the value appears in no answer or audit row |
| Y9 | B8 | D | A huge or odd answer exhausts the run | L | M | Low | New: 4 MiB cap per answer, 11,000 ids or 50 pages at most, values checked (GUIDs, addresses ≤ 256 characters); anything else is `malformed`, which changes nothing. Tests |
| Y10 | — | R | A team change by the sync leaves no record of why | M | M | Medium | Existing records reused: observation, period `by` and observation id, `sso_group_sync` audit row; new: one run row per run with its outcome, reason and counts, and audit rows for held runs and for failing and recovering |
| Y11 | B1 | D | The sync blocks or slows sign-in | L | H | Medium | New: no call or read on the sign-in path; per-person transactions under the existing `sso-groups` lock, held only while one person is written. Test: a sign-in with the directory unreachable completes |
| Y12 | B8 | S | A key file names its own token endpoint (`token_uri`) and the backend sends the signed assertion there | L | M | Low | New: hosts fixed in code; `token_uri` and every other field but the account address, key id and key are ignored |
| Y13 | — | — | Does a model decide anything? | — | — | — | No: data and pure functions (POSITIONING rule 5) |

Assume breach. If the directory credential leaks, its holder reads the
company's group memberships, as the scope allows, and nothing else; they
cannot change memberships here, since the sync's writes need the platform's
database. If the directory is compromised, the attacker reaches what the
sign-in claim already reaches (#703's assume-breach paragraph), no more.

## Tests that prove the mitigations

`backend/tests/test_sso_directory_client.py` (the adapter: fixed hosts, the
forms and the signed assertion, throttling, refusals, sizes, redirects),
`test_sso_directory_sync.py` (adds and removes with the sync as actor, data
minimisation, the run's records, other companies untouched, stale reads,
the sign-in records the `oid` and calls nothing),
`test_sso_directory_safety.py` (a failure changes nothing and is counted,
throttling and backoff, the removal guard and its release, `claim_not_groups`,
overage, stale connections) and `test_sso_directory_admin.py` (Owner only,
API tokens refused, the secret never returned, providers and claims refused,
Google mappings once enabled, encryption required).

## Residual risks

- A person who has not signed in since the upgrade has no directory id and
  is not synced until they do. Matching by email would be guessing.
- Google nested groups are not expanded (`groups.list` returns direct
  memberships); Cloud Identity's transitive search needs a wider scope.
- The removal guard can hold a legitimate reorganisation until an Owner
  releases it.
- Fail static: an answer the adapter cannot read for one person (a 400, a
  5xx without `Retry-After`) fails the whole run, so nobody's groups move
  until it is fixed; the run names the reason and the connection turns
  `failing`, then `stale`.
- Sovereign clouds (Microsoft's US Government and China clouds) are not
  supported: the hosts are the global ones.
- The rate is per connection and per replica's cycle; a provider-wide quota
  shared by many companies on one app is the provider's to enforce.

## Decisions (2026-12-07)

The three questions this document left open, decided under issue #684
(`docs/archive/design/SSO.md`, decision 8). None changes code in that issue.

- **The removal guard stays fixed** (`GUARD_RATIO` 20%, at least
  `GUARD_MIN` removals), not an Owner setting. The guard protects the
  company from a wrong answer of its own directory; the Owner who would
  lower it is the one who releases a held run, so a setting adds no second
  look, only a way to switch the look off. A held run already costs one
  Owner action. (NIST SP 800-53 Rev. 5 AC-2(4) and SI-10: automated
  account changes checked for plausibility before they apply; Okta's
  safeguard default, as above.)
- **Certificate credentials for Entra: yes, as the next slice** of the
  sync, accepted beside client secrets, which stay supported. A
  certificate (`private_key_jwt`, RFC 7523 §2.2) proves possession without
  sending a shared secret, as Microsoft recommends for applications. Not
  built yet: no customer has asked, and the secret path is encrypted at
  rest and never returned. (OWASP ASVS 5.0 V13.3, service credentials;
  RFC 7523.)
- **App roles are not read.** `appRoleAssignments` needs
  `Application.Read.All`, a tenant-wide read beyond the group read the
  sync needs, and app roles would map to company roles, which no provider
  sets here (T5 of `SSO.md`). Groups mapped to SSO-managed teams cover the
  need. (NIST SP 800-53 Rev. 5 AC-6, least privilege; OWASP ASVS 5.0 V8.)

## What was taken, and from where

- From Microsoft's documentation (behaviour, not code): `getMemberGroups`
  (transitive, at most 11,000 ids, `Directory_ResultSizeLimitExceeded`, the
  least-privileged application permissions), the client credentials flow at
  the tenant's token endpoint, the throttling guidance (`429`,
  `Retry-After`, exponential backoff without it), and using `oid` with `tid`
  as the immutable key of a user.
- From Google's Admin SDK documentation: `groups.list` with `userKey`
  ("email or immutable ID"), `maxResults` 200, `pageToken`, the
  `admin.directory.group.readonly` scope, the service account JWT bearer
  grant (RFC 7523) and truncated exponential backoff.
- From GitLab's SAML Group Sync for Microsoft Azure (design only): reading
  memberships through Graph by the user's object id when the token
  overflows, matching group links by object id only, and the warning that
  unexpected data from the directory can remove people.
- From Okta's import safeguards (design only): an import that would
  unassign more than 20% stops until an administrator lets it through.
- From the reference agents in `CLAUDE.md` (Copilot coding agent, Codex
  cloud, OpenHands, Devin, Kiro, Factory): nothing; none syncs directory
  groups.

## Standards

OWASP ASVS 5.0 V13.3 (secrets encrypted, least privilege for service
credentials), V8 (authorization per tenant), V16.3 (security events
logged); NIST SP 800-63B §4 and SP 800-53 AC-2(4) and AC-6 (automated
account management, least privilege); RFC 6749 §4.4 and RFC 7523 (the two
grants); RFC 9110 §10.2.3 (`Retry-After`); ISO/IEC 27001:2022 A.5.18 and
A.8.15.
