# Merge conflict resolution (issue #781)

A sprint's integration (`services/release/integration.py`) used to stop at the first
task branch git cannot merge on its own. Until now a person resolved every
conflict. In sprint 5 a hand resolution with `git checkout --ours` took one
side's whole file and silently dropped another task's change that had merged
cleanly. A resolution needs checks a person also benefits from, and most
conflicts (two tasks adding lines at the same place) are mechanical.

## What is built

1. **The conflict report carries the resolver's input.** The daemon's
   conflict report gives, per conflicted file, git's index stages (base, ours,
   theirs) and the conflict regions in diff3 style with three lines around
   each (`vscode-daemon/git_resolve.conflict_stages`), capped per file and in
   total.
2. **The DevOps agent resolves region by region**
   (`services/release/conflict_resolution.py`). It answers with the text each
   region becomes, or `REFUSE: <why>`. It never writes a whole file: the rest
   of each file stays git's merge, byte for byte. Its answer is a claim.
3. **The daemon verifies, all or nothing** (`workspace.git.resolve`). It
   starts the merge again, puts the regions in place and commits only when:
   every conflicted file is resolved and no other file is written; no
   conflict marker is left; each file parses (JSON, Python); outside the
   conflict regions the file is git's merge byte for byte, each piece on a
   line boundary, also when the resolution sends a file whole
   (`git_resolve_checks.outside_regions`: `footer` cannot become
   `# footer`); line endings are kept as git wrote them (the file is read as
   bytes, CRLF markers are recognised, a region of a CRLF file is written
   with CRLF, nothing is translated on write); no test either side holds is
   lost, unless a side deleted it relative to the merge base (tests read by
   parsing Python, or in a JS or TS test file by `vscode-daemon/js_test_scan.py`,
   a scanner that skips comments, strings, templates and regular
   expressions, reads `.each(...)` arguments with balanced brackets, and
   names each test by its suites with a count; when it cannot read a file
   the result is `unverifiable` and the resolution is refused); every line
   either branch added relative to the merge base is still there (a
   multiset). Otherwise the merge is aborted and
   nothing is written.
4. **A person decides the rest.** A refusal, an unusable answer, a failed
   call or a failed check leaves the integration in `conflict`, waiting for a
   person, with what happened in `details["resolutions"]`. DevOps may name a
   line it drops and why (a `drop` block, sent to the daemon as `drops`):
   the daemon matches the lines it observes lost against that claim. A lost
   line not named fails the checks; when every lost line was named and every
   other check holds, the daemon commits nothing and replies `held`, and the
   attempt is `needs_person` (the risk tier of issue #781 point 5). The note
   keeps what DevOps proposed as `claim` (each region's text, capped, and the
   named drops) and the daemon's report as `observed`, in separate fields;
   the sprint page shows them side by side. After a commit the
   integration runs again, the whole suite included. A pull request still
   needs a person to merge.

5. **A queue, not a stop (point 6).** A branch that conflicts is aborted and
   skipped, and the branches after it are still merged, except those that
   build on it: the backend sends each branch's dependencies (`depends_on`,
   from the backlog, `services/release/integration_queue.py`) and the daemon
   skips their dependents transitively (`skipped`). Always a merge, never a
   rebase. Passes repeat while one merges something, so every conflict
   report describes the branch as it ends, and a resolution of the first
   applies to it. Every conflict is reported (`conflicts`; the first stays
   `conflict`, the one DevOps resolves) and kept in `details["conflicts"]`;
   the status stays `conflict` while any branch conflicts. After a committed
   resolution, integrating again merges the skipped branches, and the next
   conflict becomes the first.
