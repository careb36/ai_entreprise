# SCIM 2.0 provisioning, deprovisioning first: design and threat model

> **Status: first slice built, 2026-12-01, for the owner's review.** Issue
> #717, following #703 (owner decision 6) and `docs/archive/design/SSO.md`
> decision 3. SDL practice 3; boundaries from the threat-model skill
> ([`reference.md`](../../.claude/skills/threat-model/reference.md)). A
> claim, like every design document here: a person reviews it.

## What is built

A SCIM 2.0 service provider (RFC 7643, RFC 7644) for each company's SSO
connection, so that a person removed at the identity provider loses access
here at once instead of at their session's absolute expiry.

1. **Token** (`services/platform/scim_tokens.py`, `routers/sso_scim.py`). An
   Owner signed in as a person issues the connection's bearer token
   (`POST /v1/companies/{id}/sso/scim/token`); issuing again rotates it, and
   `DELETE` revokes it. One live token per connection, never shared; only
   its sha256 is stored and the value is shown once, with `no-store`. While
   the company requires SSO, only an SSO session issues one (as for API
   tokens, SSO decision 1). Issue, rotation, revocation and refusals are
   audited.
2. **Endpoint** (`routers/scim.py`): `/v1/scim/v2/{connection_id}` with
   `ServiceProviderConfig` and `Users` (list with `filter`, get, POST, PUT,
   PATCH, DELETE). Every answer is `application/scim+json`; errors follow
   RFC 7644 §3.12. Rate-limited per address (`SCIM_RATE_LIMIT`).
3. **Deprovisioning** (`services/platform/scim_users.py`). `active: false`
   (PATCH or PUT) or DELETE removes the person's membership in the company
   and their teams there (which ends their SSO holds and manual exceptions),
   revokes every API token they created in the company, and revokes every
   browser session they hold (sessions are not company-scoped; SESSIONS.md
   S5), with one audit row, in one commit. DELETE also forgets the SCIM
   resource (a later GET is 404, RFC 7644 §3.6); the account itself stays,
   since it may belong to other companies.
4. **Provisioning** (same module). POST creates an SSO-only account and a
   membership; `active: true` gives a deactivated person their membership
   back. Both follow the sign-in's rules: the connection enabled with
   auto-join, an address in a DNS-verified domain, never an account that
   already exists, always the connection's default role (Viewer or
   Manager). `roles`, `groups`, `entitlements` and the enterprise extension
   are ignored.

**Decisions.**

- *Active is observed, not stored.* A person is active while they are a
  member of the company. A field holding the provider's "active" claim
  would be a claim in the place of an observation (design rule 1).
- *SCIM ids are opaque* (`scim_users.scim_id`, a uuid4), never the account
  id, so the API reveals nothing about other accounts.
- *Who a connection sees:* members of its company whose address is in one
  of its allowed domains or who signed in through it, plus anyone it holds a
  SCIM resource for. Never a break-glass account (`SSO_BREAK_GLASS_EMAILS`).
- *The last Owner is never deactivated* (409, audited). Other Owners can be:
  someone who left the company must lose access whatever their role.
- *A SCIM deactivation holds against the sign-in.* While SCIM's mark is set
  (also after DELETE, which leaves a tombstone that answers 404), an SSO
  sign-in does not rejoin through auto-join (`scim_marks.deprovisioned`). An
  Owner's own membership change (invitation, removal, access review) clears
  the mark (`scim_marks.owner_changed`).
