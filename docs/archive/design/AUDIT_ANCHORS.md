# Audit anchors: the chain head recorded outside the factory

Issues #542, #830, #872 · Status: built (webhook, RFC 3161, customer key with
Ed25519 or ECDSA P-256, so a key in the customer's KMS, signed git tag, the
coverage monitor, chain checkpoints, several authorities with a quorum, the
documentation pack's extract); designed (pushing the tags).

## The problem

Each company's audit log is a hash chain (`backend/app/audit_chain.py`): every
row carries `chain_seq`, `prev_hash` and `chain_hash`, and the hashes are
HMAC-SHA256 under `AUDIT_SIGNING_KEY`. That key is held by the factory, which
is the party the chain records. Whoever holds the key and can write the
database can alter a row and re-sign every row after it, and
`GET /v1/audit/chain` still answers `intact`. Dropping the newest rows is not
visible either. `docs/POSITIONING.md` (rule 6) says a hash or signature is
never accepted from the party being recorded, so an outside auditor cannot rely
on the chain alone.

## What is built

The chain head (a sequence number and its hash) is recorded, periodically and
on demand, somewhere the factory cannot rewrite it. Because each chain hash
commits to every row before it, an anchor at sequence `n` covers rows `1..n`.
Taken from Certificate Transparency (an append-only log whose head is checked
by parties other than its operator, RFC 6962, design only) and RFC 3161
(time-stamp tokens from an authority the relying party chooses).

### The statement

Every anchor, of every kind, covers the same bytes
(`services/platform/audit_anchors.statement`), pinned and versioned:

```json
{"anchored_at":"2026-11-15T12:00:01Z","chain_hash":"hmac-sha256:…","company_id":7,"seq":3,"type":"la-fabrique.audit-anchor","v":1}
```

(`json.dumps` with sorted keys and no spaces; `anchored_at` in UTC to the
second, and stored to the second so the statement can be rebuilt from the row.)

### The kinds

| Kind | Where the head goes | What the backend can check | Strength |
|---|---|---|---|
| `tsa` | An RFC 3161 authority the Owner chose (`tsa_url`), asked for a token over SHA-256 of the statement, with a nonce | The token's signature with the certificate the Owner pinned (`tsa_cert_pem`), its imprint, nonce, `genTime` inside the certificate's validity, the time-stamping EKU, the ESS signing-certificate when present | `verified` |
| `customer_key` | The customer's own job fetches the statement (`GET /v1/audit/anchors/statement`), signs it with an Ed25519 or ECDSA P-256 private key the factory never sees (a file, or the customer's KMS `Sign`), and posts the signature (`POST /v1/audit/anchors/signature`) | The signature with the registered public key; the head must be the chain's row at that number now | `verified` |
| `webhook` | The company's notification webhook (same URL, secret, `X-Fabrique-Signature-256`, SSRF check and outbox retries as `services/integrations/webhooks.py`), event `audit_anchor` | Nothing: the customer's endpoint keeps the copy. The answer it returns is stored as a **claim**, unless it carries `{"signature": "<base64>"}` by a registered customer key, which makes it `verified` | `claim` |
| `git_tag` | An annotated tag `fabrique/audit/<seq>` in the company's project repository, made by the daemon at sprint close, whose message is the statement, signed with the SSH key the customer's git config names (`fabrique.auditSigningKey`); the customer's remote keeps the copy once they push it | The tag object's id recomputed from the bytes the daemon sent, its name, its message (the rebuilt statement) and its SSH signature with a registered key, never the key the signature carries | `verified` |

When they are taken (`services/integrations/anchoring.py`): on the Owner's
cadence (`cadence_minutes`, 15 to 1440, default 60; a background loop that one
replica runs at a time under an advisory lock), when a sprint closes, when a
run or a sprint's integration is published (a `before_flush` listener queues
an `audit_anchor_take` outbox event), and on demand (`POST
/v1/audit/anchors`, Manager). Each anchor is a row plus an outbox event in one
transaction; a head already anchored by a kind is not anchored again by it (a
unique index stops two replicas racing). A delivery that fails its last outbox
attempt marks the anchor `failed`.

