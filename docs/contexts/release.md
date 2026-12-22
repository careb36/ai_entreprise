# The release context

What leaves the factory once accepted: publishing a branch, merging locally, a
sprint's integration and its review, undoing a delivery. Read this before
changing `backend/app/services/release/`; each module's docstring has the
detail.

- **Folder:** `backend/app/services/release/`
- **May import:** [contracts](contracts.md), [platform](platform.md), [tasks](tasks.md), [models](models.md), [evidence](evidence.md), [workspace](workspace.md), [planning](planning.md), [loop](loop.md).
- **Interface:** `delivery_undo`, `git_publish`, `integration`, `integration_review`, `local_merge`, `protected_merge`, `self_change`.
- **Modules:** `audit_tag`, `auto_publish`, `base_sync`, `conflict_metrics`, `conflict_resolution`, `delivery_undo`, `folder_check`, `git_publish`, `git_setup`, `integration`, `integration_baseline`, `integration_checks`, `integration_events`, `integration_jobs`, `integration_publish`, `integration_queue`, `integration_review`, `integration_state`, `local_merge`, `project_folder`, `protected_merge`, `resolution_accept`, `resolution_edit`, `review_sync`, `self_change`, `suite_baseline`, `suite_report`, `workflow_runs`.

## How it works

Release starts when the loop has closed work, through an event, never from
inside the loop. When a sprint closes, the task worker emits `sprint.closed`;
`integration_jobs.py` records a `running` integration and asks the daemon to
merge the done task branches into `fabrique/sprint-<id>` and run the suite.
When that integration passes its suite and the company's `forge_policy` is
`publish`, `auto_publish.py` opens it as a draft pull or merge request on its
own; otherwise a person publishes it. Either way a person reviews it, then
merges it locally or on the forge. Every git operation runs on the daemon; the backend records what
the daemon observed.

## Rules

- Nothing leaves the computer for a forge unless the company's
  `forge_policy` allows it (`none` by default, then `fetch`, then `publish`),
  capped by `FORGE_POLICY_MAX`. The backend refuses with `forge_disabled`, and
  the daemon checks again on its own. The local merge, the integration and its
  diff never contact a remote.
