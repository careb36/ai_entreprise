# SCIM 2.0 provisioning, deprovisioning first: design and threat model

> **Status: built, 2026-12-01 (Users) and 2026-12-08 (Groups, discovery,
> the token panel), for the owner's review.** Issue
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

### Second slice: Groups, discovery and the token panel

5. **Groups** (`services/platform/scim_groups.py`, `scim_group_protocol.py`,
   router `scim_groups.py`; migration `0074`, `scim_groups` and
   `scim_group_members`). `…/Groups` with list (`filter` on `displayName`,
   `externalId` or `id`; a list without a filter leaves `members` out, and
   `excludedAttributes=members` is honoured), get, POST, PUT, PATCH and
   DELETE. A group and its member list are the provider's claims, stored as
   it said them. Members are named by this connection's SCIM User ids only.
6. **Groups onto teams** (`services/platform/scim_group_sync.py`). A push
   changes teams only through the connection's group mapping (#703), by the
   same `sso_group_sync.evaluate_for` and `record` as the sign-in and the
   directory sync (#716): the observation has `source = scim`, the periods
   and the `sso_group_sync` row name `scim-token:<id>` and carry the request
   as observed. A person's reading is the values of every pushed group they
   are in (`sso_groups.scim_group_value`: the lower-cased `externalId` for
   Entra group ids and Google addresses, the `displayName` otherwise),
   reduced as the directory's is (mapped values, count, sha256).
7. **Discovery** (`services/platform/scim_schemas.py`): `…/Schemas` and
   `…/ResourceTypes`, each also by id, describing only the attributes this
   endpoint reads or answers (no `roles`, `groups` or `entitlements` on User;
   no extension schema).
8. **Token panel** (`frontend/src/components/SsoScimToken.tsx`, on the SSO
   settings page): an Owner sees the endpoint and the live token's dates,
   issues, rotates (after a confirmation, since the old token stops at once)
   or revokes it. The value is shown once, kept only in the component's
   state (the mutation's copy is dropped at once) and forgotten on dismiss.

**Decisions (Groups).**

- *A group is applied through the mapping, never by a rule of its own*, so
  the cap, SSO-managed teams, exclusions and manual exceptions are the ones
  already tested for the sign-in and the directory sync.
- *Absent is not empty* (R7). A team is emptied of someone only when every
  value mapped to it is the value of a pushed group (`group_not_pushed`
  otherwise). A DELETE forgets the group and removes nobody: unassigning a
  group from the provider's app is not a statement about its members. An
  Owner who wants the members gone removes the pair (R20), or the provider
  empties the group first.
- *Who is evaluated:* only the people whose groups changed in the request,
  and only when the group's value before or after is mapped. A rename
  re-evaluates every member. A person is otherwise re-evaluated at their
  next group change, not when another group is created.
- *A PUT without `members` keeps them* (as a PUT without `active` keeps a
  User active); `members: []` empties. Nested groups are refused.
- *Reactivation gives teams back only through groups:* SCIM's `active: true`
  applies the mapping to the groups the provider still says; a DELETE of a
  User drops it from every group, since no group can name a gone resource.
- *Mapping off* (`groups_enabled` false): groups are stored, no team moves.
- *Names:* `displayName` is unique per connection, compared without case
  (RFC 7643 §4.2), 409 `uniqueness` otherwise.

**Not built:** `Bulk`, sorting, filters other than `eq` on the named
attributes, and nested groups.

## Assets

- Company membership and roles: who can read and change a company's work.
- Sessions and API tokens of the people being deprovisioned.
- The SCIM token: whoever holds it can remove a company's members.
- Isolation between companies.
- The audit chain: the record that the provider asked and what changed.

## Data flow and trust boundaries

```
IdP SCIM client ──B8 (HTTPS, Bearer)──> /v1/scim/v2/{connection_id} ──> Postgres
                                         (Users, Groups ─> group mapping ─> teams)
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

### Groups (second slice, written before the code)

A SCIM `Group` is the provider's claim that some of the connection's Users
are in a group. It is applied through the group mapping of #703 and the
directory sync of #716 (`sso_groups.evaluate`, `sso_group_sync.record`), never
by a rule of its own, so every row below reuses a control those two already
test, and each has a test of its own in `test_scim_groups.py` or
`test_scim_group_mapping.py`.

| ID | Boundary | STRIDE | Threat | L | I | Severity | Mitigation |
|---|---|---|---|---|---|---|---|
| G-E1 | B8 | E | The provider pushes a group the Owner mapped to a team above the connection's cap (a Manager team under a Viewer cap), hoping its members get the higher role | M | H | High | Existing control reused: `evaluate` adds nobody to a team above `group_role_cap` (`role_above_cap`, audited); the cap is never Owner (`sso_groups.CAPS`), and a team never makes anyone a member. Test |
| G-E2 | B8 | E | The provider pushes a group mapped to an Owner-managed team, or to a team of another company | M | H | High | Existing control reused: only SSO-managed teams of `conn.company_id` are written (`not_sso_managed`, `other_company`); the mapping is the Owner's data, the provider only names groups. Test |
| G-E3 | B8 | E | A group renamed (`displayName` or `externalId`) to a value an Owner mapped to a more privileged team | M | H | High | New: a rename re-evaluates every member through the same `evaluate` as an add, so the cap and SSO-managed teams hold; the rename and each change are audited. Test |
| G-E4 | B8 | E/S | A group lists someone who is not one of this connection's Users: another connection's or company's SCIM id, a break-glass account, a deactivated person | M | H | High | New: members are resolved only among this connection's live `ScimUser`s, never a break-glass account; anything else refuses the whole request (400, audited). A person who is not a member of the company is skipped (`not_a_member`): a group never makes anyone a member. Tests |
| G-T1 | B8 | T | A push overrides an Owner's manual exception or exclusion | M | M | Medium | Existing control reused: `evaluate` keeps a manual exception in force (`manual_exception`) and honours an exclusion (`excluded`). Test |
| G-T2 | B8 | T | A partial push is read as "not in the group": only some of the groups mapped to a team are pushed, and members of the others are removed | M | H | High | New: a team is left alone, for removals, unless every value mapped to it is the value of a group this connection pushed (`group_not_pushed`); a DELETE forgets the group, which is *absent*, not *empty* (R7), so it removes nobody. Tests |
| G-D1 | B8 | D | **Membership flooding**: huge member lists, thousands of groups or operations, to exhaust the server, the locks or the audit chain | M | M | Medium | New: the 64 KiB body and 50 operations of T1; at most `MAX_GROUPS` (1000) groups per connection and `MAX_GROUP_MEMBERS` (5000) members per group; only members whose groups changed are evaluated, and only when the group's value is mapped; one `scim_group_*` row per write, an `sso_group_sync` row only for a change or an audited skip (R13); `SCIM_RATE_LIMIT`. Tests |
| G-D2 | B8 | D | A stolen token empties every SSO-managed team by group writes | L | M | Medium | Existing S1 controls (rotation, revocation, audit); a DELETE changes no team (G-T2); the same token could already deactivate the people themselves, which S1 and D2 bound. Test: a DELETE leaves the team as it was |
| G-S1 | B8 | S | Another connection's token reads or writes this connection's groups (cross-tenant) | M | H | Critical | Existing control reused: `scim_tokens.authenticate` per path; groups are looked up by connection, so another connection's group id is a 404. Test |
| G-T3 | B8 | T | Two pushes interleave and one undoes the other, or deadlock | L | M | Low | New: the group's lock (`locks.SCIM_GROUP`), a re-read, `If-Match` and a conditional version update (412 when it lost); each person under the existing `sso-groups` lock, taken in account-id order. Test: a stale `If-Match` is a 412 (the locks are Postgres advisory locks, not exercised on SQLite) |
| G-R1 | B8 | R | A team change made by a push leaves no record of why | M | M | Medium | Existing records reused: an observation with `source = scim`, the period's `by` (`scim-token:<id>`) and observation id, the `sso_group_sync` row; new: a `scim_group_created`, `_updated` or `_deleted` row with the request as observed (sha256 of the bytes received). Test |
| G-I1 | B8 | I | A group answer reveals people or groups of another connection | L | M | Low | New: a connection lists only its own groups; members are rendered as this connection's opaque SCIM ids. Test |

## Tests that prove the mitigations

`backend/tests/test_scim_deprovisioning.py`, `test_scim_provisioning.py`,
`test_scim_protocol.py`, `test_scim_integrity.py`; for Groups,
`test_scim_groups.py` (resources, Entra and Okta PATCH shapes, G-E4, G-S1,
G-D1, G-I1, G-T3, discovery) and `test_scim_group_mapping.py` (G-E1 to
G-E4, G-T1, G-T2, G-D1, G-D2, G-R1, Entra object ids, reactivation); the
frontend panel in `frontend/src/components/SsoScimToken.test.tsx`; the
authorization matrix covers every new route.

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
- Groups are applied lazily: a person is re-evaluated when their own groups
  change. When a provider pushes a group's members in batches, a person can
  leave a team for the moment between two batches, if another of their
  groups changes in between and the last mapped group of the team is
  already pushed without them. The next batch puts them back, recorded.
- The sign-in's claim, the directory sync and SCIM can disagree about one
  person; the latest applied observation wins, each one recorded with its
  source. An Owner who uses SCIM Groups for a connection should turn the
  directory sync off for it.
- A rename re-evaluates up to `MAX_GROUP_MEMBERS` people in one request.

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
800-63B §5.1.1.2; NIST SP 800-53 AC-2(4) and AC-6 (automated account
management, least privilege: the group cap); ISO/IEC 27001:2022 A.5.18
(access rights removed on leaving) and A.8.15 (logging).

## What was taken, and from where (Groups)

- From RFC 7643 §4.2 and RFC 7644 §3.5.2: the Group schema, `members` as
  `{value, type, display}`, PATCH on `members` and on `members[value eq …]`.
- From Microsoft's Entra provisioning documentation (behaviour, not code):
  groups are matched by `displayName`, their object id is sent as
  `externalId`, members are added and removed with `"op": "Add"`/`"Remove"`
  and a list of values, and `excludedAttributes=members` keeps an answer
  small.
- From Okta's SCIM 2.0 guide (behaviour, not code): a member removed with
  a `members[value eq "…"]` path, a rename by a `replace` whose value holds
  `id` and `displayName`.
- From the reference agents in `CLAUDE.md` (Copilot coding agent, Codex
  cloud, OpenHands, Devin, Kiro, Factory): nothing; none is a SCIM service
  provider.
