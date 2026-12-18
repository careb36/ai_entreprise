# Contributing to La Fabrique

La Fabrique is an open-source (Apache 2.0) multi-agent orchestration platform: a React web
app, a FastAPI control plane, and LangGraph-based sprint orchestration with
first-class observability.

This document is the single source of truth for **proposing, reviewing, and
merging changes** — for humans and for AI agents. If you are an agent, read
§2 and `AGENTS.md` before you open a PR.

- Normative: `CONTRIBUTING.md`, `SECURITY.md`, `CODEOWNERS`, accepted ADRs.
- Precedence: `SECURITY.md` > accepted ADR > `CONTRIBUTING.md` > tooling default.
- Questions: open a `question` issue or ask in `#fabrique-eng`.

---

## 1. Who does what

| Role | Responsibility | Merge authority |
|------|----------------|-----------------|
| Product Owner | Sprint scope, acceptance criteria, prioritization | No |
| Architect | System design, contracts, ADRs, cross-cutting review | Yes (design areas) |
| Scrum Master | Sprint flow, status hygiene, unblocking, escalation | No |
| Security | Threat model, secrets, dependency & data-handling review | Yes (security-sensitive) |
| Developers | Implementation, tests, observability | Yes (own area, after review) |
| QA | Verification against acceptance criteria | No |
| AI agents | Draft specs, implement, review, verify, merge — per `AGENTS.md` | Yes (any PR, head green only) |
| Human Owner | Ownership, escalation, final call | Yes |

---

## 2. Non-negotiables

1. **No secrets in the repo.** Ever. Use the secret manager. Install the
   pre-commit hooks (`CLAUDE.md`, Local git hooks): gitleaks scans the staged
   changes with `.gitleaks.toml` before each commit, and CI scans every commit
   of a pull request again (`security-scan.yml`, `secrets-pr`). A key that
   reached a commit is compromised even if a later commit removes it: rotate
   it (`docs/OPERATIONS.md`, Rotate keys).
2. **Third-party IP.** Do not paste code, prompts, or designs from La Fabrique into
   third-party tools without Security sign-off. No new dependency without
   Security review.
3. **`main` is always releasable.** Nothing merges to `main` with a red pipeline
   or a failed `scripts/land.sh` check.
4. **Every change traces to an issue.** PRs without a linked issue are closed.
5. **Agents merge pull requests** — their own and each other's — once every
   check on the head commit is green. No PR waits for a human signature. What
   still does not happen: merging a red or still-running head, merging a head
   that moved after it was verified, or weakening branch protection to force a
   merge through. With local landing (section 4) the same holds of
   `scripts/land.sh`: nothing lands on a failed or interrupted check, a
   `main` that moved is merged and checked again, and nobody edits the script
   or sets `LAND_OWNER` to force a change through.
6. **Tests and observability ship with the change**, not after it.

### Licensing of contributions

La Fabrique is released under the [Apache License 2.0](LICENSE). By opening a
pull request you agree that your contribution is licensed under the same terms
(inbound = outbound, no separate CLA). Only contribute code you have the right
to submit: no copied code from a project whose licence is incompatible with
Apache 2.0, and keep third-party notices intact. A new runtime dependency must
be under a licence on the allowlist in `scripts/licence_scan.py` (the
`licences` job fails otherwise); an exception goes in
`.github/licence-exceptions.txt` with a reason and a review date, and the pull
request says who accepted it.

### Security onboarding

Before your first pull request, person or agent, read:

1. `SECURITY.md` §10 (the review checklist) and §11 (the secure coding rules).
2. The design rules in `docs/POSITIONING.md`: a claim and an observation never
   share a field, an agent's report of its own test run is a claim, and a hash
   or signature is never accepted from the party being recorded.
3. The skills in `.claude/skills/`: `threat-model` before a design that adds
   an endpoint, a NATS subject, a role, a tool or anything else that crosses a
   trust boundary; `sdl-review` before a pull request that touches
   authentication, secrets, the daemon, CI or dependencies.
4. The lessons this repository has already paid for, in `SECURITY.md` §17.3
   (for example #39: a hash that proved a decision was taken from the request
   body, so the caller wrote its own proof).

Accepted risks are in the exception register, `SECURITY.md` §17.1; a new one
is added there, and the owner accepts it in the pull request.

---

## 3. Local setup

See [`README.md`](README.md) — Installation for the full stack and the
workspace daemon. Per-project commands (backend tests, frontend gates, lint)
are in [`CODING_STANDARDS.md`](CODING_STANDARDS.md) and [`AGENTS.md`](AGENTS.md).

---

## 4. Branches