- *Races* (review of #801): token issue and revocation are serialized per
  connection and a partial unique index keeps one live token; every Owner
  removal takes the company's Owner lock before counting Owners; a
  resource write is locked, re-read, checked against `If-Match` and applied
  by a conditional update on its version (412 when it lost). The ETag is
  derived from what the resource shows, so a change made outside SCIM moves
  it. A listing counts and pages in SQL and materializes only its page.
- *Reactivation gives the default role, not the old one.* The old role was
  an Owner's decision that the provider cannot replay.
- *SCIM gives back only what SCIM took.* A person an Owner removed is not
  re-added by a provider that still says `active: true` (Okta repeats a
  full PUT); 409, audited (`scim_users.deactivated_at`).
- *The address never changes through SCIM* (400 `mutability`): an account's
  email is its sign-in name in every company it belongs to.
- *A PATCH applies whole or not at all* (RFC 7644 §3.5.2): every refusal is
  checked before any change.
- *Idempotent writes:* setting a state that already holds writes nothing,
  not even an audit row; `If-Match` on `meta.version` (RFC 7644 §3.14)
  refuses a stale write.
- *Interoperability:* Entra's `"op": "Replace"` with `"False"` as a string,
  and Okta's PATCH without a path, are accepted.

**Not in this slice:** `Groups` (group pushes onto SSO-managed teams; not
built until a provider can send groups no other way, SSO decision 3), the
discovery endpoints `Schemas` and `ResourceTypes`, `Bulk`, sorting, and a
settings panel in the frontend (the Owner uses the API for now).

## Assets

- Company membership and roles: who can read and change a company's work.
- Sessions and API tokens of the people being deprovisioned.
- The SCIM token: whoever holds it can remove a company's members.
- Isolation between companies.
- The audit chain: the record that the provider asked and what changed.

## Data flow and trust boundaries

```
IdP SCIM client ──B8 (HTTPS, Bearer)──> /v1/scim/v2/{connection_id} ──> Postgres
Owner's browser ──B1 (session)───────> /v1/companies/{id}/sso/scim/token
```

B8 already covers the company's identity provider for sign-in; SCIM adds a
second flow across it, in the opposite direction (the provider calls us).

## Threats

| ID | Boundary | STRIDE | Threat | L | I | Severity | Mitigation |
|---|---|---|---|---|---|---|---|
| S1 | B8 | S | A stolen SCIM token is used to deprovision or provision people | M | H | High | New: one token per connection, hashed at rest, shown once, rotated or revoked by an Owner at once; every write audited with `scim-token:<id>`; the last Owner and break-glass accounts out of reach; provisioning only at the default role. Tests: rotation, revocation |
| S2 | B8 | S/E | A company's token writes into another company (cross-tenant) | M | H | Critical | New: the token must belong to the connection the path names (`scim_tokens.authenticate`), refused and audited otherwise; a connection sees only its company's people, 404 for anyone else. Tests: another connection's token, another company's user by name and by id |
| E1 | B8 | E | The provider asserts a role, up to Owner | M | H | High | New: `roles`, `groups`, `entitlements` ignored; creation and reactivation at `default_role`, which `sso_connections.clean_role` already caps at Manager. Test: POST with `roles: Owner` |
| E2 | B8 | E | Provisioning adopts an account that exists outside the company | L | H | High | New: 409 `uniqueness` for any existing address (as the sign-in's `account_exists`). Test |
| E3 | B8 | E | Provisioning creates accounts in a domain the company does not hold | M | M | Medium | Existing control reused: `sso_domains.usable` (DNS-verified). Test |
| T1 | B8 | T | A body crafted to exhaust the parser or slip a change past validation | M | M | Medium | New: 64 KiB cap (Content-Length and read), JSON object only, 50 operations at most, bounded strings, only four attributes read. Tests |
| T2 | B8 | T | A replayed request undoes a later decision | L | M | Low | New: writes are idempotent states; `If-Match` versioning available to providers that send it; TLS. Residual below |
| D1 | B8 | D | Flooding the endpoint, or a guessed token per request | M | L | Low | New: `SCIM_RATE_LIMIT` per address; the 256-bit token cannot be guessed; refusals audited at most once an hour per connection |
| D2 | B8 | D | A stolen token deactivates every Owner, locking the company out | L | H | Medium | New: the last Owner is never deactivated (409, audited); break-glass accounts invisible. Test |
| R1 | B8 | R | The provider denies having asked, or the record holds the provider's word | L | M | Low | New: the audit row records the request as the platform observed it (method, path, sha256 of the bytes received, length) and the token id; never a hash from the request, never the body (design rule 6) |
| I1 | B8 | I | The listing reveals other accounts or companies | M | M | Medium | New: opaque ids; out-of-scope people are absent or 404; a 401 does not reveal whether the connection exists |
| I2 | B1 | I | The token leaks through an answer, a log or a cache | L | H | Medium | New: shown once, `Cache-Control: no-store`; `GET` returns dates only; the `fscim_` prefix lets secret scanners find a leaked one |
| E4 | B1 | E | A Manager or an API token issues a SCIM token | L | H | High | Existing: `sso_admin._owner` (a signed-in Owner, never an API token); `authorization.json`. Test |

## Tests that prove the mitigations

`backend/tests/test_scim_deprovisioning.py`, `test_scim_provisioning.py`,
`test_scim_protocol.py`; the authorization matrix covers every new route.

## Residual risks

- A Bearer access token from `"token_delivery": "bearer"` is not in a
  session family and lives `ACCESS_TOKEN_EXPIRE_MINUTES` (15) after
  deprovisioning, as after an Owner's removal. It no longer reaches the
  company: the membership is gone and every route checks it.
- Deprovisioning ends the person's sessions in every company, not only this
  one, because a session is not company-scoped (as an Owner's removal does).
- A provider that does not send `If-Match` can have an old request replayed
  by whoever can read its traffic; TLS is the control, and only a state the
  provider itself asserted can be replayed.
- Rotation has no overlap: the provider must be given the new token before
  the old one stops, which is the moment of rotation.
- The rate limit is per address and per process, as for the other limits
  (`RATE_LIMIT_STORAGE_URI`).

## Decisions (2026-12-07)

The two questions this document left open, decided under issue #684
(`docs/archive/design/SSO.md`, decision 7). Neither changes code today.

- **No deprovisioning-only switch.** Provisioning follows auto-join, and
  that stays the one statement of whether this company's IdP may create
  members, by sign-in or by SCIM. A second switch for the same decision
  could disagree with the first, and the Owner would have to read both to
  know who can be created. An Owner who wants deprovisioning only turns
  auto-join off: SCIM then still deactivates and deletes, and a POST or a
  reactivation answers 403 (`scim_users._may_provision`). (NIST SP 800-53 Rev. 5 AC-2: one
  documented condition for creating accounts; ISO/IEC 27001:2022 A.5.16.)
- **Once sessions are company-scoped, a deprovisioning ends only that
  company's sessions.** A company's IdP governs access to that company;
  ending the person's sessions in another company is acting on a tenant it
  has no say over. Until then, sessions are not company-scoped, so ending
  them all stays the fail-closed choice, as an Owner's removal does
  (Residual risks). (ISO/IEC 27001:2022 A.5.18, access removed where it
  was granted; OWASP ASVS 5.0 V8, authorization enforced per tenant; NIST
  SP 800-63B §7.1, session termination by the party that holds it.)

## Standards

RFC 7643 and RFC 7644 (SCIM 2.0); RFC 6750 (bearer tokens); RFC 9110 §13.1.1
(`If-Match`); OWASP ASVS 5.0 V6/V13 (credentials stored hashed, shown once),
V8 (authorization per tenant), V16.3 (security events logged); NIST SP
800-63B §5.1.1.2; ISO/IEC 27001:2022 A.5.18 (access rights removed on
leaving) and A.8.15 (logging).