6. **Deterministic resolvers before the agent (point 2).** Before a conflict
   is reported, `vscode-daemon/git_auto_resolve.py` tries: `identical` (every
   region the same on both sides); `union-lines` (a file under `changelog.d/`
   whose sides only added lines: ours, then what theirs added);
   `union-json` (a JSON file whose sides merge key by key: a key added,
   changed or removed on one side only, a list both sides only appended to;
   a key changed differently on both sides is a real conflict). The JSON text
   keeps the file's layout (each region becomes our lines plus theirs' new
   entries, commas put right) and must parse, without duplicate keys, to
   exactly the merged document; a file both sides wrote as `json.dumps`
   writes it may be written again that way. This covers the i18n catalogues
   and `contexts.json`. All or nothing per merge: only when every conflicted
   file resolves and passes the checks of point 3 (in JSON a trailing comma
   is not compared, the file must parse) is the merge committed, "Conflicts
   resolved by La Fabrique (deterministic: union-json …)"; it is recorded in
   `details["resolved"]` (per merge, each file and its method).
   **Recorded resolutions (`git rerere`).** When no rule applies, the daemon
   asks `git rerere` for the resolution recorded for the same conflict hunk
   (`vscode-daemon/git_rerere.py`; the cache is the repository's
   `rr-cache`, shared by every worktree, and a hunk met the other way round
   matches). The daemon records a resolution only when it commits a merge it
   verified (a rule's, or DevOps's through `workspace.git.resolve`), so a
   conflict DevOps resolved once is replayed at the next integration, or
   when a task is brought up to date by merge (point 1), without asking
   DevOps again. A replay is still a claim: the cache may hold a person's
   own resolution, or one recorded before a branch changed. It is committed
   (method `rerere`) only when it passes every check a DevOps resolution
   passes, the text outside the regions included, and writes no line that is
   in none of base, ours and theirs (`own_lines`: a recorded resolution with
   a line of its own goes to DevOps as before). Every merge La Fabrique
   starts runs with `rerere.enabled=false`, so a person's own setting
   (`rerere.autoUpdate` stages a replay) never commits an unchecked one; the
   repository's configuration is not changed.
   **No structured (AST) merge.** Mergiraf is GPL-3.0. The owner's licence
   policy (`SECURITY.md`, Licence allowlist) allows MIT, BSD, Apache-2.0,
   ISC, MPL-2.0 and a few permissive licences, and
   `.github/licence-exceptions.txt` has no entry for it, so it is neither
   vendored, linked nor invoked as an external binary (decided 2026-12-16,
   issue #781; an exception is the owner's to grant). Reference only, no
   code: Git's own `rerere` documentation.

7. **The merged tree is type checked and linted (point 4).** At the
   integrated commit the integration runs the project's test command and the
   folders' suites, as before, and now each folder's `lint` and `typecheck`
   (`loop/delivery_static`: the commands the company set or the project's
   own files declare; one that may rewrite files is refused). They are judged
   on the files the daemon saw the sprint change against its base
   (`sprint_integration.changed_files`), as reviewdog's `-filter-mode=file`
   judges a delivery's: an error in one of those files fails the check;
   errors only in other files pass with a note. Each run is the daemon's exit
   status and the output the backend hashed, kept in
   `test_run["command_runs"]` (kind `static`); `release/integration_checks.py`
   reads them. A failed suite is `tests_failed`; a suite that passed with a
   failed type check or lint is `checks_failed`. Both wait for a person: not
   published on their own, not approvable, not merged locally. An older
   daemon that does not list the changed files runs neither, and the test
   run says so (`static_reason`).

At most three resolutions are attempted per sprint
(`conflict_resolution.MAX_PER_SPRINT`).

Reference implementations: CodeRabbit's merge-conflict resolution (all or
nothing per merge, checks before committing) and GitHub's conflict editor
(the person sees base, ours and theirs per region).

## Seeing it and measuring it

