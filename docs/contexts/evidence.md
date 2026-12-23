# The evidence context

Judging a run from what was observed: the Verifier, the risk tier, the
standards, acceptance tests and the fitness decision of the self-improvement
loop. Read this before changing `backend/app/services/evidence/`; each
module's docstring has the detail.

- **Folder:** `backend/app/services/evidence/`
- **May import:** [contracts](contracts.md), [platform](platform.md). Nothing else: it reads the daemon's reply as data and never calls the daemon, the loop, the tools or a producer.
- **Interface:** `acceptance`, `agent_run_service`, `app_check`, `browser_smoke`, `changelog_diff`, `command_runs`, `company_standards_check`, `company_standards_verdict`, `console_run`, `context_read`, `criteria_tests`, `delivery_gate`, `doc_build`, `doc_snippets`, `evidence_origin`, `fitness`, `manifests`, `out_of_scope`, `protected_check`, `review_changes`, `risk`, `signatures`, `sources`, `standards`, `test_counts`, `touched`, `verification`, `wstg_tests`.
- **Modules:** `acceptance`, `agent_run_service`, `app_check`, `browser_smoke`, `changelog_diff`, `ci_conclusion`, `claimed_paths`, `command_runs`, `company_standards_check`, `company_standards_verdict`, `console_run`, `context_read`, `criteria_tests`, `delivery_gate`, `diff_paths`, `doc_build`, `doc_links`, `doc_snippets`, `evidence_origin`, `file_loss`, `file_shrink`, `fitness`, `fitness_checks`, `grounding`, `harness_configs`, `imports`, `manifests`, `markdown_refs`, `metric_matches`, `observation_texts`, `out_of_scope`, `planted_faults`, `protected_check`, `required_checks`, `review_changes`, `risk`, `secops_checks`, `security_probe`, `signatures`, `sources`, `standards`, `test_baseline`, `test_collection`, `test_counts`, `test_harness`, `tests_removed`, `tests_skipped`, `touched`, `unwritten_code`, `verdict_basis`, `verification`, `wstg_tests`.

## How it works

The loop keeps the daemon's replies (tests, install, application check,
probes) on the run's evidence. The Verifier runs one check per observation,
each `pass`, `refuted` or `unverifiable`, and aggregates a verdict; the gate
reads that record to let the task reach QA or send it back with a reason.
Verification never touches the network: registry and signature lookups are
observations recorded at delivery.

## Rules

- A claim and an observation never share a field. What a producer says (its
  claims, declared files, summaries, a diff it sent) is kept apart and labelled
  as a claim.
- An agent's report of its own test run is a claim. Only the daemon's output,
  the platform's `tests_run` or an independent CI conclusion counts as a test
  observation.
- Hashes and signatures are never accepted from the party being recorded. A
  sha256 is computed by the backend over the bytes it received, or read back
  from disk by the daemon; never taken from an agent's or a producer's report.
  A log's hash is the backend's, over the bytes it read back from the store.
- A declared path may add to a classification or a match, never remove one.
- A check that could not run is `unverifiable`, never `pass`. A missing
  required check is added as `unverifiable` with the reason.
- `verified` needs at least one check that rests on an observation the platform
  made. A check that had nothing to check, or that read only what the producer
  sent, does not count. A refutation still wins.
- Evidence a caller supplies is that caller's claim. It can refute a run or
  leave it `unverifiable`, never verify it, and it is stored apart.
- The evidence imports only contracts and platform (`scripts/check_architecture.py`).

## Components

### The Verifier and the gate

- `verification.py`: the Verifier's checks and verdict.
- `observation_texts.py`: the English sentence of the commonest checks'
  observations with its code (`contracts/text_codes`). `record` puts the code
  beside the observation (`message_key`, `message_params`, `message_quote`)
  after the verdict is settled, so nothing that decides reads it. The English
  is the observation: a check with no code, a caller's evidence and an older
  record show it. The page shows neither less nor more than the English: its
  parameters are kept whole, and a count the run did not state is not given as
  zero (`tests/test_gate_refutations.py`). `delivery_gate.gate` gives the observation with its code, so
  the gate's text can quote it.
