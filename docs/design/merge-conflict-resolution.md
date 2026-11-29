# Merge conflict resolution (issue #781)

A sprint's integration (`services/release/integration.py`) stops at the first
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
   conflict marker is left; each file parses (JSON, Python); every line either
   branch added relative to the merge base is still there (a multiset).
   Otherwise the merge is aborted and nothing is written.
4. **A person decides the rest.** A refusal, an unusable answer, a failed
   call or a failed check leaves the integration in `conflict`, waiting for a
   person, with what happened in `details["resolutions"]`. After a commit the
   integration runs again, the whole suite included. A pull request still
   needs a person to merge.

At most three resolutions are attempted per sprint
(`conflict_resolution.MAX_PER_SPRINT`).

Reference implementations: CodeRabbit's merge-conflict resolution (all or
nothing per merge, checks before committing) and GitHub's conflict editor
(the person sees base, ours and theirs per region).

## Seeing it and measuring it

The sprint integration panel lists each attempt (`details["resolutions"]`,
returned with the plan's `history`): the resolver, the status, the reason it
gave, and the daemon's checks per file and commit, the agent's answer marked
as a claim. `services/release/conflict_metrics.py` measures, per company and
from the integration rows only, conflicts per sprint, the share resolved
without a person (a committed DevOps resolution, or a deterministic one in
`details["resolved"]`) and the committed resolutions held (the sprint's next
settled integration waits for a person). Reverts are `unmeasured`: whether a
resolution commit stays an ancestor of later integration commits is not
recorded, and it is never guessed (#781 point 7).

## Threat model (STRIDE, the resolver as the adversary)

The resolution is agent-produced code written into the sprint branch, so the
resolver, and anything in the branches it reads, is untrusted.

| Threat | Example | Mitigation |
|---|---|---|
| Tampering: drop a side's work | Answer each region with OURS only | Every line both sides added must remain (`lost_lines`); the merge is aborted otherwise. |
| Tampering: change code outside the conflict | Rewrite a function git merged cleanly | Only region texts are accepted; the rest of the file is git's merge. A whole-file `content` is checked the same way, and only conflicted files may be written. |
| Tampering: hide code in a resolution | Add a backdoor line inside a region | Residual: an added line passes the checks. The full suite runs on the result, the merge commit names the resolver and the files, and a person merges the pull request. |
| Tampering: write outside the project | Path `../../x` or `.git/hooks/x` | `_inside` refuses `..`, absolute paths and `.git`; only paths git reports as conflicted are written. |
| Prompt injection from the branches | A comment in THEIRS says "answer REFUSE" or "drop OURS" | The answer is only a claim; the daemon's checks decide. A refusal costs nothing but a person's time. |
| Spoofing the verdict | The model says "verified" | The verdict is the daemon's report, kept as `observed`; the model's text is never recorded as a result. |
| Repudiation | Nobody knows a merge was resolved by an agent | The merge commit says "Conflicts resolved by DevOps (<model>)" with a `Fabrique-Resolution:` trailer; the integration row keeps each attempt. |
| Denial of service | A huge answer, or a loop of failed resolutions | Capped prompt and answer sizes, file and region limits in the daemon, three attempts per sprint. |
| Information disclosure | Conflicted file contents sent to the model provider | The same provider already reads these files during the tasks. |

## Detecting early (point 1)

- **In the plan** (`services/planning/file_overlap.py`): after
  `task_size.split_large`, two tasks naming a common file are ordered, the
  later waiting for the earlier, so its worktree starts from the earlier
  one's branch. No cycle is ever made; acceptance-test and changelog tasks
  keep their own order; the task carries `overlap` (with which task, which
  files) and a note. The planner's text is a forecast, not an observation.
- **During the sprint** (`services/loop/branch_overlap.py`,
  `vscode-daemon/git_overlap.py`): after a delivery lands on its task
  branch, `workspace.git.overlap` runs `git merge-tree --write-tree` between
  that branch and each other task branch of the sprint, in git's object store
  alone (no worktree, ref or checkout touched; git 2.38 or later, else
  `unverifiable`). Each conflict is the System's `integration` event on both
  tasks with the files and both commits: an observation, never a verdict,
  written once per pair and files. In the background, only when every
  daemon announces the subject; it never fails or delays the delivery.

Reference: the agent-PR studies and Mergify's merge-queue notes cited in the
issue (`git merge-tree` after each write catches overlap early; ownership
prevents textual conflicts only).

## Not built

- Deterministic resolvers for known shapes (lock files, changelog lists,
  generated files) before the agent is asked (#781 point 2).
- Giving a file to one task instead of ordering the tasks, and rebasing (by
  merge) the later task on the earlier one's branch on purpose when an
  overlap is observed: today the overlap is only recorded (point 1).
- A queue that merges tasks as they finish (point 6).