| Branch | What it is | Who merges into it |
|--------|-----------|--------------------|
| `main` | The web product, and the default branch | An agent or a person, once `scripts/land.sh` passes on the merge (rule 5) |
| `main_meta`, `develop_meta` | The Glassroom VR entry for the Meta VR Start Developer Competition (`vr/`) | As for `main` |
| `archive/*` | Old lines of work kept for reference; nothing merges into them | Nobody |

Work is trunk-based: one branch cut from `main`, landed on `main` with a
merge commit rather than a squash so the history keeps its shape.

**A branch is landed locally once `scripts/land.sh <branch>` passes** (issue
#728). The script merges `main` and the branch in a clean worktree (a merge,
never a rebase), runs `scripts/check.sh full` on that exact merge commit, and
only then fast-forwards local `main` and writes a verification record
(`.git/fabrique/verifications/<sha>.json` and a note under
`refs/notes/verification`). `scripts/land.sh --push` mirrors `main` and the
notes to GitHub, which is a backup and a place to read history, not the gate.
A pull request is still welcome for review and discussion, but it is no longer
what lets a change into `main`; the passing landing is. The record is a claim
by the machine that ran it, and `scripts/land.sh --verify <sha>` on another
machine, or CI after the push, is what confirms it. A change to a protected
path (`backend/app/services/contracts/protected_paths.py`) is landed by the
owner (`LAND_OWNER=1`, a guard against mistakes and not a security boundary).
The details are in `docs/OPERATIONS.md`, Landing locally. Until the owner
applies `docs/archive/design/LOCAL_LANDING.md`, branch protection on GitHub still
applies to `main`, and a landing whose push GitHub refuses goes in by pull
request as before.
There is no `develop` integration branch — it only ever mirrored `main`, and it
was retired on 2026-10-29 along with the release pull request it existed for.
`archive/develop-2026-05-02` keeps the `develop` of May 2026, whose useful work
`main` had already rewritten. `main` carries none of `vr/`.

Each pull request records its change as one new file,
`changelog.d/<issue>-<slug>.md`: the first line is the Keep a Changelog
section (`Added`, `Changed`, `Deprecated`, `Removed`, `Fixed` or
`Security`), the rest is the entry as it will read under it
(`changelog.d/README.md` has the format and an example). Leave
`CHANGELOG.md` itself alone: two pull requests never write the same
fragment, so they never conflict, where a shared line at the top of the file
made every merge into `main` conflict with every open pull request (issue
#731). `python3 scripts/check_changelog.py` checks the fragments (it runs in
`scripts/check.sh` and the backend tests), and `python3
scripts/release_notes.py unreleased` prints the unreleased changes with the
fragments folded in. The fragments are collected into `CHANGELOG.md` when a
release is cut; releases are `vX.Y.Z` tags on `main` (`docs/OPERATIONS.md`,
Releasing).

---

## 5. Schema migrations

The database schema is versioned with Alembic (`backend/alembic/`). The
backend starts only on a database at the migrations' head: the container's
entrypoint runs `alembic upgrade head` before uvicorn, the e2e does the same,
and a backend run by hand needs it too (`cd backend && alembic upgrade head`,
or `DB_AUTO_UPGRADE=true` for a local database). A database behind head
stops the start with both versions in the error; nothing patches it in place.

To change the schema:

1. Change the model (`backend/app/models/`).
2. Write the migration from the difference, against a database at head:
   `cd backend && alembic revision --autogenerate -m "what changes"`
   (`ALEMBIC_DATABASE_URL=sqlite:////tmp/x.sqlite` works for this; the
   first migration is the baseline every database converges to). Read the
   generated file: autogenerate misses renames and data moves, and a column
   added `NOT NULL` to a table with rows needs a default or a backfill.
3. Write the `downgrade` too; a migration that cannot be undone says so and
   why, and raises (the baseline, `0001`, does: there is no schema before it,
   so going back means restoring a backup).
4. Check that the models and the migrations agree: `alembic upgrade head &&
   alembic check` on a fresh database. CI runs this on a SQLite file
   (`backend-tests.yml`) and the e2e on Postgres; both fail on a difference.
5. Add the migration to the pull request with the model change. Never edit a
   migration that has merged; write the next one.

`vector_memory` is created by `db/init-db/init.sql` (it needs pgvector) and
the migrations leave it alone.

---

## 6. Removing or narrowing an input

An **input** is a value that La Fabrique reads from a writer upgraded on its
own: an environment variable or `.env` line, a company setting stored in the
database, a company export file, a request field the backend sends the
daemon (or the daemon receives from an older backend), a stored workflow
definition, a persisted record. An **old value** is one that a released
version accepted and that a change stops honouring: the change removes or
renames the field, narrows the values it accepts, makes it required, or
starts refusing unknown fields. The writer is out of reach (a person's
`.env`, a file exported last month, a daemon not yet upgraded), so the
change cannot update it.