The `git_tag` anchor is taken only when a sprint closes, by the release
context (`services/release/audit_tag.py`, on `sprint.closed`), because it
needs the daemon, which integrations does not reach. The backend sends
`workspace.git.tag` (`vscode-daemon/protocol/PROTOCOL.md` §5.14) with the
statement; whatever comes back is one anchor row, `verified` or `failed` with
the reason.

### The signed git tag

The daemon (`vscode-daemon/git_audit_tag.py`) signs with one key only: the
one the customer names for it in git config, `fabrique.auditSigningKey` (the
repository's config, then the person's; a private key file, a public key
whose private half the ssh agent holds, or `key::` and the key). The person's
commit-signing key is never used unless they name it there: one key, one
purpose (NIST SP 800-57 Part 1 Rev. 5, 5.2). The signature is always an SSH
signature (`gpg.format=ssh`); the backend checks no OpenPGP or X.509. The key
is held to the anchor:

- only a statement in its pinned form whose `seq` is the tag's number is
  signed, so the key is not a signing oracle for anything else, a release tag
  included;
- the tag points at the repository's `HEAD` commit and the tagger is La
  Fabrique;
- a tag is never moved, replaced, deleted or pushed: the same tag with the
  same message is `existing`, with another message `conflict`, and a number
  below the highest `fabrique/audit/*` tag already there is `behind`, which
  is what a rewritten or truncated chain would ask for;
- without the key the answer is `not_configured` and nothing changes: the
  anchor is recorded `failed`, shown as undelivered.

The backend takes nothing on the daemon's word (`services/platform/audit_git_tag.py`):
it recomputes the tag object's id from its bytes (SHA-1 or SHA-256, git's
rule: the hash of `tag <size>\0` and the bytes) and refuses a different id;
it rebuilds the statement from its own row and requires it as the message,
then one newline; and it verifies the SSH signature (OpenSSH's
`PROTOCOL.sshsig`, namespace `git`, SHA-256 or SHA-512) with a public key the
Owner registered, chosen by matching the key the signature carries, never
trusting it. git 2.34 to 2.4x writes a tag unsigned and exits 0 when
`ssh-keygen` fails; the daemon removes that tag, its own, by its id, and the
backend refuses an unsigned tag anyway.

Setting it up, on the computer that runs the daemon:

```sh
ssh-keygen -t ed25519 -C fabrique-audit -f ~/.ssh/fabrique_audit
git config --global fabrique.auditSigningKey ~/.ssh/fabrique_audit
```