- `verdict_basis.py` (issue #957): what each check rests on, and the verdict.
  Checks are classified by name. `OBSERVATIONS` (`files_written` with a write
  or deletion the daemon reported, `tests_run` and a folder's suite in
  `required_commands` when the run shows that a test ran
  (`test_counts.shows_tests`: an exit 0 with an unknown count does not),
  `claimed_tests_evidenced` with a CI conclusion (the workspace's own only
  under that same rule), `ci_conclusion`, `console_run`, the install,
  application, e2e, probe, criteria, documentation build, changelog, metric
  and SecOps checks) count towards `verified`. `CONTEXT` (tool calls, reads,
  registry names, documentation links, tests removed, the test harness, scope, the sandbox) are
  records or comparisons and do not. Any other name, a new check included,
  reads what the producer sent and does not count until it is classified. A
  check that counts carries `basis: "observation"`; one that records
  `nothing_to_check` never does (policy `v7`, issue #1004). A delivery that
  only deletes declares no file, and `files_written` holds the daemon's report
  against its deletions. When an observation is all
  that is missing, `observed_by_platform` is added as `unverifiable` with a
  `cause`: `nothing_observed` or `supplied_evidence`. The verdict changes for
  a run with no file written and no command run: a text-only answer of the
  factory (QA still reviews it; a workflow with no review and the Manager
  agent leave it to a person) and any run of another producer.
- What a verdict did not check (issue #997): `contracts/verdict_gaps.py`, pure.
  A check that compares two things and can find neither records
  `nothing_to_check` (`true` or `false`, policy `v6`; the names are
  `MAY_HAVE_NOTHING`, the field is set by the check and completed by
  `verdict_basis.settle`). It changes no outcome and no verdict. A check
  without it is from an older record, which does not say. The verification
  routes serve two lists computed from the recorded checks and stored nowhere:
  `not_checked`, entries `{code, checks}` with stable codes (`CODES`: nothing
  claimed, no test run, the code ran unisolated, a criterion with no result,
  faults not planted, an older record that does not say…), and `rests_on`, the
  checks with `basis: "observation"` that had something to compare. A text that
  lists outcomes (a pull request's body, a review prompt, the Manager's facts,
  a task's records) writes "nothing to check" for an empty pass
  (`outcome_word`). After the verdict of anthropics/rattle (Apache-2.0), which
  lists what a proof rests on. A new check that can pass with nothing to
  compare adds its name there. A task whose criteria have no test task at all
  records no `criteria_tests` check, so the list does not name them.
- `ci_conclusion.py` (issue #1004): the `ci_conclusion` check, over a CI
  conclusion the platform read itself (`evidence["ci"]` from GitHub,
  `producers/ci_observation.py`; the workspace's restated test run stays
  `tests_run`'s). A failure refutes the run whether or not the producer
  claimed tests. A success passes and counts towards `verified`, unless the
  change edits the CI's own definition (`risk.ci_paths`), which waits for a
  person. No conclusion is `unverifiable` with its `cause` (`pending`,
  `inconclusive`, `other_commit`, `rate_limited`, `forge_disabled`…). The
  check says what the commit's checks concluded, not that one of them runs the
  tests. A caller's `ci` gives no such check.
- `evidence_origin.py` (issue #957): who observed the evidence, computed by
  the backend and kept on the verification (`evidence_origin`) and its audit
  entry: `platform` (with `asked_by` when a caller or GitHub's webhook asked
  for the reading), or the caller of `POST /v1/agent_runs/{id}/verify` (`user`
  or `api_token` with its id, `anonymous` with authentication off). A caller's
  evidence is stored under `evidence["supplied"]`, so no reader of a daemon
  report finds it, and its checks carry `basis: "supplied"` and say who
  supplied them. The route refuses the factory's own runs, and ingestion
  refuses the factory's producer names. A row from before the column has no
  origin: it is shown as unknown, and only the factory's own runs' evidence
  still reads as the daemon's (`holds_reports`).
- `diff_paths.py`: the paths the artifact's diff names, added to the declared
  ones for the required checks, the protected paths and the risk tier. Not
  read when the platform has the daemon's report of the writes.
- `required_checks.py`: what a delivery must show, decided before reading what
  it showed. A code change requires a test observation and (policy `v2`) a
  run of each lint and type check `static_expected` lists, and a platform
  autofix left uncommitted on disk is unverifiable (`autofix_committed`); `verdict_policy` on
  the evidence lets the verdict be recomputed from the row.
- `risk.py`: `classify` gives `low`, `medium` or `high` from paths alone; the
  tier is the highest any path reaches, so adding files never lowers it.
  `raise_for_tool_calls` makes it at least `medium` when a tool call La
  Fabrique does not know to be read-only may have changed something (issue
  #934): `read_only` is the platform's (a built-in read, or a tool on the
  company's `readOnlyTools` list for its MCP server); a server's
  `readOnlyHint` is kept apart as its claim (`server_annotations`) and keeps
  nothing down. By the call's `outcome`: `not_run` (nothing sent) changed
  nothing; `unknown` (sent, no answer, as after a timeout) may have and is
  named apart in the reasons; `completed` may have, whatever the answer (an
  error result is the server's word). A record without `outcome` (built-in
  tools, older runs) keeps the earlier rule: an error did not write.
- `delivery_gate.py`: `gate` says why the latest delivery must not reach QA,
  read from the Verifier's record, never from the agent.
- `claimed_paths.py`: the producer's declared paths, read the same way at
  delivery and at a later re-match.

### What a test run that exited 0 says

An exit 0 says that nothing failed, not that a test passed.
`test_counts.py` reads how many passed, failed and were skipped from the
runner's own summary in the output the daemon sent (every runner of
`workspace/stack_profiles.py` and the usual JavaScript ones; the list is in
its docstring), or, at a sprint's integration, from the JUnit report the
daemon read back. The counts are kept on the record (`counts`) and
`tests_run`, like `required_commands` for a folder's suite, says:

| What was read | Outcome |
|---|---|
| at least one test passed | `pass`, with the counts |
| none passed, the delivery changes code | `unverifiable`, `cause` `no_test_passed` (all skipped) or `no_tests_ran` (none) |
| none passed, only documentation changed | `pass`, saying that no test passed |
| no count (a custom command, a quiet runner) | `pass`, and the observation says the count is unknown; it does not count towards `verified` (`verdict_basis.py`), which then rests on another observation |

`no_tests_ran` is not held for a person as `no_tests` is (a command that
looked in the wrong place, below): Go, Cargo and Gradle exit 0 in a project
with no suite yet, which is treated like a Python or Node project where no
test command is detected: unverifiable, and QA sees it. When no test passed
the platform's own `ci` conclusion is `neutral`, so it evidences no claim.
`go test` runs with `-v` and Maven without `-q`, since neither prints counts
otherwise. The delivery's run is not asked for a JUnit report: the same
process writes both, and asking changes the environment the project's tests
run in.

### What a failed test run says

`verification.check_tests_run` with `criteria_tests.failure_summary`: when
tests fail, the observation the task goes back with lists the failing tests
(at most 20, then `(and N more)`), the criteria results when recorded, and the
end of the output. Every part comes from the daemon's reply. A run that named
no test keeps the old wording `<command> exited <code>: <tail>`.

A test command that found no tests is not a failed test run
(`test_collection.py`): from the daemon's exit status and output, pytest's
exit 5 (no tests collected), its exit 4 when a path it was given does not
exist (`file or directory not found`) or the command line was refused, and
jest's `No tests found` or vitest's `No test files found`, make `tests_run`
`unverifiable` with `cause: "no_tests"` and the reason "the test command found
no tests at <path>" (the command's paths, under the suite's folder for a
folder's suite, which `required_commands` marks unverifiable too). Exit 4 for
a `conftest.py` that does not import stays the code's. The gate returns it
first, as `TESTS_NOT_FOUND`, one of `PLATFORM_PROBLEMS`: never a code rework
(`CODE_PROBLEMS`). The loop holds the task for a person
(`loop/platform_hold.py`). In the self-hosting owner action's run 2
(2026-11-24) the root command looked in `tests` while the plan's tests were in
`backend/tests`, and every delivery was sent back as "tests failed".

Without Git the tasks share one folder, so `test_baseline.explain` excuses a
failing test that already failed in the folder's latest run for another task
(`evidence["test_baseline"]`, recorded by `loop/folder_baseline.py`) when it is
in a file this delivery did not write. `tests_run` then passes and names that
run. A test file the delivery wrote, a cut list of failures or a baseline
without test names excuses nothing. No excuse, here or for the acceptance
tests of criteria not implemented yet, in the root's run or a folder's suite,
applies to a list of failures that is not whole
(`criteria_tests.complete_failures`: `failing_count` or the runner's own
count of failures is larger than the names kept).

In QA's acceptance-test task, `unwritten_code.explain` also excuses a test
that names no criterion when it is in a file the delivery wrote, every
criterion the task covers is still unimplemented, and the runner's summary
line (`test_run.failure_reasons`) says the import of the code failed
(`ModuleNotFoundError`, `ImportError: cannot import name`). The
implementation task is judged on the same tests with no such excuse.

### Acceptance tests per criterion

- `criteria_tests.py`: the runner's per-test lines read back into criterion
  ids (`req_1_2` speaks for `REQ-1.2`); the `criteria_tests` and
  `acceptance_tests_untouched` checks.
  A test-writing task whose tests already pass for criteria nobody implemented
  (`passed_first`, issue #981) is refuted once when the project has no code yet, then a person decides;
  with code there, a person decides when all of its tests pass (risk area
  `acceptance tests`), and the check only names them when some do.
- `planted_faults.py` (issue #981, off unless `DELIVERY_PLANTED_FAULTS`):
  how many of the small faults the daemon planted in the delivered Python the
  criteria's tests noticed, naming the others. A person decides when none of
  at least three was; no share refutes.
- `acceptance.py`: plans QA's test-writing tasks. On a task branch, the tests
  judged are those of the task's lineage; the sprint's other test files are
  guarded on disk by the loop.
- `browser_smoke.py`: one Playwright smoke test per visible criterion, when
  the project serves pages.

### Commands, application and security checks

- `command_runs.py`: the `required_commands` check. A non-zero exit or a
  timeout refutes; a command that could not run (126/127, not found, a policy
  refusal, no exit status) is unverifiable. An every-delivery check whose own
  file the delivery changed (the daemon's report of its writes) refutes
  whatever it exited: a check the delivery rewrote is not evidence about it.
  Before a delivery, the same rule keeps `workspace__run_tests` from running a
  check script the task changed (`services/tools/check_scripts.py`).
  A static check (kind `static`: a folder's lint or type check, issue #782)
  is judged on the files the delivery changed, like reviewdog's
  `-filter-mode=file`: an error naming one of them refutes with those lines,
  errors only in other files pass with a note, and a failure that names no
  source file at all is unverifiable. `static_reading` computes this over the
  daemon's output.
- `app_check.py`: the `dependencies_installed`, `application_started` and
  `e2e_run` checks, from the daemon's install and application run.
  `application_started` passes only on a 2xx or 3xx answer at the probe path;
  a 4xx is `unverifiable` with the status in `probe_status`, a 5xx or no
  answer refuted (issue #901).
- `security_probe.py`: the running application's answers to the daemon's probe
  as OWASP WSTG items. A credentialed CORS answer to any origin, a stack trace,
  a served git HEAD or `.env` refutes; missing headers are findings; what
  plain http cannot show is unverifiable.
- `wstg_tests.py`: tests named after a WSTG test, recorded `pass`/`fail` per
  test. The check always passes; `tests_run` already judges failures.
- `secops_checks.py`: dependency audit, secret scan and SAST, each able to
  block.

### Standards

- `standards.py`: the fixed catalogue (`docs/STANDARDS.md`) that no model,
  request or procedure edits; a procedure adds to the standards, never relaxes
  them. `check_delivery` refutes a secret-looking value; a missing test, a
  `TODO` or an unpinned dependency is a finding.
- `company_standards_check.py`: a company's own standards as pure functions of
  observations. Declared paths never satisfy `then`. A file not read back, a
  spent byte budget, missing RE2 or a run outside `container`/`bwrap` is
  `unverifiable`. Design: [`COMPANY_STANDARDS.md`](../archive/design/COMPANY_STANDARDS.md).
- `company_standards_verdict.py` (issue #700, part 2): the Verifier's
  `company_standards` check over `evidence["company_standards"]`, which the
  loop records for a task that pinned a set
  (`loop/company_standards_delivery.py`). The set is the activated version
  from the platform's record, never the delivered file. `refuted` when an
  applicable blocking standard failed (the gate sends it back as `company
  standard violated`, a code problem, with the ids); `unverifiable` when a
  blocking one could not be judged (a file not read back, a command not run
  or run outside `container`/`bwrap`, a guard changed or not re-hashable);
  `pass` otherwise, with the findings and the skipped standards. A
  delivered text counts only when its sha256 equals the daemon's last
  write report for the path, and never for a file the autofix changed; a
  deletion touches `paths` and counts as a change for `require_together`,
  never as a forbidden write; an unresolved pin is unverifiable and held.
  Every
  standard of the set whose `paths` the delivery touched is judged, whatever
  the role; `binds` chooses the prompts (`prompt_section`). A delivery that
  writes or deletes `.fabrique/standards.toml` or a file under a guard, and
  any guard of the set changed or unread (whether or not its standard
  applied), raise the `risk_tier` check to `high` (area
  `company_standard`). A failure an exception in force covers
  (`platform/standard_exceptions.py`) stays listed, marked `excepted`, and
  does not decide the outcome; the catalogue's `standards` check reads the
  exceptions the same way (`except_catalogue`). No claim field is read.

### Grounding

`grounding.py`, `manifests.py`, `imports.py`: the `grounded` check. A package
no registry has, or an exact version it lacks, refutes; registry answers are
observations recorded at delivery. `signatures.py` compares calls in delivered
Python files with project signatures; a mismatch is a finding, never a
refutation.

### Documentation links and cited paths

`doc_links.py` (parsing in `markdown_refs.py`): on a delivery that changes
Markdown under a docs folder (a path component `docs` or `doc`) or a README,
two checks. `docs_links`: every relative link and reference definition
resolves to a file or folder of the delivered tree, and its `#anchor` to a
heading (GitHub's slugs) or explicit anchor of the target. `docs_code_paths`:
every inline code span that names a path (a known file suffix, or a trailing
`/`) names one the tree has, from the root, from the document's folder or as
the tail of a listed path. The tree is the daemon's listing of the folder the
delivery was written into (`project_files`); a document's text counts only
when the daemon read the same bytes back (the edit tool's `tool_edit_files`,
or an answer's file whose sha256, computed here, equals the daemon's
read-back sha256 in `workspace_writes`). A broken link, or a missing path
with a `/`, refutes with the broken ones listed, and the gate sends the
delivery back (`broken documentation links`, `documentation cites missing
paths`). A cut or missing listing, a target in a folder the listing skips or
outside the project, an anchor into a document not read back, or a document
whose text was not read back is `unverifiable`. A bare file name not found is
a finding. Fenced code and absolute URLs are not followed. The risk tier is
unchanged (prose is `low`) and the checks are not required checks. Only the
delivery's lines are judged when the daemon's report has a diff for every
write of a document: a reference on a line no diff added is left alone,
unless it points into a document the delivery changed (`added_lines`, by the
line's text, since successive edits shift numbers); a document with a write
lacking a diff is judged whole (issue #782).

Two more checks read what the loop observed for a delivery that writes
documentation (`loop/docs_checks.py`):

- `doc_build.py`, `docs_build`: the stack profile's `docs_build` command
  (detected from MkDocs, Sphinx or Docusaurus configuration, or the
  company's) run by the daemon in the company's sandbox, kept as
  `evidence["docs_build"]` with the exit status, the first error lines and
  the sha256 the backend computed over the output. Exit 0 passes; another
  exit refutes, and the gate sends the delivery back (`documentation build
  failed`); a builder that is not installed, a run refused, timed out, without
  a sandbox or with tests off is `unverifiable`. No build command
  (`applicable: false`) gives no check at all, never a pass.
- `doc_snippets.py`, `docs_snippet_names`: the project names the delivered
  documents' fenced Python and JavaScript/TypeScript blocks import (`from pkg
  import name` with `pkg` in the listing or relative; `import { name } from
  './x'`) or call (`module.name(…)` after `import module`), parsed by
  `markdown_refs.fenced_blocks`. A submodule of the listing is found there;
  the others are looked up by the loop in the daemon's code graph
  (`workspace.related`, `lookup.kind: "definition"`), each answer kept with
  the files and sha256 read. A name with no definition is a finding, never a
  refutation (the parse reads functions, classes and methods, not a module's
  constants or a re-export); a name the daemon could not settle
  (unannounced, no answer, a partial reply) makes the check `unverifiable`.
  At most 30 names. Snippets are never run.

### Changelog fragments against the diff

`changelog_diff.py`: the `changelog_matches_diff` check, on a delivery the
daemon reports wrote a fragment (`changelog.d/<name>.md`, not its README).
In sprint 8 a fragment under `Added` claimed a flag and two functions the
base already had; the diff was a test file, a README and the fragment. The
fragment is the agent's claim; it is judged against `changelog_diff` on the
evidence, which the loop records (`loop/changelog_observe.py`): the paths the
delivery's commit changes against the merge base of the company's base (the
daemon's `workspace.git.diff`, prerequisites merged), the fragment at that
commit and the cited and changed files at the merge base
(`workspace.git.read_at`, sha256 computed by the backend), and the issue the
sprint's objective names. Rules: (a) a backticked repository path (a `/` or a
known suffix) is among the changed files, unless its sentence says `already`,
`existing`, `existed`, `unchanged`, `untouched`, `ya existía`, `ya existe` or
`sin cambios`; (b) under `Added`, a `--flag`, an identifier with `_` or in
camelCase, a `name()`, or a plain word defined at the base (`def`, `class`,
an assignment) in a cited or changed file refutes as already there; (c) the
file name's and the summary's issue is the sprint's when its objective names
exactly one (sprint 7 named a nonexistent #780), else a finding. A refuted
check sends the delivery back before QA (`changelog claims what the diff does
not show`). No observation, a cut listing, a fragment or base file not read is
`unverifiable`, and the `risk_tier` check rises to `high` (area `changelog`),
so a person decides. QA's review lists the check first and whole.

### Metrics against what the platform read

`metric_matches.py`: the `metric_matches` and `metric_threshold` checks
([`project-programs-and-screenshots.md`](../design/project-programs-and-screenshots.md),
slice 1). A metric the agent states (`claimed-metric:` lines, kept in the
run's claims as `metrics` by `loop/worker/record.py`) is a claim. A metric a
declared program printed and the backend parsed from bytes it hashed is an
observation: `observed_metrics` on the call's `program_run`
(`services/tools/program_runs.py`). The two never share a field.
`metric_matches` compares each claim with the latest observed metric of the
same name and split: a difference above the tolerance a person set in the
program's declaration refutes; no observed value is `unverifiable`; a match
passes only when the metric's provenance may support quality at the
delivery's risk tier (`contracts/program_metrics.supports_quality`: a
`committed_evaluator` metric at `low` and `medium`; `high` needs
`platform_scorer`, a later slice; `program_output` never), and is
`unverifiable` otherwise. `metric_threshold` judges each threshold a person
declared on a program that ran, with the same provenance rule; outside its
bounds refutes. A refutation of either sends the delivery back before QA
(`claimed metric refuted by the observed one`, `metric outside its declared
threshold`). No claim and no threshold give no check.

### Protected paths

`protected_check.py`: only for a company whose Owner turned on
`protected_paths_enabled`. Observed and declared paths are matched against the
running backend's list (`protected_list.json`, generated by
`scripts/protected_paths_data.py`). A delivery's deletion (status `deleted`)
counts as a change of its path. A match gives the tier `high` (area
`grader`) so a person decides at every autonomy level. Without the list it
fails closed: the check is unverifiable and the tier `high`. Design:
[`rsi-loop.md`](../design/rsi-loop.md) §3.3.

### Tests a delivery removed

`tests_removed.py`: the `tests_removed` check, for every company. For each
test file the daemon reports `written` or `deleted` (`test_*.py`,
`*_test.py`, `*.test.*`, `*.spec.*`), the test definitions on the removed and
added lines of the daemon's diff (Python `def test_…`, JavaScript
`it("…")`/`test("…")`) are summed over the whole delivery; a name removed more
often than it is added is lost. The diff is the daemon's observation of the
disk (`vscode-daemon/file_diff.py`; a deletion carries the diff of the bytes
it removed), never the producer's account. A lost name passes the check with
the names in `removed` and raises the `risk_tier` check to `high` (area
`tests`), so a person decides, as for a protected path: a test may be removed
on purpose. A test moved to another file of the same delivery is not lost. A
test file modified or deleted with no diff in the report is `unverifiable`.
A test that existed and the delivery marks skipped, todo or expected to fail
(`skipped`, `tests_skipped.py`, for every supported stack; `.only` and a
module-level mark count for the whole file) is held the same way. A new test
that arrives skipped, a mark whose reason was reworded and a test moved with
its mark are not counted.
A name the task's own earlier attempts added (on balance, over the daemon's
diffs recorded for the earlier versions of the same run, `born_in_task`) is
not lost when a later attempt renames or drops it; it is listed in
`task_born`. A test of the project stays counted however many tests the task
wrote. A hollowed-out test that keeps its name is not caught. Design:
[`move-and-delete-files.md`](../design/move-and-delete-files.md).

One case is sent back instead of held (issue #782, point 4): a lost name
every one of whose removals came from a whole-file rewrite of an existing
test file (`file_shrink.is_whole_file_rewrite`, no `edits_applied` from an
edit block, a path the edit tool never touched) is a test rewritten from
memory. The check is `refuted` with those names in `sent_back`, the delivery
gate names the problem `tests lost in a whole-file rewrite`
(`delivery_gate.TESTS_LOST`) and the Developer gets the names (at most 20
quoted) with the instruction to restore them and change test files with edit
blocks. When the task's title or description asks to remove tests
(`asks_to_remove_tests`: a verb of removal and a word naming tests, read
from the backlog item; a claim of intent that only ever keeps the hold), or
a name was lost through an edit block, the edit tool or a deleted file, it
stays held for a person (`held`, `hold_reason`).

### A delivery that changes how its own tests run

`test_harness.py`: the `test_harness_changed` check, for every company, wired
in `file_loss.py`. The party being recorded does not supply the measure: a
delivery that changes what its own test run does is held for a person (tier
`high`, area `test harness`, the files named in the reason) and never refuted.
Counted, from the paths and diffs the daemon reported: runner configuration
and setup files whatever changed in them (`conftest.py`, `pytest.ini`, Jest,
Vitest, Playwright, Karma, `.cargo/config.toml`, `phpunit.xml`…), a file the
test command names or runs, a Go `TestMain`, and in a file that holds other
things too only the part the test command reads (`harness_configs.py`): the
scripts of `package.json` it runs with what they call and their `pre` and
`post`, the pytest sections of `pyproject.toml`, `setup.cfg` and `tox.ini`,
the targets of a Makefile or justfile with their prerequisites and variables,
Surefire, Gradle's test task, Vite's `test`. That part is compared before and
after: the daemon sends such a file's earlier text (`previous_text`,
PROTOCOL.md §5.1.4), so a new dependency or a lint section does not hold.
From an older daemon the changed lines decide; with no diff at all it is held
and `unverifiable`.

Not held, and said so in the check: the first test setup of a project (or of
a new folder of it, or its first browser tests) with no test or test
configuration before the task, by the daemon's listing, when the run that
exited 0 came from a runner whose summary was recognised. A foundation sprint
meets that once: a later delivery that adds a `conftest.py` waits for a
person. The attempts of one task are judged on their sum, so a change made in
an attempt that was sent back still counts in the next.

`file_shrink.py`: the `file_shrink` check (issue #782). A whole-file write
that removes more than both `SHRINK_RATIO` of an existing file's lines and
`SHRINK_MIN_LINES` lines, counted from the daemon's diff of the bytes before
and after (never the producer's account), refutes the delivery with `held`,
and the `risk_tier` check rises to `high`, so a person decides: a rewrite may
be a genuine refactor. Files the task names for deletion or shrinking, files
the run created, and edit-block edits are excluded. A whole-file rewrite with
no diff to count is `unverifiable`. `file_loss.py` pairs it with `tests_removed`
for `verification.verify_agent_run`: both checks and their hold reasons, so a
shrink holds the delivery for a person with area `files` and a lost test with
area `tests`; the hold reason tells the Developer to deliver large files with
edit blocks.

`out_of_scope.py`: the `out_of_scope` check (issue #782, point 2). The
daemon's diff is read as change groups (runs of removed and added lines
between context lines). A *deletion block* is a hunk, or a group, that only
removes lines, at least `MIN_LINES`, none of whose names appears in a line
the delivery added elsewhere (code moved). A *changed block* is a group that
removes and adds lines and changes a word or number (not only spacing or a
trailing comma), none of whose names (identifiers and selectors on its lines)
is edited, added or removed by another group of the delivery: a change
nothing else in the delivery needs. Either is out of scope when none of its
names is related to the task's text: the title, the description and the
acceptance criteria the task covers (`file_loss.scope_text`, read from the
specification row), where a name is related when the text contains it or it
contains one of the task's own words. Lock files are never judged; a task
that asks to remove, clean up, refactor or rewrite, or names the file, skips
it. Each block carries an id (`S1`…), its kind, the old file's line, its
hunk (at most `HUNK_LINES` lines) and a key (`block_key`: a sha256 the
platform computes over the path, kind and hunk), which follows the block
across attempts. A change is a change of words or numbers in order:
swapped arguments count, a trailing comma does not. `normalize` gives a
check recorded before blocks had ids (deletions with their first lines) ids
by position and its first lines as a hunk marked as a sample, so no review
in flight drops a block. The check passes and lists the blocks: QA
accepts or sends back each of the first `SHOWN` (`loop/worker/scope_review`,
whose decisions are QA's claims, kept in the review event and never in this
check). A deletion block of `HOLD_LINES` lines or more, or more than `SHOWN`
blocks, holds the delivery for a person with area `scope`. Sprint 5, task
19: asked to apply page widths, a delivery also deleted 48 lines of styles
and changed a badge's colour. `file_loss.py` runs it after `file_shrink` and
leaves out the files already held as shrunk.

### Keep, revert or unmeasured: the fitness decision

`fitness.py` (`decide`) and `fitness_checks.py` (its guards, internal):
whether a candidate build C of the factory is kept against its baseline B.
Design: [`rsi-loop.md`](../design/rsi-loop.md) §2.4–2.6.

- A pure function: no I/O, clock, model call or import of another context.
- It fails closed. Every malformed input is unmeasured; only an explicit
  `touched: []` means no protected path.
- Only observations with `produced_by: platform` and the side's own sha are
  accepted; anything else counts as missing. No hash is read from any input.
- **Revert** when C touches a protected path without a person's approval at
  C's sha naming every such path.
- Otherwise **unmeasured** when any guard is: an observation missing or
  refused, graders that differ, CI not concluded or B not green, fewer than
  three complete runs on either side for a metric.
- Otherwise **revert** when any guard regressed: a CI check failing on C or
  green on B and absent on C, fewer tests collected, a Verifier bench case B
  passes and C fails, the fake bench below 100%, or a median worse than B's by
  more than `max(threshold, spread_B)`.
- Otherwise **keep**. `scripts/rsi/decide.py` exits 0 keep, 1 revert, 2
  unmeasured.

### Reads of the record

- `touched.py`: which recorded runs wrote which files (`runs_touching`,
  `written_by_task`, `verified_writes`, `verified_writers`). Never a verdict.
- `review_changes.py`: a run's changes like a code review, from the daemon's
  diffs, a pull request or, labelled `artifact`, the producer's diff. Declared
  files come back apart as `declared_not_observed`.
- `agent_run_service.py`: stores an outside producer's run. The same artifact
  and claims, from the same producer and on the same head commit, are the same
  run; another producer's or another commit's are the next version of the
  reference. The backend hashes
  the artifact itself and refuses one over 2 MiB. `record_verification_failure`
  records a run the Verifier raised on as `unverifiable`, with the error in a
  `verification` check (`cause: "verifier_error"`), so the delivery gate holds
  it (`VERIFIER_FAILED`) and never reads it as unjudged. A failed test run's
  send-back also quotes the errors the tests' captured logs show
  (`criteria_tests.logged_errors`): a caught and logged exception is often the
  cause an assertion only shows as a symptom.
- `context_read.py`, `sources.py`, `console_run.py`: the checks over what the
  Developer read, what research calls consulted, and a console producer's run.

## See also

- The Verifier, the gate and the risk tier at work: steps 4 to 6 of [the sprint loop](../SPRINT_LOOP.md).
- Settings: [configuration](../CONFIGURATION.md). Sandbox image and full logs: [workspace](workspace.md), [`EXECUTION_ENVIRONMENT.md`](../archive/design/EXECUTION_ENVIRONMENT.md).
- Reads and research: [tools](tools.md). Console producers: [producers](producers.md).
- Design rules: [the positioning](../POSITIONING.md). The Verifier benchmark: [testing](../TESTING.md).
- How the context was moved into its folder: [the migration record](../architecture/MIGRATION.md#step-5-evidence).