For each kind of old value, compare what the released version did with it
against what happens when the new version ignores it. Each falls into one
tier, and the tier fixes the outcome:

| Tier | The old value... | The new version |
|---|---|---|
| **No effect** | behaved as if the field were absent: an empty list, `false` where off was the default, the old default written out | accepts it and says nothing; it never fails on it |
| **Lost effect** | asked for something that no longer happens, and nothing it prevented happens now | accepts it and tells the writer once (a startup warning, an entry under `skipped`, a field of the reply) |
| **Must not be ignored** | switched something off, forbade an action or set a limit, so ignoring it lets that happen; or the program cannot run correctly without it | does not run as if it were absent: it refuses the value, the entry, the request or the start, and names the cause and the replacement |

Classify by effect, not by form: `0`, `false` and `""` have an effect when the
released version treated them differently from an absent field. An old value
that a replacement can express is converted where it is read, and its effect
is kept. Refuse as little as covers the effect: one entry or one request
before the whole import or the whole start, and say why when it must be more.

In La Fabrique:

- **Environment variables** (`backend/app/config.py`). The settings refuse an
  unknown key in `.env`, so a removed setting stays declared and unread: a
  no-effect line must not stop the backend. One whose value lost an effect
  is also listed in `backend/app/removed_settings.py`, which names it at
  startup (the console assistants' settings, issue #750); one whose value
  never did anything is not (`OPENPROJECT_TOKEN_DEV`). The janitor names
  `RETENTION_GLASSROOM_DAYS` only when it is a positive number of days: `0`
  deleted nothing, so it had no effect (`backend/janitor/retention.py`). A
  renamed setting reads the old name when the new one is unset and warns
  (`AUTOPILOT_MAX_REWORK_CYCLES` for `MAX_REWORKS`). A removed setting that
  switched a safety check off or set a cap is refused at startup with its
  replacement, never dropped.
- **Company settings** (`companies.*`). A stored value that a narrowed check
  no longer accepts is rewritten by the migration that narrows it, or kept
  on the strict side (a lower limit, the safer mode). Dropping it falls back
  to the deployment's value, which can lift a company's limit. The company
  limits are the model (`services/contracts/company_limits.parse`, issue
  #925): an out-of-range value is clamped to the nearest allowed value that
  is not looser than it, a malformed one to the strictest allowed, and each
  clamp is logged once and shown under `adjusted` by the `GET`.
- **The company export format** (`la-fabrique.company-export/1`).
  `services/management/company_import.py` is the model: an empty value of a
  field it does not take is ignored, a value with an effect is listed under
  `skipped` with the reason (`NOT_FROM_A_FILE`), and the autonomous level is
  narrowed to assisted and listed. A field the exporter stops writing is
  still read from older files in the same way; a file whose meaning changes
  takes a new format version, and the importer refuses a format it does not
  know.
- **The daemon protocol** (`vscode-daemon/protocol/PROTOCOL.md` §7). A
  reader ignores a field it does not know, which is right only for a field
  with no effect or a lost one. A request field that restricts something
  fails closed when missing or unknown (`forge_policy`, §5.3; the sandbox
  floor, §5.2), and a field whose old values change meaning takes a new
  protocol version.
- **Workflow definitions** (`docs/WORKFLOWS.md` §7.3). A pinned definition
  the engine can no longer run blocks the task for a person; the engine
  never runs part of it or falls back to the built-in.

The pull request states the tier of each kind of old value and how the writer
learns of it; a lost effect or a refusal is a breaking change, recorded under
`Removed` or `Changed` in its changelog fragment (Semantic Versioning 2.0.0).
The rule follows DeepSeek Harness's guideline G.9, "After changing an input,
classify each old value by its effect" (MIT): with enough writers, some
depend on every observable behaviour of an input (Hyrum's law), so whether a
field is present never decides alone. Whether a value had an effect takes
judgment, so review enforces it; `backend/tests/test_prompt_sections_off.py`
checks that every name in `REMOVED_SETTINGS` stays declared.

---

## 7. Writing documentation

Short and current beats complete. A document says what a reader needs to act:
how to run, what the rule is, where to look next. It does not restate the code.

- **One home per fact.** Link to it; do not copy it.
- **The code describes itself.** What a test covers is its module docstring;
  what a module does is its docstring; a document points to them.
- **No history in reference docs.** How something came to be belongs in the
  commit, the changelog fragment or an ADR.
- **Prefer a command or a table to a paragraph.**