- A local merge into the base branch is a release: `sod.enforce` runs before
  the daemon is asked, so the person who started the sprint does not merge or
  approve its work (403, audited `sod_refused`), unless the request carries
  an emergency reason and it goes through as an emergency change another
  person approves after the fact (issue #831). Design:
  [`SEGREGATION_OF_DUTIES.md`](../archive/design/SEGREGATION_OF_DUTIES.md).
- A diff is never the client's: the backend asks the daemon and computes
  `diff_sha256` from the per-file hashes. Review words are claims; commit,
  merge base and hashes are observations.
- In a published request, files are listed as the daemon read them back; a
  producer's diff or summary is marked as a claim.
- Merging a self-improvement cycle's work, or a protected path, needs a
  signed-in Owner: never the Manager agent, an API token or a Manager.

## Components

### Publishing and merging

- `git_publish.py`: publishes a task's branch as a pull or merge request
  through the daemon, with the person's own credentials; the description is the
  run's evidence. `require_forge` holds the forge policy.
- `auto_publish.py`: after a closed sprint's integration ends `tests_passed`,
  publishes it as a draft with `integration_publish.publish_spec`, as
  `La Fabrique, after the sprint closed` (audited `system:auto_publish`). A
  DevOps agent on the team adds its account (what changes, how to test it,
  risks) under a heading that names it a claim; it reads only the platform's
  record. Why a request did not open is kept in `details["auto_publish"]`.
- `local_merge.py`: merges a task's or the integration's branch into a local
  base branch, with no remote. A conflict changes nothing.
- `review_sync.py`: brings a published request's comments back as
  `ReviewComment`s, never duplicated. What the forge said about each thread
  (issue #920) is kept in its own fields, apart from a person's `resolved_at`:
  `external_resolved` (resolved there: no review carries it as rework),
  `external_outdated` with `external_anchor_commit` (carried at the line it
  was written on, marked outdated, never moved onto today's code) and
  `external_author_type` (`bot` or `user`: a bot's comment is kept, labelled
  as the bot's). A daemon that does not send them leaves them empty, which
  keeps the earlier behaviour.
- `project_folder.py`: a company's folder in Settings (issue #966): read, checked
  by the daemon, and changed by a Manager, audited `project_folder_changed`. A
  change is refused while a sprint runs, a paused one has a task in progress or
  an integration runs, and asks for `leave_open_work` when unfinished sprints
  have work in the old folder: their branches and worktrees stay there, and
  nothing moves or deletes them. It drops the base branch and the install
  records of the old folder. `POST /v1/discover_team` with a `company_id`
  follows the same rules.
- `git_setup.py`: sets the Git workflow from what the daemon observed in the
  folder (`git.is_repo`), never from what the request says.

### The forge policy and the base

- `folder_check.py`: what the New company form may learn about a folder's git
  before the company exists. Restricted callers, rate-limited, audited, and the
  answer limited to branch names, flags and counts.
- `base_sync.py`: fast-forwards the company's local base from its remote,
  under the forge policy, at creation or later from the settings. What the
  daemon observed is recorded as `base_sync_observed`. A refusal never stops a
  company's creation.

### A sprint's integration

- `integration.py`: orders the task branches by dependency and integrates them
  with real git on the daemon, as a queue (`integration_queue.py`, #781): a
  branch that conflicts is skipped and the rest still merged, except the
  branches that build on it (the request's `depends_on`, transitively); a
  conflict the daemon resolves by rule (identical sides, union of changelog
  fragments and JSON keys) is committed and kept in `details["resolved"]`, and
  so is one whose lock file the daemon regenerated in the sandbox, with what
  it observed (`contracts/lock_files`, issue #1014); a lock file left to a
  person gives the row's `details["reason"]`.
  The first conflict stays the row's `conflict` (its report carries each
  conflicted file's base, ours and theirs; a resolution goes through the
  daemon's verified `workspace.git.resolve`); every conflict is in
  `details["conflicts"]` and the skipped branches in `details["skipped"]`
  (task state `skipped`). Running it again only moves forward and picks the
  skipped branches up. One integration of a sprint runs at a time across
  replicas, and the suite runs in a worktree pinned to the integrated commit.
  That worktree is under `.git/fabrique-worktrees/`; the sandbox mounts it at
  `/workspace`, and a host run says it ran under `.git`, where Vite and Vitest
  refuse the project's files (issue #782, [workspace](workspace.md)).
- `conflict_resolution.py`: when an integration stops at a conflict, asks the
  DevOps agent (the prompt and the reading of its answer are
  `contracts/conflict_prompt`, which the loop also uses on a task's own
  branch) for the text of each conflict region (or a refusal; never a lock
  file's, which the daemon regenerates afterwards) and hands
  it to the daemon's `workspace.git.resolve`, which commits only when no
  marker is left, each file parses, the text outside the regions is git's
  merge byte for byte, no test either side holds is lost and both sides'
  added lines are kept. DevOps may name a line it drops, with a reason; when
  the daemon observes that every lost line was named and every other check
  holds, the attempt is `needs_person` and nothing is committed. Each attempt
  is kept in `details["resolutions"]`: what DevOps proposed as `claim` (each
  region's text, capped at `CLAIM_MAX_CHARS`, and the named drops) and the
  daemon's report as `observed`, never in the same field. Anything but a
  commit leaves the conflict to a person, who sees the proposal beside the
  checks on the sprint page. At most `MAX_PER_SPRINT` attempts per sprint.
  The company's active procedures for this work (role `ConflictResolver`,
  `resolver_procedures`) open the prompt, and the note names them
  (`procedures`); `loop/worker/resolver_round` keeps or reverts each on the
  conflict metrics. Design and threat model:
  [`design/merge-conflict-resolution.md`](../design/merge-conflict-resolution.md).
- `conflict_metrics.py`: a company's conflict metrics, read from its
  integration rows only (`GET /v1/companies/{id}/integration/conflict_metrics`):
  conflicts per sprint (distinct task branches git could not merge), the share
  resolved without a person (a committed DevOps resolution or a deterministic
  one in `details["resolved"]`), and committed resolutions `held` (the
  sprint's next settled integration waits for a person), `kept` or
  `awaiting`. Reverts: each later integration sends the committed
  resolutions' commits and the daemon answers whether each is still in the
  branch's history or a later commit reverts it (`details["ancestry"]`);
  `reverted`, `in_history` or `unobserved`, never guessed. The computation
  itself is pure, in `contracts/conflict_counts` (the procedure round reads
  it too); this module reads the rows and keeps the ancestry answer.
- `integration_checks.py`: the checks on the merged tree, each an
  observation (#781 point 4): the suite, and the folders' `lint` and
  `typecheck` run at the integrated commit and judged on the files the
  daemon saw the sprint change (`changed_files`). A failed type check or
  lint with a passing suite is `checks_failed`, which waits for a person like
  `tests_failed`; `summary` is what the sprint page shows beside DevOps's
  resolution. An error only in files the sprint did not change fails it when
  the same check at the base did not have it (`integration_baseline`).
- `integration_baseline.py`: when a static check at the integrated commit
  exits with errors only in other files, runs the same command, folder and
  sandbox in the daemon's detached worktree at the base (`base_worktree`,
  `workspace.git.integrate` with `baseline`), keys each output line that
  names a source file without its line and column numbers, and keeps the
  base run on the record (`baseline`: commit, command, exit status, output
  hash, `new_errors`, `no_new_errors` or `unverifiable`). A new error in a
  file the sprint did not change fails the check; a base that could not be
  checked leaves them noted only.
- `suite_baseline.py`: the project's test command at the integrated commit
  beside the same command at the base, by failing test id (#781 point 4).
  When it exits 1 and is one pytest run (`single_pytest`), the daemon's
  JUnit report is read (`suite_report`) and the command runs again in
  `base_worktree`. As SWE-bench grades FAIL_TO_PASS and PASS_TO_PASS: a
  failing test that passed or did not exist at the base (`new`), one that
  failed there too but is defined in a file the sprint changed (`own`: every
  file a conflict or a resolution touched is among them), or a test that
  passed at the base and not here (`not_passing`) keep `tests_failed`; only
  failures the base had, in files the sprint did not change, are excused
  (`only_base_failures`, the integration reads as tested and names them).
  Anything else is `unverifiable` and the exit status decides, as before.
  The record keeps each report's sha256, size and counts, never its cases.
  A suite that exits 0 is compared too: a test that passed at the base and is
  skipped (`skipped_here`) or did not run (`missing_here`, unless it passes
  under the same name elsewhere) gives `tests_lost`, said on the integration
  and in the pull request's body; the status stays the suite's, since each
  such test already held its own delivery for a person. The base's suite so
  runs in every integration whose command is one pytest run. A suite that
  exits 0 without one passing test is `untested` (`evidence/test_counts`).
- `suite_report.py`: decodes the daemon's `test_report` (base64, gzip
  inflated within 16 MiB), hashes the bytes it inflated and reads each
  `<testcase>` with `expat`, every DTD and entity refused before expansion.
- `resolution_accept.py`: a Manager accepts a `needs_person` resolution
  (`POST /v1/sprints/{id}/integration/{integration_id}/resolutions/{n}/accept`):
  only the latest integration's, while it still waits on that conflict, and
  only when the proposal was kept whole. `sod.enforce` holds it as
  `ACCEPT_HELD` with the sprint's starter as requester (an emergency reason
  as for a release). The proposal is resent with the lines the daemon showed
  dropped (`accept`); the daemon commits only when it drops exactly those.
  The note keeps DevOps's status and gains `accepted` (who, when, the rule's
  outcome, the daemon's report), audited `conflict_resolution_accepted` or
  `conflict_resolution_accept_failed`; the route then integrates again under
  the sprint's lock. The SoD report lists the acceptance as an approval.
- `resolution_edit.py`: the person may edit the held proposal first (the
  same route, body `edit`: each region's text and the lines the edit drops,
  with a reason). Only DevOps's files and regions, kept whole. The edit is
  the person's claim, kept on `accepted` as `edit` with a hash the backend
  computes; the daemon checks it from the start (`accept.edited`) and
  commits only when it drops exactly the lines the person named. The audit
  entry names the editor and the acceptor and carries the edit's hash.
- `integration_jobs.py`: the job that survives a restart; after a closed
  sprint's integration, `resolve_and_retry` integrates again while DevOps's
  resolution is committed; `retry_loop` retries
  `pending` integrations.
- `integration_publish.py`: publishes the integration as one request, pinned to
  its commit and refused when the remote base has commits the branch lacks.
- `integration_state.py`: `integrating`, `integrated`, `failed` or `none`
  beside a sprint's `status`, read from its latest integration.
- `integration_events.py`: each task's part in the integration as a task
  event; the task's status does not change.
- `workflow_runs.py` (issue #829 slice 8, [`WORKFLOWS.md`](../WORKFLOWS.md)
  §7.11): the steps of an after-done or sprint workflow the loop pinned, in
  the plan's order, under a lease (a conditional update), each recorded on
  its run with the platform's outcome: `integrate` (the close's integration,
  finished once settled), `publish` (the integration's draft request through
  `auto_publish`, or after done the task's latest verified run through
  `git_publish`, under the forge policy, never a commit already published)
  and `notify` (queued by the webhook's watcher). A daemon that does not
  answer leaves a step pending for the next sweep (`worker`, every 30 s). A
  step's outcome never moves a task. With nothing bound to the sprint's
  close, `integration_jobs` calls `auto_publish` as before.

`conflict`, `tests_failed`, `checks_failed`, `incomplete`, `pending` and
`error` wait for a person in the inbox.

### A person's review of the integration

`integration_review.py`: the integration is reviewed as a run is
([loop](loop.md#reviews-of-a-run)), published or not. A Manager comments on
lines of the daemon's diff and submits `comment`, `approve` or
`request_changes`. Only the latest integration may be reviewed. An approval is
held to segregation of duties, and an integration stopped at a conflict or
whose suite failed cannot be approved.

With `integration_review_required` on (an Owner's choice), the local merge is
refused unless the latest decision is an `approve` of the integration's
commit. A published integration is decided by the forge's own review; nothing
is posted there.

### Protected paths at the merge

`protected_merge.py`: for a company with `protected_paths_enabled`. Before
the integration merge, the daemon's diff is matched against
`evidence.protected_check.patterns_in_force`; what tasks declared is never
read. A match merges only when a signed-in Owner's approval names every
matched path and was made on the current `diff_sha256`. Otherwise the merge is
a 409, audited `integration_merge_refused_protected_paths`. A truncated diff,
a missing path list or a disagreement between the list and the parsed patch
also refuses. Design: [`rsi-loop.md`](../design/rsi-loop.md) §3.3.

`self_change.py`: `require_owner` refuses (403, audited
`self_change_merge_refused`) the merge of a self-improvement cycle's
integration or task branches unless the merger is a signed-in Owner.

### Undoing a delivery

`delivery_undo.py`: undoes a task's delivery for a company without the Git
workflow, from a snapshot the daemon keeps in a separate store, never the
project's `.git` (after opencode's snapshots). All or nothing: a file changed
since the delivery is a 409 and nothing is touched. A second undo is refused.
Files only; the task's status stays. A delivery on a Git branch is refused
(discard the branch instead).

### The audit chain's head as a signed tag

`audit_tag.py` (issue #830): on `sprint.closed`, for a company whose Owner
turned `git_tag` on, the chain's head is sent to the daemon as
`workspace.git.tag`, in the background. The daemon signs an annotated tag
`fabrique/audit/<seq>` whose message is the anchor statement, with the SSH
key the customer's git config names in `fabrique.auditSigningKey`, and never
moves, replaces, deletes or pushes a tag (PROTOCOL.md §5.14). The backend
records one anchor through `audit_anchors.record_git_tag`. The anchor is
`verified` only once the tag's id has been recomputed from its bytes, its
message is the statement and its signature verifies with a key the Owner
registered. Otherwise it is `failed` with the reason (`not_configured`, a
daemon that did not answer, refused or does not announce the subject, a bad
signature) and covers nothing. Design:
[`AUDIT_ANCHORS.md`](../archive/design/AUDIT_ANCHORS.md).

## See also

- The Git workflow and the workspace routes: [workspace](workspace.md).
- The forge policy setting and protected paths flag: [platform](platform.md).
- Settings (`FORGE_POLICY_MAX`, `INTEGRATION_MAX_CONCURRENT`, `INTEGRATION_RETRY_SECONDS`): [configuration](../CONFIGURATION.md).
- Self-improvement cycles and the Manager inbox: [management](management.md).
- How the context was moved into its folder: [the migration record](../architecture/MIGRATION.md#step-12-release).
