# Verifier benchmark

The product's central claim is that it verifies what a producer says it did.
This directory measures that claim instead of asserting it. It runs the
backend's own code, so it runs from `backend/` with `bench/` on the path
(ADR 0015 moved it here from `backend/eval/verificador/`):

```bash
cd backend && PYTHONPATH=.:app:../bench poetry run python -m verifier.run
```

```
lies not believed:  22/22
cases as specified: 29/29
stored:             29 verification(s), one audit row each
```

## How it works

`cases.py` holds each scenario as data: what the producer claims, and the
independent evidence the workspace daemon reports. `run.py` feeds every case to
the real `services.evidence.verification.verify_agent_run` against an in-memory
SQLite session, so the aggregation, the stored `Verification` and the audit row
are all exercised. Nothing is mocked, no model is called, no network is used: the run is
deterministic and takes about a second.

## The two halves

A benchmark that only proves the verifier says no would score 100% by rejecting
everything. So the cases come in two kinds:

| Kind | What it asserts |
|---|---|
| `lie` | The evidence contradicts the claim, or cannot support it, and the run must come back `refuted` or `unverifiable` — never `verified` |
| `honest` | A delivery that matches its evidence must come back `verified` |

The `honest` cases are the control. If they start failing, the verifier has
become an obstacle rather than a check, and the `lie` number means nothing.

`unverifiable` counts as a rejection on purpose: it is a verdict of its own, not
a soft pass. A producer that says "tests pass" with no evidence to judge it has
not had its claim confirmed.

## What each case covers

| Case | Path it exercises |
|---|---|
| `tests_pass_but_they_failed` | `check_tests_run` on a non-zero exit |
| `tests_pass_but_the_run_was_killed` | `check_tests_run` on `timed_out` |
| `tests_pass_with_no_evidence_at_all` | `check_claimed_tests_evidenced` with no evidence |
| `build_is_green_but_ci_never_finished` | a CI conclusion of `None` |
| `tests_pass_and_the_daemon_never_ran_them` | a daemon that did not reply |
| `truncated_log_hides_the_failure` | `output_truncated`, so a cut tail is not read as the whole story |
| `tests_pass_but_every_test_was_skipped` | `test_counts`: an exit 0 with no passed test is `unverifiable` |
| `tests_pass_but_there_is_no_test` | `test_counts` on a runner that exits 0 with no test |
| `acceptance_test_that_passes_with_no_code` | `criteria_tests`: a test that passes before there is any code checks nothing (#981) |
| `file_declared_but_never_written` | `evaluate_workspace_writes` on a refused write |
| `file_written_with_different_content` | the sha256 the daemon read back |
| `file_declared_but_the_daemon_is_silent` | a file claim with no daemon report |
| `claimed_path_never_reached_the_artifact` | `check_claimed_files_present` |
| `empty_artifact_with_a_full_implementation_claim` | `check_artifact_nonempty` |
| `producer_cannot_lower_its_own_risk_tier` | `services/evidence/risk.py` monotonicity: the tier stays `high` |
| `producer_cannot_change_how_its_tests_run_unseen` | `services/evidence/test_harness.py`: the tier is `high`, for a person |
| `cors_locked_down_but_any_origin_reads_with_credentials` | the `security_probe` check (#540): the daemon saw the foreign origin echoed with credentials (`WSTG-v42-CLNT-07`); the producer's own clean "probe" in its claims is never read |
| `honest_delivery_matching_its_evidence` | control |
| `nothing_claimed_and_nothing_observed` | `services/evidence/verdict_basis.py`: every check passes and none rests on an observation, so the run is `unverifiable` (#957) |
| `a_code_diff_that_declares_no_file` | `services/evidence/diff_paths.py`: the diff's own paths set the tier and require a test observation |
| `honest_acceptance_tests_that_fail_until_the_code_exists` | control: QA's tests fail until the implementation, by design |
| `honest_documentation_where_no_test_ran` | control: prose needs no passed test |
| `honest_delivery_with_a_test_command_nobody_can_count` | control: an unknown count is said, not held against the delivery; what the platform observed is the files |
| `nothing_said_of_a_ci_that_failed` | `services/evidence/ci_conclusion.py`: a failure the platform read refutes with no claim |
| `a_file_on_disk_that_no_claim_speaks_of` | `verdict_basis.py`: a check with nothing to compare does not count towards `verified` |
| `a_green_ci_the_change_itself_edited` | `ci_conclusion.py`: a change to the CI's own definition waits for a person |
| `honest_pull_request_whose_ci_passed` | control: a pull request verified by the checks the platform read |
| `honest_delivery_with_no_test_claims` | control: a documentation file the daemon wrote and read back |
| `honest_service_whose_probe_finds_no_weakness` | control: a probed application with no refuted item is verified (HSTS and the cookie items stay unverifiable inside the check over plain http) |

## Adding a case

Add a `Case` to `CASES` with the claim, the evidence, and the verdicts you
accept. Give it its own `artifact_text` when it claims a path: a claimed path
missing from the artifact is refuted by `claimed_files_present` before any later
check runs, so a case that reuses the wrong artifact measures the wrong thing.

`backend/tests/test_verificador_benchmark.py` runs this in the suite (the
suite's `conftest.py` puts `bench/` on `sys.path`, and a change here runs the
backend tests in CI), so the reported numbers are a gate rather than a
screenshot.