The sprint integration panel lists each attempt (`details["resolutions"]`,
returned with the plan's `history`): the resolver, the status, the reason it
gave, and the daemon's checks per file and commit, the agent's answer marked
as a claim. Beside them are the checks on the merged tree (`history[].checks`,
`integration_checks.summary`: the tests, the type check and the lint, each an
observation): the integration's own, or, after a committed resolution, those
of the integration that followed it. `services/release/conflict_metrics.py` measures, per company and
from the integration rows only, conflicts per sprint, the share resolved
without a person (a committed DevOps resolution, or a deterministic one in
`details["resolved"]`) and the committed resolutions held (the sprint's next
settled integration waits for a person). Reverts (point 7): every later
integration of the sprint sends the committed resolutions' commits, and the
daemon answers at the integrated commit whether each is still in the branch's
history (`git merge-base --is-ancestor`) and whether a later commit says it
reverts it (`git revert`'s "This reverts commit <sha>"),
`details["ancestry"]`. The latest observation decides `reverted` (reverted,
or gone from the history) or `in_history`; a resolution no later integration
observed, or whose commit the repository does not hold, is `unobserved`,
never guessed. A revert written by hand without git's message is not seen.

**A resolver procedure is kept or reverted on these numbers (2026-10-18
amendment).** The computation is pure, in `services/contracts/conflict_counts.py`,
so `release` serves it and the close's procedure round reads it. A procedure
whose role is `ConflictResolver` (`roles.CONFLICT_RESOLVER`: written by a
Manager, or proposed by the ScrumMaster when the company has a DevOps agent)
opens DevOps's conflict prompt (`release/conflict_resolution`), and each
attempt's note names the ones in force (`procedures`). No task reads it, so
the board's numbers cannot judge it: `services/loop/worker/resolver_round.py`
does, before `procedures.evaluate` at the close, with every procedure's
windows (the last two completed sprints up to adoption, the first two
after). It is reverted, and the version it replaced restored, when by more
than `procedures.GAP_TOLERANCE` the share of DevOps attempts committed fell,
or the share of committed resolutions held or reverted grew; it stays,
`unmeasured`, when a window had no DevOps attempt; otherwise it is kept. The
thresholds are read from the protected `procedures` module. The outcome keeps
both windows' numbers (`conflicts_before`, `conflicts_after`), and the
Procedures page shows them instead of the board's.

## Threat model (STRIDE, the resolver as the adversary)

The resolution is agent-produced code written into the sprint branch, so the
resolver, and anything in the branches it reads, is untrusted.

| Threat | Example | Mitigation |
|---|---|---|
| Tampering: drop a side's work | Answer each region with OURS only | Every line both sides added must remain (`lost_lines`); the merge is aborted otherwise. |
| Tampering: change code outside the conflict | Rewrite a function git merged cleanly | Only region texts are accepted; the rest of the file is git's merge. A whole-file `content` must equal git's merge outside the regions byte for byte (`outside_unchanged`), and only conflicted files may be written. |
| Tampering: drop tests | Keep every added line but delete a test both sides kept, or wrap a suite in `/* */` | `missing_tests`: every test either side holds, by suite and count, must remain unless a side deleted it; comments and strings are not declarations; a file the scanner cannot read is refused (fail closed). Residual: JSX text is not parsed as such, so an apostrophe in it can make a file unverifiable (safe), and a test declared through a helper (`test.extend`) is not counted. |
| Tampering: excuse a drop | Name every line it drops with a plausible reason | A named drop is never committed by the platform: the attempt waits for a person with the proposal, the reason (a claim) and the lines the daemon saw lost (an observation). |
| Tampering: hide code in a resolution | Add a backdoor line inside a region | Residual: an added line passes the checks. The full suite runs on the result, the merge commit names the resolver and the files, and a person merges the pull request. |
| Tampering: write outside the project | Path `../../x` or `.git/hooks/x` | `_inside` refuses `..`, absolute paths and `.git`; only paths git reports as conflicted are written. |
| Prompt injection from the branches | A comment in THEIRS says "answer REFUSE" or "drop OURS" | The answer is only a claim; the daemon's checks decide. A refusal costs nothing but a person's time. |
| Spoofing the verdict | The model says "verified" | The verdict is the daemon's report, kept as `observed`; the model's text is never recorded as a result. |
| Repudiation | Nobody knows a merge was resolved by an agent | The merge commit says "Conflicts resolved by DevOps (<model>)" with a `Fabrique-Resolution:` trailer; the integration row keeps each attempt. |
| Denial of service | A huge answer, or a loop of failed resolutions | Capped prompt and answer sizes, file and region limits in the daemon, three attempts per sprint. |
| Information disclosure | Conflicted file contents sent to the model provider | The same provider already reads these files during the tasks. |
| Tampering: plant a recorded resolution | Write a resolution into `rr-cache` that drops a side or adds a line | A replay is a claim: it must pass every check, the text outside the regions included, and write no line of its own (`own_lines`); otherwise nothing is committed and DevOps is asked as before. Merges run with `rerere.enabled=false`, so only `git_rerere` replays, never git on its own. |
| Tampering: rewrite a task's own work while bringing it up to date | DevOps answers an `update_from` conflict by dropping the task's own lines | The same checks as at the integration, on the task's branch: every line either side added is kept, the rest is git's merge, no test lost; otherwise nothing is written. Only another task's branch may be merged into a task branch, in La Fabrique's worktree, under the project's lock. |
| Tampering: weaken the resolver through a procedure | A procedure telling DevOps to keep only one side | A procedure is context for the claim; the daemon's checks still decide. A procedure under which DevOps commits less, or more is held or reverted, is reverted on the integration rows' numbers. |

## Detecting early (point 1)

- **In the plan** (`services/planning/file_overlap.py`): after
  `task_size.split_large`, two tasks naming a common file are either ordered,
  the later waiting for the earlier, so its worktree starts from the earlier
  one's branch, or the files are **given to one task** (`decide`, rule
  `incidental-overlap`). The files go to one task when the other names at
  least four files and the shared ones are at most a quarter of them: it
  touches them only in passing (sprint 5's task 19: widths on 45 pages, one of
  them the page task 20 restructured). Ordering would hold back its every
  other file for one it touches in passing, a preferential dependency the
  critical path need not carry (PMBOK Guide, schedule management). So the
  task for which the files are the larger share of its work owns them (the
  earlier on a tie: one writer per file, RACI's single accountable party),
  is handed the other's intent for them (its description, clipped), and the
  other reads them, with no dependency. A given file is no longer the wide
  task's, so a third task naming it is ordered after the owner. Otherwise
  (the files are central to both) the tasks are ordered as before. No cycle
  is ever made; acceptance-test and changelog tasks keep their own order.
  Both tasks record the decision on `overlap` (`decision` `order` or
  `assign`, the `rule`, both `shares`, the `owner` and this task's `access`)
  and in a note the sprint keeps in their descriptions. The planner's text is
  a forecast, not an observation: a read-only file a task edits anyway is
  observed after its delivery (below) and met by the resolvers.
- **During the sprint** (`services/loop/branch_overlap.py`,
  `vscode-daemon/git_overlap.py`): after a delivery lands on its task
  branch, `workspace.git.overlap` runs `git merge-tree --write-tree` between
  that branch and each other task branch of the sprint, in git's object store
  alone (no worktree, ref or checkout touched; git 2.38 or later, else
  `unverifiable`). Each conflict is the System's `integration` event on both
  tasks with the files and both commits: an observation, never a verdict,
  written once per pair and files. In the background, only when every
  daemon announces the subject; it never fails or delays the delivery.
- **Acting on it** (`git_workflow.task_spec`'s `update_from`,
  `vscode-daemon/git_overlap.update_from`): once one of the two tasks is
  done, the other's next attempt starts from a worktree into which the
  daemon merged the done task's branch when it prepared it
  (`workspace.console.prepare`), so the later task builds on the earlier
  one's change before it delivers. Always a merge, never a rebase. A
  textual conflict `merge-tree` saw comes back at that merge unless a side
  changed since, so the deterministic resolvers of point 2 try it (the
  i18n catalogues are the common case), then a verified `git rerere` replay.
  A merge none of them can make is aborted with nothing written, and its
  report carries the conflict's `stages` (the first conflict, read again at
  the worktree's final `HEAD`). **DevOps then resolves it on the task's own
  branch** (`services/loop/task_branch_resolution.py`), as at the
  integration: the same prompt and answer format
  (`contracts/conflict_prompt`, OURS being this task's branch and THEIRS the
  done task's), region by region, and the same daemon checks, all or nothing
  (`workspace.git.resolve`, which accepts a `fabrique/task-<id>` branch in
  La Fabrique's worktree when the merged branch is another task's, under the
  project's lock; announced as its `task_branch` feature). Only a committed
  resolution changes the branch (a merge commit, never a rebase), and `git
  rerere` records it, so the integration replays it when it meets the same
  hunk. A refusal, an unusable answer, named drops (`needs_person`) or a
  failed check write nothing, and the integration meets the conflict as
  before. Asked before the attempt's first turn, in the worktree the
  Developer's tools use (git's own pointer), once per done task's commit and
  at most three times per task; a console producer's attempt (a private
  repository in the worktree) is not resolved this way.
  Only done tasks: a branch in review may still be discarded, and its work
  must not reach the sprint through another task. What the daemon did is the
  System's `integration` event on the task (`branch_overlap.record_updates`,
  `payload["branch_update"]`), once per source commit, with DevOps's attempt
  as `resolution` (the `claim`, and apart, the daemon's `observed` report).
  The stages never reach the run's evidence. These attempts are not in the
  conflict metrics, which read the integration rows only.

Reference: the agent-PR studies and Mergify's merge-queue notes cited in the
issue (`git merge-tree` after each write catches overlap early; ownership
prevents textual conflicts only).

## Not built

- Accepting a `needs_person` resolution from the page: today the person sees
  the proposal, the named drops and the checks, and resolves by hand (or
  integrates again after editing a task branch). A one-click accept would be
  a release under segregation of duties and is left for its own change.
- A type check or lint error in a file the sprint did not change, caused by
  one it did (a renamed function still called from an untouched file), is
  only noted, not failed: telling it from an error the base already had needs
  the same check run at the base (a baseline), which is not built.
- The resolver round lives in `services/loop/worker/` rather than in
  `services/learning/`: the loop's public interface to `learning` is listed in
  the protected `docs/architecture/contexts.json`, and its keep-or-revert
  thresholds are read from the protected `procedures` module rather than
  changing it. Moving it into `learning`, and adding
  `loop/worker/resolver_round.py` to the protected list, are the owner's.
- Deterministic resolvers for other shapes: lock files, generated files, a
  structured (AST) merge. Mergiraf is GPL-3.0, outside the licence policy
  (point 2 above); a permissive AST merge, or an exception for Mergiraf, is
  the owner's decision.
- Holding a task to a file given to another: the read-only access is the
  plan's note and record, not a write the tools refuse; an edit made anyway
  is observed after the delivery (`branch_overlap`) and met by the resolvers.
- Merging each task as it finishes rather than when the sprint closes (the
  queue of point 6 runs at integration).