then the Owner registers `~/.ssh/fabrique_audit.pub` (`add_public_key`) and
turns on `git_tag`, which needs an active key. A key with a passphrase needs
the ssh agent: git never prompts. The customer's remote is the copy: `git push
origin 'refs/tags/fabrique/audit/*'` from the customer's own job; the daemon
never pushes.

### The coverage monitor

`services/integrations/anchor_monitor.py`, run by the cadence loop (one
replica at a time), checks each company whose anchors are on at most every 15
minutes and keeps its state on the settings row (`coverage_alert`):
`mismatch` (an anchor no longer matches), `stale` (the oldest uncovered row is
older than the cadence and 15 minutes), `covered` (everything covered, or a
younger tail the next cadence covers) or `empty`. Leaving `covered` for
`stale` or `mismatch`, or turning to `mismatch` from anything, writes a
security notice (`audit_anchors_uncovered`, always in the app, an email by
default) to each Owner and, when anchors go to the webhook, a signed
`audit_anchor_coverage` event through the outbox; the way back to `covered`
goes to the webhook too. A company's first check alerts only on a mismatch.
Each alert and each recovery is an audit row (`audit_anchor_coverage_changed`);
the monitor's own row is a young tail and never alerts by itself. An alert on
every new row would page a person for nothing (Google SRE book, "Monitoring
Distributed Systems": every alert must be actionable).

### Verification

`services/platform/audit_anchors.coverage`, served by `GET /v1/audit/anchors`
and added as `anchors` to `GET /v1/audit/chain`, re-checks every anchor against
the chain as it is now:

- the chain's row at the anchor's number must exist (`row_missing`: the newest
  rows were dropped) and have the anchored hash (`hash_mismatch`: rewritten);
- a `tsa` token must still verify over the rebuilt statement
  (`token_invalid: …`), a `customer_key` signature too (`signature_invalid`,
  `key_unknown`), and a `git_tag`'s bytes must still be a tag of that name
  whose message is the statement, signed by the anchor's key, with the id
  recorded (`tag_invalid: …`, `signature_invalid: …`, `key_unknown`); a
  `git_tag` the daemon refused as `conflict` or `behind` is a mismatch too:
  the customer's repository holds a signed head this chain does not have
  (the tag it holds is kept in the anchor's receipt);
- `pending` and `undelivered` anchors cover nothing.

It reports `segments` (the range each anchored number newly covers, and
whether that is `verified` or only a `claim`), `verified_through`,
`covered_through`, the `uncovered` tail and the `failures`, with a status of
`empty`, `no_anchors`, `uncovered_tail`, `covered` or `anchor_mismatch`.

The measure of the issue is a test
(`backend/tests/test_audit_anchors.py::test_a_rewrite_resigned_with_the_factory_key_passes_the_chain_and_fails_the_anchors`):
a row is altered and every later row re-signed with the factory's key; the
chain verifies, the anchor check fails. Rewriting the anchor rows to match
breaks their tokens and signatures (`test_rewriting_the_anchor_too_breaks_its_proof`).
After a cadence run, anchors cover the whole chain up to its head
(`test_the_cadence_covers_the_whole_chain_up_to_its_last_run`).

### Several authorities and a quorum

An Owner may register more RFC 3161 authorities beside `tsa_url`
(`add_tsa_authority` with its URL and certificate, checked as `tsa_url` is;
`retire_tsa_authority` by the certificate's SHA-256; five at most). Each
authority anchors every head with its own token: a `tsa` anchor's
`key_fingerprint` is `tsa:<certificate sha256>`, so the unique index allows
one per authority and head, and delivery asks that authority only and checks
its token against that certificate. A retired authority takes no new anchors;
its tokens still verify with the certificate kept in each receipt.

The coverage names the **authority** of each verified anchor, taken from the
proof the backend checked: `tsa:<sha256>` of the certificate the token
verified with, or the fingerprint of the customer key that verified the
signature, the git tag or a webhook receipt (one key is one authority,
whatever kind it signed). The Owner's `quorum` (1 to 5, never more than the
active authorities) is how many distinct authorities must vouch for a row:
since an anchor at `n` covers rows `1..n`, a row counts as verified once
`quorum` authorities each hold a verified anchor at or after it.
`verified_through` is that row; each segment's `strength` is `verified`,
`below_quorum` (verified by fewer authorities) or `claim`, with the
`authorities` behind it. With one authority nothing changes (`quorum` 1).
Taken from Certificate Transparency's log policy (several SCTs from distinct
logs, so no single log is trusted alone) and RFC 3161 §4 (the relying party
chooses its authorities).

### Chain checkpoints

Archiving used to keep every live row: removing the oldest ones reads as a
`gap` from row 1, and every anchor below as `row_missing`. A checkpoint
(`audit_chain_checkpoints`, `services/platform/audit_checkpoints.py`) records
where the live chain starts once the rows up to it are archived. An Owner, in
person, makes one from an anchor (`POST /v1/audit/checkpoints` with
`anchor_id`; audited `audit_chain_checkpointed`); the backend refuses unless:

- the anchor's proof verifies now with a key the factory does not hold (a
  token, a customer signature, a signed tag, a webhook receipt signed by a
  customer key; never a webhook claim);
- the chain is intact (from the previous checkpoint, if any) and its row at
  the anchor's number has the anchored hash;
- no anchor fails and the quorum covers that number;
- it is after the latest checkpoint (append-only, increasing).

The sequence number and hash come from the anchor, never from the request.
`verify_chain` then:

- while the rows up to the checkpoint are all still there, walks from row 1
  as before and also requires the checkpoint's row to have its hash
  (`checkpoint_mismatch`);
- once some are archived, checks each kept row on its own (a row another
  record references stays), and walks the live rows from the checkpoint: the
  first must link to its hash;
- checks the checkpoint's anchor again on every read (`checkpoint_unverified`
  when it no longer verifies, or no longer has the checkpoint's number, hash
  or authority);
- reports `checkpoint` and `archived_through`.

A row written after a fully archived chain continues from the checkpoint. The
coverage checks an anchor whose row was archived on its proof alone
(`archived: true`) and the anchor at the checkpoint against its hash.
End to end: the archive (rows `1..n`) verifies offline to `chain_hash` at `n`
with the key kept beside it, that hash is the statement an outside authority
signed, and the live chain links to it. The procedure is in
`docs/OPERATIONS.md`, Archiving the audit chain.

### The documentation pack's extract

The audit-trail extract (`audit_trail.md`, `project_docs/audit_anchor_extract.py`)
adds three sections, from `audit_chain_observed` (shown, never an input of a
digest: anchors are added on the cadence):

- **Coverage of the rows shown**: the rows the extract shows (the rows the
  other audit documents cite, else the whole chain), the coverage's segments
  cut to them with their strength and authorities, the quorum, the part
  nothing covers and the checkpoint;
- **Every anchor** (the newest 200) with its state, authority and the SHA-256
  of its statement, so any export fetched later, or the customer's own copy,
  is tied to the list;
- **Exports to verify outside the product**: for each authority its newest
  verified anchor (it covers every row up to its number), the newest claim,
  the checkpoint's anchor and every anchor that no longer matches: the
  statement and the proof as the outside returned it (token, signature, tag
  object, certificate, public key; base64 wrapped at 76 characters, RFC 2045)
  with the commands below. A proof field is printed only in its own shape
  (base64, PEM, a tag name), so an endpoint's answer cannot leave its fenced
  block; a webhook's answer body is never printed.

The document's `data` holds the same records (`coverage`, `anchors`,
`exports`) for a reader that checks the pack without parsing Markdown. The
other anchors' exports stay one request away; bounding the list follows the
snapshot's rule that every list is bounded.

### Verifying outside the factory

The backend's check is a convenience; the point is that someone else can do
it. `GET /v1/audit/anchors/{id}/export` returns the statement and its proof:

- **tsa**: save `statement` (no trailing newline) and `token` (base64-decoded,
  DER), then
  `openssl ts -verify -data statement.json -in token.der -token_in -CAfile tsa.pem`,
  with the authority's certificate taken from the authority itself, not from
  the export. The backend's DER reader is checked against `openssl ts` in both
  directions (`backend/tests/test_rfc3161.py`).
- **customer_key**: `openssl pkeyutl -verify -pubin -inkey customer.pub -rawin
  -in statement.json -sigfile sig.bin` for Ed25519, or `openssl dgst -sha256
  -verify customer.pub -signature sig.der statement.json` for ECDSA P-256 (a
  raw `r || s` signature converted to DER first), with the public key from
  the customer's own records.
- **git_tag**: in the customer's repository or its remote, `git cat-file tag
  fabrique/audit/<seq>` gives the bytes of `tag_object_b64`, and `git -c
  gpg.ssh.allowedSignersFile=allowed_signers tag -v fabrique/audit/<seq>`
  verifies them with the customer's own public key; the message is the
  statement.
- **webhook**: compare the statement with the copy the endpoint stored.

Then compare `chain_hash` at `seq` with the chain export (`docs/OPERATIONS.md`,
Archiving the audit chain).

### The customer's key

The Owner registers an Ed25519 public key (PEM, an OpenSSH line or base64
of the 32 bytes) or an ECDSA P-256 one (PEM or an OpenSSH line; issue #830),
with `PUT /v1/audit/anchors/settings` and `add_public_key`. The fingerprint is
computed here: `ed25519:` or `ecdsa-p256:` and the SHA-256 of the key's raw
bytes (the uncompressed point for P-256). A P-256 signature is DER (`openssl`,
AWS KMS, Google Cloud KMS) or IEEE P1363 `r || s` (Azure Key Vault), so a job
that calls the customer's KMS `Sign` needs nothing else from the factory. Up to five keys are
active; `retire_fingerprint` retires one: it signs nothing new and still
verifies what it signed. Rotation: add the new key, move the signing job to
it, retire the old one. The private key lives in the customer's own secret
store or KMS; a minimal job is

```sh
curl -s -H "Authorization: Bearer $TOKEN" "$API/v1/audit/anchors/statement?company_id=$ID" > head.json
jq -j .statement head.json > statement.json
openssl pkeyutl -sign -inkey customer.pem -rawin -in statement.json | base64 -w0 > sig.b64
jq -n --slurpfile h head.json --rawfile s sig.b64 \
  '{seq:$h[0].seq, chain_hash:$h[0].chain_hash, anchored_at:$h[0].anchored_at, signature:$s}' |
  curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
    -d @- "$API/v1/audit/anchors/signature?company_id=$ID"
