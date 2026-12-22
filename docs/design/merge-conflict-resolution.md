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
   **Accepting a held resolution** (`services/release/resolution_accept.py`,
   `POST /v1/sprints/{id}/integration/{integration_id}/resolutions/{n}/accept`):
   a Manager accepts it in one click beside the claim and the checks. Only
   the latest integration's attempt, while that integration still waits on
   the same task branch, and only when the proposal was kept whole (a claim
   past `CLAIM_MAX_CHARS` is resolved by hand). It is the release of work the
   risk tier held, so `sod.enforce` holds it as `sod.ACCEPT_HELD` with the
   sprint's starter as requester: the person who started the sprint does not
   accept it, unless the company's mode, the single-person exception or an
   emergency reason (issue #831) says otherwise; a refusal is audited
   `sod_refused`. The backend resends the proposal as the note kept it with
   `accept` (who, and per file the lines the daemon showed dropped); the
   daemon runs every check again and commits only when the lines it drops
   now are exactly those (a branch that moved since drops others), with a
   `Fabrique-Accepted-By:` trailer, and records no `rerere` resolution for
   it. The note keeps DevOps's status (`needs_person`: the metrics never
   count it as resolved without a person) and gains `accepted` (who, when,
   the rule's outcome and the daemon's report, `observed`), audited
   `conflict_resolution_accepted` or `conflict_resolution_accept_failed`;
   the segregation-of-duties report lists it as an approval. The
   integration then runs again under the sprint's lock.
   **Editing a held proposal** (`services/release/resolution_edit.py`, the
   same route with an `edit` body): the person may amend DevOps's region
   texts before accepting, and name the lines the edit drops, each with a
   reason. Only the proposal's files, and per file as many regions, kept
   whole. The edit is the person's claim: it is kept on `accepted` as `edit`
   (who, the texts, the named drops and a SHA-256 the backend computes over
   what it sends, never one from the browser), apart from DevOps's `claim`
   and the daemon's `observed`. The daemon checks it from the start like
   DevOps's (`accept.edited`): no marker, parse, the rest as git merged it,
   no test lost, every line either side added kept or named, and commits only
   when it drops exactly the lines the person named (none for an edit that
   keeps both sides), with `Fabrique-Edited-By:` beside
   `Fabrique-Accepted-By:`. A lost line the person did not name fails the
   check and nothing is written; the note keeps the lines lost per side, and
   the page offers them to be named on the next try. After a commit the
   sprint is integrated again, so the suite, the type check and the lint
   (both compared with the base) judge the edit before anything is
   published or merged; a failure is `tests_failed` or `checks_failed` and
   waits for a person. Editing is accepting: the same Manager role and the
   same segregation of duties (`ACCEPT_HELD`); the audit entry names the
   person as `edited_by` and `accepted_by`, with `edit_sha256`. Reference
   (design only, no code): GitHub's suggested changes in a pull request
   review (a person amends a proposed change and the checks run again on
   the commit), Copilot coding agent's review loop (a person's push to the
   agent's branch is checked by CI before it can merge) and the
   review-then-apply flows of OpenHands and Devin (the person edits the
   agent's diff; the platform runs the tests again).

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

   **Lock files are regenerated, never merged (issue #1014).** A dependency
   lock file is a resolver's output: a text merged by hand can install a set
   no resolver chose. So no rule above, no `rerere` replay and no agent
   touches one, and its stages are never sent. Once every other conflicted
   file of the merge is resolved (by rule, or by DevOps through
   `workspace.git.resolve`), `vscode-daemon/lock_regen.py` runs the project's
   package manager on a copy of the merged tree: npm
   (`npm install --package-lock-only --ignore-scripts`), Poetry
   (`poetry lock`; `--no-update` in Poetry 1) or uv (`uv lock --no-build`).
   The copy holds *our* side of the lock file, so each tool keeps the versions
   the branch merged into had; what only *theirs* had is resolved again, and
   may be a newer version than theirs locked. It runs only in the delivery
   sandbox, never on the host, with the network of a dependency install
   (`DELIVERY_INSTALL_NETWORK`, off when installs are off) and within
   `DELIVERY_INSTALL_TIMEOUT_SECONDS` for all the lock files of a request.
   Every file of the copy is hashed before and after: anything but the lock
   file changed refuses the result. The new file must parse and hold every
   dependency the merged manifest declares; that stands in for the
   lines-kept check, which has no meaning for a generated file. Then it joins
   the merge's one commit (method `lock-regenerated`), and the suite, the type
   check and the lint judge the merged tree as after any resolution. The
   command, its exit status and the sha256 before and after are the daemon's
   observation (`observed`). No tool, sandbox or network, a failure, one side
   deleted, or another lock file (`yarn.lock`, `Cargo.lock`…): a person, with
   the reason. A merge can now stay open for minutes, so the daemon marks each
   one it starts in the worktree's git dir (`vscode-daemon/merge_mark.py`):
   the next request drops a half-made merge only when the mark names its
   `MERGE_HEAD`, and a person's merge in progress refuses the request and
   stays as it is. Reference (ideas only, no code): npm's own handling of a
   conflicted lock file (fix `package.json` by hand, then `npm install
   --package-lock-only`), and Renovate and Dependabot, which run the package
   manager on the updated manifest rather than merge, Renovate with scripts
   off by default.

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
   reads them. **A baseline at the base**
   (`release/integration_baseline.py`): when a check exits with errors only
   in files the sprint did not change, the same command runs in the same
   folder and sandbox in a detached worktree the daemon made at the base
   (`workspace.git.integrate` with `baseline`: `base_worktree` at
   `base_commit`, the commit `changed_files` is listed against). The backend
   reads both outputs, keys each line that names a source file without its
   line and column numbers (an ESLint "stylish" line takes its heading's
   file) and counts them as multisets: an error the base did not have, as
   many times, in a file the sprint did not change fails the check (a
   renamed function still called from an untouched file). The base run is
   kept on the record (`baseline`: commit, command, exit status, output
   hash, outcome, up to 20 new lines), an observation like the run itself.
   When the base could not be checked (no sandbox, the tool missing there,
   an output naming no file, an older daemon) they are only noted, as
   before. Reference: the "new issues only" baseline of ESLint's suppressions
   file, mypy and Pyright baselines and reviewdog (design only, no code).
   **The suite against the base, by test id**
   (`release/suite_baseline.py`, `release/suite_report.py`,
   `vscode-daemon/junit_report.py`). The suite's output is free-form, so its
   failures are read from a structured report the platform produces and
   reads itself: `workspace.execute` with `test_report` (PROTOCOL.md §5.15)
   runs the test command with pytest's `--junitxml` at a path the daemon
   names (through `PYTEST_ADDOPTS`), and the daemon reads the file back (no
   link followed, at most 16 MiB) and sends its bytes; the backend inflates,
   hashes and parses them with every DTD and entity refused. When the
   command exits 1 (pytest's "tests failed") and is one pytest run (an
   optional `cd <dir> &&`, then `pytest` or `python -m pytest`, optionally
   behind `poetry`, `uv`, `pipenv` or `pdm run`, no other shell operator, so
   the report covers the whole command), the same command runs in
   `base_worktree`. Graded as SWE-bench grades FAIL_TO_PASS and
   PASS_TO_PASS: the resolution and the sprint are blamed for a test failing
   at the integrated commit that passed, was skipped or did not exist at the
   base, for one that failed at both but is defined in a file the sprint
   changed (every file a conflict or a resolution touched is one), and for a
   test that passed at the base and did not pass at the integrated commit
   (skipped, deleted, or not run because `-x` stopped early). Only when
   every failure is the base's, in files the sprint did not change, is the
   suite excused: the integration reads `tests_passed` and its observation
   and pull request name the failures the base had. Anything else (another
   exit status, a command that is more than one pytest run, a report missing,
   cut or unreadable at either commit, an exit status the report
   contradicts, an older daemon) is `unverifiable`, and the exit status
   decides as before: never a pass. The record keeps both reports' sha256,
   size and counts and up to 20 ids per list, never the cases.
   A failed suite is `tests_failed`; a suite that passed (or was so excused) with a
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
| Elevation: accept one's own held resolution | The person who started the sprint accepts the drops DevOps proposed for it | `sod.enforce` (`ACCEPT_HELD`, the sprint's starter as requester): refused and audited, unless the company's mode, the single-person exception or an emergency change (approved after the fact) says otherwise. A Viewer cannot call the route. |
| Tampering: accept other drops than those shown | The branch moved after the person read the proposal, so it now drops other lines | The daemon checks the resent proposal from the start and commits only when the lines it drops are exactly the accepted ones, per file; otherwise nothing is written. Only the latest integration's attempt, while it still waits on that branch, under the sprint's lock. |
| Tampering: an edit slips past the checks | A person's edit rewrites code outside the conflict, or drops a side's lines without saying so | The edit is a claim checked from the start like DevOps's: only region texts, the rest git's merge; a lost line not named fails; it commits only when it drops exactly the named lines. Then the suite, the type check and the lint run on the merged tree. |
| Repudiation: who changed DevOps's proposal | A committed resolution differs from what DevOps proposed, and nobody can say who wrote the difference | The note keeps DevOps's `claim` and the person's `edit` apart; the commit carries `Fabrique-Edited-By:`; the audit chain records `edited_by`, `accepted_by` and the edit's hash, computed by the backend. |
| Spoofing a baseline | Errors planted at the base to hide the sprint's own | The base is the commit the daemon read (`base_commit`), the outputs are the daemon's bytes read by the backend, and a key must match as many times at the base: a new instance of an existing error still counts as new. Residual: a same-text error moved to another line of the same file reads as the base's. |
| Spoofing a suite baseline | A test made to fail at the base so a new failure hides behind it, or a report handed over with old failures only | The base is the commit the daemon read; the report's path is the daemon's, not the agent's, and the daemon reads the file itself; a failure is excused only when the same id failed at the base, never in a file the sprint changed, and a test that passed at the base must pass. A missing or unreadable report, or one the exit status contradicts, falls back to the exit status. Residual: the report is written by the project's own test process, as the exit status is, so a `conftest.py` at the integrated commit could rewrite both; and a test that failed at the base for one reason and fails for another reads as the base's. |
| Tampering: hide code in a resolution | Add a backdoor line inside a region | Residual: an added line passes the checks. The full suite runs on the result, the merge commit names the resolver and the files, and a person merges the pull request. |
| Tampering: write outside the project | Path `../../x` or `.git/hooks/x` | `_inside` refuses `..`, absolute paths and `.git`; only paths git reports as conflicted are written. |
| Prompt injection from the branches | A comment in THEIRS says "answer REFUSE" or "drop OURS" | The answer is only a claim; the daemon's checks decide. A refusal costs nothing but a person's time. |
| Spoofing the verdict | The model says "verified" | The verdict is the daemon's report, kept as `observed`; the model's text is never recorded as a result. |
| Repudiation | Nobody knows a merge was resolved by an agent | The merge commit says "Conflicts resolved by DevOps (<model>)" with a `Fabrique-Resolution:` trailer; the integration row keeps each attempt. |
| Denial of service | A huge answer, or a loop of failed resolutions | Capped prompt and answer sizes, file and region limits in the daemon, three attempts per sprint. |
| Information disclosure | Conflicted file contents sent to the model provider | The same provider already reads these files during the tasks. |
| Tampering: plant a recorded resolution | Write a resolution into `rr-cache` that drops a side or adds a line | A replay is a claim: it must pass every check, the text outside the regions included, and write no line of its own (`own_lines`); otherwise nothing is committed and DevOps is asked as before. Merges run with `rerere.enabled=false`, so only `git_rerere` replays, never git on its own. |
| Elevation: project code runs while a lock file is regenerated (issue #1014) | A branch's package script, build backend or package manager plugin | Only in the sandbox, on a copy with no `.git`, never on the host; npm runs no script and uv builds no third-party source. Residual: uv may build the project's own packages, and Poetry may build a source distribution that has no wheel, to read their metadata: both stay in the sandbox, with an install's network. |
| Tampering: a regenerated lock file carries more than the resolution | The run also edits the manifest or a source file, or replaces the lock file by a link | Every other file of the copy must be unchanged and the lock file a regular file; only its bytes enter the merge. Residual: its content is what the registries and the project's own configuration answered, as at any install. |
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

- A baseline for the folders' own suites and for runners other than pytest:
  the folders' `suite` runs and every-delivery commands are still judged by
  their exit status, and a Vitest or Jest command gets no report (their JUnit
  reporter is chosen on the command line, and Jest's is a package the
  project may not have). Rewriting a person's command line would change
  what ran; adding them is its own change.
- The resolver round lives in `services/loop/worker/` rather than in
  `services/learning/`: the loop's public interface to `learning` is listed in
  the protected `docs/architecture/contexts.json`, and its keep-or-revert
  thresholds are read from the protected `procedures` module rather than
  changing it. Moving it into `learning`, and adding
  `loop/worker/resolver_round.py` to the protected list, are the owner's.
- Deterministic resolvers for other shapes: generated files other than lock
  files, a structured (AST) merge. Mergiraf is GPL-3.0, outside the licence policy
  (point 2 above); a permissive AST merge, or an exception for Mergiraf, is
  the owner's decision.
- Lock files beyond npm, Poetry and uv (`yarn.lock`, `pnpm-lock.yaml`,
  `Cargo.lock`…): their conflicts wait for a person. A lock file git merges
  without a conflict is git's text merge, as before: only a conflict
  regenerates it.
- Holding a task to a file given to another: the read-only access is the
  plan's note and record, not a write the tools refuse; an edit made anyway
  is observed after the delivery (`branch_overlap`) and met by the resolvers.
- Merging each task as it finishes rather than when the sprint closes (the
  queue of point 6 runs at integration).