```

with a Viewer API token. The job should keep `head.json` itself: its own copy
is the evidence, the factory's row is a convenience.

### Settings

Owner only, by a person, not an API token; each change is an audit row
(`audit_anchor_settings_changed`, with the fingerprints, the certificates'
SHA-256 and the quorum, never more). A Manager reads them. The TSA URL may be http or https
(the token is signed by the authority, so TLS adds nothing to it) and passes
the webhook's address check (`WEBHOOK_ALLOW_PRIVATE_HOSTS`); the certificate
must carry the time-stamping EKU.

## Threat model

SDL practice 3, after `.claude/skills/threat-model/SKILL.md`. Reviewed by: not
yet (a claim until a person reviews it).

**Assets.** The integrity of each company's audit chain (the product,
`docs/POSITIONING.md`); `AUDIT_SIGNING_KEY`; the webhook secret; the Owner's
choice of authorities, keys and quorum; the checkpoints and the archive they
stand for; availability of the outbox. "Pack" below is the documentation
pack's audit-trail extract, read by an auditor outside the factory.

**Flow and boundaries.**

```
 Customer job ──B1── Backend ──B6── Company webhook (customer)
   (Ed25519 or P-256)  │  │  └──B11── RFC 3161 authority (Owner's choice)
                       │  └──B2── NATS ──B2── Daemon ──B3── customer's repository,
                       │      workspace.git.tag            git, ssh-keygen, the
                       │                                    customer's audit key
                       └── Postgres: audit_log, audit_anchors, audit_anchor_settings
```

The git tag crosses B2 (the request and the tag's bytes in the reply) and B3
(the daemon uses a key on the customer's computer). The key is the asset
there: whoever can make the daemon sign can make the anchor say anything, so
the daemon holds what the key signs, and the backend takes no hash or
signature on the daemon's word.

B11 is new: the backend to a timestamping authority. It is a boundary because
the authority's answer is trusted to prove a time, so the answer is checked
against a certificate the Owner pinned, never against what the answer says.

| ID | Boundary | STRIDE | Threat | L | I | Severity | Mitigation |
|---|---|---|---|---|---|---|---|
| T1 | Postgres | T | An insider with the factory key rewrites a row and re-signs the rest | M | H | High | New: external anchors; `coverage` reports `hash_mismatch` (test above) |
| T2 | Postgres | T | The newest rows are dropped | M | H | High | New: `row_missing` for any anchor past the head |
| T3 | Postgres | T, R | The insider also rewrites the anchor rows | M | H | High | New: tokens and signatures are over the rebuilt statement; the factory holds neither the TSA's nor the customer's private key (`test_rewriting_the_anchor_too_breaks_its_proof`) |
| T4 | Postgres | T | The insider replaces the pinned TSA certificate or registers its own customer key, then forges anchors | L | H | Medium | Settings are Owner-only, by a person, audited with fingerprints; the auditor verifies with the authority's published certificate and the customer's own public key, not the export's. Residual: the backend's own check trusts its database (below) |
| T5 | B11 | S | A fake authority, or a man in the middle on http | M | M | Medium | Pinned certificate; signature, imprint, nonce, EKU and validity checked (`test_rfc3161.py`); http allowed only because the token authenticates itself |
| T6 | B11 | T, D | A malformed or huge answer exploits the parser | M | M | Medium | Answer capped at 64 KiB in the adapter and the reader; DER reader refuses indefinite lengths, high tags, trailing bytes and truncation (parametrised test); crypto by `cryptography` |
| T7 | B11, B6 | I | SSRF through `tsa_url` or the webhook URL | M | M | Medium | Existing: `webhooks.check_url` at save and before each request, no redirects |
| T8 | B6 | S, R | The endpoint's receipt is taken as proof | M | M | Medium | Stored as a claim (`state: claim`, `strength: claim`); verified only if signed by a registered customer key |
| T9 | B1 | S, E | A Viewer forges a customer anchor | L | L | Low | The signature must verify with an active Owner-registered key and the head must match the chain; audited |
| T10 | B1 | E | A Manager or a token changes who verifies the chain | L | H | Medium | Owner role and a person (tokens refused, as for SSO); audited |
| T11 | Outbox | D | A down authority or endpoint holds up sprints | M | L | Low | Delivery is its own outbox row with backoff; failure marks the anchor `failed`; the change that triggered it was already committed |
| T12 | All | R | A missing anchor is read as "fine" | M | M | Medium | `uncovered` and `no_anchors` are explicit statuses; pending and failed cover nothing (rule 7: unknown is not absent) |
| T13 | B2 | E, T | Whoever can send requests (or an insider driving the backend) uses the daemon as a signing oracle: a release tag, or any text, signed with the customer's key | M | H | High | New (#830): only a statement in its pinned form whose `seq` is the tag's number, under `fabrique/audit/<n>`, pointing at `HEAD`, is signed (400 otherwise, before the folder is read); a key named for this alone (`fabrique.auditSigningKey`), never the commit-signing key unless named. Existing: only the backend's NATS user may send requests (`scripts/nats_config.py`). Tests: `test_the_key_signs_only_a_statement_for_its_tag`, fixture `workspace.git.tag/refuses-what-is-not-a-statement.json` |
| T14 | B2 | T, R | The insider rewrites the chain, then asks for a fresh tag over the rewritten head, or over a lower number | M | H | High | New: a tag is never moved or replaced (`conflict`) and a number below the highest one there is `behind`; the earlier tag stays in the customer's repository and remote, and an auditor's comparison fails. Test: `test_a_tag_is_never_moved_and_a_lower_number_is_behind` |
| T15 | B2 | S, T | A forged or altered reply: another tag's bytes, an object id that is not theirs, an unsigned tag | M | H | High | New: the id recomputed from the bytes, a different claim refused; the name and message checked against the statement the backend rebuilds; the SSH signature checked with a registered key, never the one it carries (`audit_git_tag.verify`). Tests: `test_the_daemons_word_on_the_object_id_is_not_taken`, `test_a_tag_signed_by_a_key_the_owner_did_not_register_is_not_verified`, `test_a_rewrite_or_a_rewritten_tag_fails_the_coverage` |
| T16 | B3 | T | git 2.34 to 2.4x writes the tag unsigned and exits 0 when `ssh-keygen` fails | M | M | Medium | New: the daemon looks for the signature and removes that tag, its own, by its id; `signing_failed`; the backend refuses an unsigned tag anyway. Test: `test_a_signing_that_fails_says_so_and_leaves_no_tag` |
| T17 | B3 | D | Signing waits on a passphrase or a hardware key's touch; a huge tag object | L | L | Low | Existing: git never prompts (`git_env.py`). New: 60 s bound, `signing_failed` with `needs_interaction`; the tag object capped at 16 KiB on both sides |
| T18 | B1 | E | Someone registers their own SSH key so forged tags verify | L | H | Medium | Existing (T4, T10): Owner only, in person, audited with fingerprints. Turning `git_tag` on needs an active key. An auditor verifies with the customer's own allowed-signers file |
| T19 | Postgres | R | Coverage leaves `covered` and nobody notices | M | M | Medium | New: the coverage monitor notifies the Owners (a security notice, never muted in the app) and posts to the webhook through the outbox; alerts and recoveries are audit rows. Test: `test_leaving_covered_alerts_the_owners_once_and_the_way_back_is_posted` |
| T20 | Postgres | D | The monitor floods: an alert for every new row | M | L | Low | New: a tail younger than the cadence and 15 minutes counts as covered; one alert per change of state, deduplicated per receiver |
| T21 | B1 | S | An odd ECDSA encoding (`r || s` and DER of one signature) recorded twice | L | L | Low | One anchor per key and head (the unique index); verification by `cryptography`; a 64-byte signature is read as `r || s`, then as DER |
| T22 | Postgres | T, R | An insider deletes the oldest rows (or rewrites them) and calls it archiving | M | H | High | New (#872): without a checkpoint a deleted row is a `gap` and `row_missing`; a checkpoint is made only by an Owner in person, audited, and only from an anchor a key the factory does not hold verified while the chain was intact. Test: `test_a_checkpoint_lets_archived_rows_leave_and_the_chain_still_verifies` |
| T23 | Postgres | T, S | The insider forges a checkpoint row, or moves its hash, to start the live chain from a rewritten head | M | H | High | New: the hash comes from the anchor, never the request; every read checks the checkpoint's anchor again (number, hash, authority, proof) and reports `checkpoint_unverified`; rewriting the anchor too breaks its token or signature. Test: `test_a_checkpoint_is_taken_only_from_a_proof_the_factory_does_not_hold` |
| T24 | B1 | E, R | A webhook claim, or one authority below the quorum, is used to checkpoint | L | H | Medium | New: a claim is refused (`not verified`); the quorum must cover the number; checkpoints only increase |
| T25 | B11 | S, R | One timestamping authority colludes with the insider (a backdated token over a rewritten head) | L | H | Medium | New (#872): several authorities, each its own token over the same statement; the quorum counts distinct authorities by the certificate the token verified with, not what an answer says, so one authority alone does not make a head `verified` when the quorum is above 1. Test: `test_each_authority_anchors_every_head_and_a_quorum_needs_them_all` |
| T26 | B11 | D | A slow or dead extra authority holds up the others | M | L | Low | Each authority's anchor is its own outbox row with its own retries; a failure marks only that anchor `failed` (shown undelivered); the quorum shows `below_quorum`, the monitor alerts on the tail |
| T27 | Pack | T, I | An endpoint's answer (stored in a webhook receipt) injected into the extract's Markdown, or the extract read as proof by itself | M | M | Medium | New: the extract prints a proof field only in its own shape (base64, PEM, a tag name), never a webhook's answer body; the statement is rebuilt by the backend. The proofs are verified with the authority's certificate and the customer's key from the auditor's own records (said in the extract). Test: `test_the_trail_extract_carries_coverage_and_proofs_an_auditor_checks_alone` |
| T28 | Pack | R | Archived rows are lost: the live chain verifies, the history does not | M | M | Medium | Residual, procedural: the archive, the key and the anchors' exports are kept read-only before rows leave (`docs/OPERATIONS.md`); the checkpoint's audit row records the rows it verified |

**Residual risk.** The backend's own coverage check reads the anchors, the
pinned certificate and the customer keys from the database it is protecting,
so an insider who controls the database and the deployment can make that
report say anything; what they cannot do is make the authority's token or the
customer's signature verify with keys taken from outside the factory. The
external verification above is the control; the in-product report is an aid.
A webhook anchor's evidence is only as good as the customer's copy. A git tag
is signed by a key the daemon can reach: an attacker who controls the
backend can already run commands on a `host`-mode daemon's computer (B3,
known gap) and could use the key from there; the key in an agent or a
hardware token, and the tags pushed to a remote the factory cannot write,
narrow that. A tag left only in the local repository is as safe as that
repository. The monitor reads the same database as the report: it catches a
broken anchoring or a careless rewrite, not an insider who also controls it.
A checkpoint lets rows leave the table: the product cannot tell an archive
kept from an archive lost, so keeping it is the operator's (T28). The
extract's proofs are as good as the keys an auditor checks them with; a
certificate or key printed beside them is the factory's record. The owner
accepts these.

## Designed, not built

- **Pushing the tags** under the forge policy: the customer's own job pushes
  them today.
