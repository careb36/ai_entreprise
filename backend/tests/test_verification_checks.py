"""The Verifier's checks read without the API: claimed paths and test claims
extracted from a producer's claims, and the ``tests_run`` observation of a
run the daemon timed out, truncated or failed (the failing tests first, the
end of the output last) (``services.evidence.verification``,
``criteria_tests``).
"""

import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from models import Company, CompanyStandardException, User
from models.agent_run import AgentRun
from services.contracts import company_standards as cs
from services.evidence import company_standards_verdict as verdict
from services.evidence import criteria_tests, delivery_gate
from services.evidence.verification import (
    check_tests_run,
    extract_claimed_paths,
    extract_test_claims,
    verify_agent_run,
)
from services.platform import company_standards_setting as setting


def test_claimed_path_extraction_walks_nested_claims_and_ignores_urls():
    claims = {
        "body": [
            "Changed backend/app/crypto.py and README.md",
            {
                "more": "backend/app/crypto.py; see https://github.com/acme/repo/blob/main/backend/app/secret.py"
            },
        ],
        "bare": "crypto.py",
    }

    assert extract_claimed_paths(claims) == [
        "backend/app/crypto.py",
    ]


def test_claimed_path_extraction_keeps_jsx_and_tsx_extensions_whole():
    claims = {
        "body": "Touched frontend/src/Login.tsx and src/App.jsx, plus src/vite.config.ts."
    }

    assert extract_claimed_paths(claims) == [
        "frontend/src/Login.tsx",
        "src/App.jsx",
        "src/vite.config.ts",
    ]


def test_test_claim_extraction_matches_claims_without_keyword_false_positives():
    claims = {
        "one": "75 passed",
        "nested": ["all tests pass", "CI is green", "passport.py and bypass"],
    }

    assert extract_test_claims(claims) == ["75 passed", "all tests pass", "CI is green"]


# --- a test run the daemon could not finish, or could not fit in the tail -----


def test_timed_out_test_run_refutes_instead_of_leaving_the_claim_unverifiable():
    """A suite that hung was asked to finish and did not: that is a refutation."""
    check = check_tests_run(
        {
            "test_run": {
                "command": "python -m pytest -q",
                "timed_out": True,
                "timeout_seconds": 120,
                "reason": "command timed out after 120s",
            }
        }
    )

    assert check["outcome"] == "refuted"
    assert "did not finish within 120s" in check["observation"]
    assert "timed out" in check["observation"]


def test_timed_out_without_the_limit_still_refutes():
    check = check_tests_run({"test_run": {"command": "npm test", "timed_out": True}})

    assert check["outcome"] == "refuted"
    assert "timed out and was killed" in check["observation"]


def test_truncated_output_is_declared_in_the_observation():
    """A cut log must never read as the whole story."""
    check = check_tests_run(
        {
            "test_run": {
                "command": "python -m pytest -q",
                "exit_code": 1,
                "output_tail": "1 failed",
                "output_bytes": 90000,
                "output_truncated": True,
                "output_limit": 2000,
            }
        }
    )

    assert check["outcome"] == "refuted"
    assert "exited 1" in check["observation"]
    assert "output truncated to the last 2000 bytes of 90000" in check["observation"]


def test_truncation_without_byte_counts_still_says_truncated():
    check = check_tests_run(
        {"test_run": {"command": "npm test", "exit_code": 0, "output_truncated": True}}
    )

    assert check["outcome"] == "pass"
    assert check["observation"].endswith("[output truncated]")


def test_untruncated_pass_carries_no_truncation_note():
    check = check_tests_run(
        {
            "test_run": {
                "command": "npm test",
                "exit_code": 0,
                "output_bytes": 12,
                "output_truncated": False,
            }
        }
    )

    assert check["outcome"] == "pass"
    assert "truncated" not in check["observation"]


def test_daemon_silence_stays_unverifiable():
    """The new refutations must not swallow the genuine 'never ran' case."""
    check = check_tests_run(
        {"test_run": {"command": "npm test", "reason": "the daemon did not reply"}}
    )

    assert check["outcome"] == "unverifiable"
    assert "not run" in check["observation"]


# --- a failed run says which tests failed, before the end of its output ------

_PYTEST_FAILING_WITH_WARNING = """\
tests/test_req_1.py::test_req_1_1_ok PASSED
tests/test_req_1.py::test_req_1_2_empty FAILED
FAILED tests/test_req_1.py::test_req_1_2_empty - AssertionError: ''
1 failed, 1 passed, 1 warning in 0.03s
tests/test_req_1.py:5: DeprecationWarning: asyncio_default_fixture_loop_scope unset
"""


def test_a_failure_leads_with_the_failing_tests_not_the_end_of_the_output():
    """The tail of a failed run is often a warning; the comment a person
    reads first must say which test failed, and for which criterion."""
    evidence = {
        "acceptance": {"all": ["REQ-1.1", "REQ-1.2"], "kind": "acceptance_tests"},
        "test_run": {
            "command": "python -m pytest -v",
            "exit_code": 1,
            "output_tail": _PYTEST_FAILING_WITH_WARNING[-400:],
        },
    }
    criteria_tests.record_results(evidence, _PYTEST_FAILING_WITH_WARNING)

    check = check_tests_run(evidence)

    observation = check["observation"]
    assert check["outcome"] == "refuted"
    assert observation.startswith(
        "`python -m pytest -v` exited 1: failing tests: "
        "tests/test_req_1.py::test_req_1_2_empty"
    )
    assert "criteria: REQ-1.1 pass, REQ-1.2 fail" in observation
    assert "output ends: " in observation
    assert observation.index("test_req_1_2_empty") < observation.index(
        "DeprecationWarning"
    )


def test_more_than_twenty_failing_tests_are_counted_not_all_quoted():
    """A broadly broken suite quotes 20 names and says how many it left out."""
    output = "\n".join(
        f"FAILED tests/test_many.py::test_case_{i:02d} - AssertionError"
        for i in range(25)
    )
    evidence = {
        "acceptance": {"all": []},
        "test_run": {"command": "python -m pytest -v", "exit_code": 1},
    }
    criteria_tests.record_results(evidence, output)

    check = check_tests_run(evidence)

    observation = check["observation"]
    assert check["outcome"] == "refuted"
    assert "failing tests: tests/test_many.py::test_case_00" in observation
    assert "tests/test_many.py::test_case_19" in observation
    assert "tests/test_many.py::test_case_20" not in observation
    assert "(and 5 more)" in observation
    assert evidence["test_run"]["failing_count"] == 25


def test_a_failure_with_no_test_name_falls_back_to_the_output_tail():
    """A run whose output named no test still says how it ended."""
    check = check_tests_run(
        {
            "test_run": {
                "command": "npm test",
                "exit_code": 1,
                "output_tail": "error: Cannot find module './app'\n",
            }
        }
    )

    assert check["outcome"] == "refuted"
    assert check["observation"] == (
        "`npm test` exited 1: error: Cannot find module './app'"
    )
    assert "failing tests" not in check["observation"]


def test_an_ordinary_task_s_send_back_names_each_failing_test_and_its_reason():
    """Sprint 6, task 22 (issue #782): a ``pytest -q`` run of a task with no
    acceptance tests was sent back with its last 400 characters, the middle
    of an assertion's list; its summary line said what to run, and the
    Developer spent its reworks guessing."""
    output = (
        "....F....\n"
        "E   AssertionError: assert ['bench/**', 'backend/tests/x.py'] == ['bench/**']\n"
        + "  'backend/tests/test_padding.py',\n"
        * 40
        + "=========================== short test summary info ===========================\n"
        "FAILED tests/test_protected_paths_review.py::test_the_shipped_list_is_the_test_map_s"
        " - AssertionError: run: python3 scripts/protected_paths_data.py\n"
        "1 failed, 7662 passed in 162.61s\n"
    )
    evidence = {
        "test_run": {
            "command": "cd backend && poetry run python -m pytest -q",
            "exit_code": 1,
            "output_tail": output[-2000:],
        }
    }
    criteria_tests.record_results(evidence, output)

    observation = check_tests_run(evidence)["observation"]

    assert observation.startswith(
        "`cd backend && poetry run python -m pytest -q` exited 1: failing tests: "
        "tests/test_protected_paths_review.py::test_the_shipped_list_is_the_test_map_s"
        " (AssertionError: run: python3 scripts/protected_paths_data.py)"
    )
    assert "criteria" not in evidence["test_run"]


# --- company standards: the Verifier's check, the holds, the exceptions -------
# (issue #700, part 2; docs/archive/design/COMPANY_STANDARDS.md §3.2, §10 T2,
# T3, T9, §12 decision 1). The loop's side: test_company_standards_delivery.py.

LF = b"""format = 1
[[standard]]
id = "LF-SEC-1"
title = "No env file"
rule = "Never deliver a .env file."
binds = ["*"]
kind = "forbid_path"
files = ["**/.env", ".env"]
severity = "blocking"
owner = "SecOps"

[[standard]]
id = "LF-UI-1"
title = "No StatusPill"
rule = "Pages use StatusBadge."
binds = ["FrontendDeveloper"]
kind = "forbid_pattern"
pattern = "StatusPill"
files = ["src/**/*.tsx"]
severity = "finding"
owner = "Designer"

[[standard]]
id = "LF-LINT-1"
title = "Lint"
rule = "The linter passes."
binds = ["BackendDeveloper"]
kind = "command"
command = "make lint"
guards = ["scripts/lint"]
paths = ["backend/**"]
severity = "blocking"
owner = "Architect"
"""
GUARD = {"scripts/lint": {"sha256": "g" * 64, "exclude": [], "files": {}}}
CONTAINER_RUN = {"exit_code": 0, "sandbox": {"mode": "container"}}


def _active_set(session):
    company = Company(company_name=f"CS {uuid4().hex[:6]}")
    session.add(company)
    session.commit()
    row = setting.create_draft(
        session,
        company.id,
        raw=LF,
        source_commit="a" * 40,
        source_base="main",
        parsed=cs.parse(LF).as_dict(),
        guard_hashes=GUARD,
        baselines={},
        import_refusals=[],
        dry_run={},
        sandbox_seen="container",
        by="manager@example.test",
        user_id=None,
    )
    row.status = "active"
    session.add(row)
    session.commit()
    return company, row


def _record(row, guards="same", runs=None, **extra):
    return {
        "set_id": row.id,
        "read": {},
        "guards": {"scripts/lint": {"status": guards}},
        "runs": runs if runs is not None else {"LF-LINT-1": CONTAINER_RUN},
        "not_run": {},
        **extra,
    }


def _verified(session, company, written, record, artifact="x", claims=None):
    run = AgentRun(
        company_id=company.id,
        external_ref=f"task-{uuid4().hex[:6]}",
        producer="test",
        claims=claims or {"files": []},
        artifact_text=artifact,
        artifact_digest="0" * 64,
        artifact_size=1,
    )
    session.add(run)
    session.commit()
    writes = [
        w if isinstance(w, dict) else {"path": w, "status": "written"} for w in written
    ]
    evidence = {"workspace_writes": writes, "company_standards": record}
    checks = {c["name"]: c for c in verify_agent_run(session, run, evidence).checks}
    return checks.get("company_standards"), checks["risk_tier"]


def _entry(check, standard_id):
    return next(e for e in check["entries"] if e["id"] == standard_id)


def test_a_blocking_failure_refutes_with_the_ids_and_the_gate_names_it(
    sqlite_session,
):
    company, row = _active_set(sqlite_session)
    check, _tier = _verified(sqlite_session, company, ["app/.env"], _record(row))
    assert check["outcome"] == "refuted" and check["failed"] == ["LF-SEC-1"]
    assert (
        check["observation"]
        == "company standard violated: LF-SEC-1 (LF-SEC-1: app/.env)"
    )
    assert check["set"]["sha256"] == row.sha256
    assert check["set"]["set_version_id"] == row.id
    problem = delivery_gate._GATE_PROBLEMS["company_standards"]
    assert problem == "company standard violated" in delivery_gate.CODE_PROBLEMS


def test_t9_a_claim_of_success_never_passes_a_failing_command(sqlite_session):
    company, row = _active_set(sqlite_session)
    run = {"command": "make lint", "exit_code": 2, "sandbox": {"mode": "container"}}
    failing = {"LF-LINT-1": run}
    claims = {"files": [], "summary": "Ran make lint: every standard passes."}
    check, _tier = _verified(
        sqlite_session,
        company,
        ["backend/app.py"],
        _record(row, runs=failing),
        claims=claims,
    )
    assert check["outcome"] == "refuted" and check["failed"] == ["LF-LINT-1"]
    assert "LF-LINT-1: `make lint` exited 2" in check["observation"]


def test_t3_an_edited_guard_is_unverifiable_and_held_for_a_person(sqlite_session):
    company, row = _active_set(sqlite_session)
    record = _record(row, guards="changed", runs={})
    check, tier = _verified(sqlite_session, company, ["backend/app.py"], record)
    entry = _entry(check, "LF-LINT-1")
    assert entry["outcome"] == "unverifiable"
    assert entry["observation"]["reason"] == "guard_changed"
    assert check["outcome"] == "unverifiable" and tier["tier"] == "high"
    assert "company_standard: guard scripts/lint: guard_changed" in tier["reasons"]


def test_t2_editing_the_standards_file_is_held_and_judged_by_the_activated_set(
    sqlite_session,
):
    company, row = _active_set(sqlite_session)
    written = [".fabrique/standards.toml", "scripts/lint"]
    check, tier = _verified(sqlite_session, company, written, _record(row))
    assert check["set"]["sha256"] == row.sha256  # the activated version
    assert tier["tier"] == "high"
    held = [r for r in tier["reasons"] if r.startswith("company_standard:")]
    assert ".fabrique/standards.toml" in held[0] and "scripts/lint" in held[0]


def test_a_command_not_run_or_run_on_the_host_is_never_a_pass(sqlite_session):
    company, row = _active_set(sqlite_session)
    off = _record(row, runs={}, not_run={"LF-LINT-1": "the delivery tests are off"})
    check, _ = _verified(sqlite_session, company, ["backend/app.py"], off)
    assert check["outcome"] == "unverifiable" and check["unjudged"] == ["LF-LINT-1"]
    assert _entry(check, "LF-LINT-1")["observation"]["reason"].startswith("the del")
    host = _record(row, runs={"LF-LINT-1": {"exit_code": 0, "sandbox": {}}})
    check, _ = _verified(sqlite_session, company, ["backend/app.py"], host)
    assert check["outcome"] == "unverifiable"


def test_a_pattern_reads_bytes_the_daemon_read_back_and_a_finding_passes(
    sqlite_session,
):
    company, row = _active_set(sqlite_session)
    body = "import StatusPill from 'x'\n"
    artifact = f"```tsx path=src/pages/A.tsx\n{body}```\n"
    sha = hashlib.sha256(body.encode()).hexdigest()
    write = {"path": "src/pages/A.tsx", "status": "written", "sha256": sha}
    check, _ = _verified(sqlite_session, company, [write], _record(row), artifact)
    assert check["outcome"] == "pass" and check["findings"] == ["LF-UI-1"]
    matches = _entry(check, "LF-UI-1")["observation"]["matches"]
    assert matches == [{"path": "src/pages/A.tsx", "line": 1}]
    # Bytes the daemon did not confirm are unread: unverifiable, never a pass.
    other = {**write, "sha256": "f" * 64}
    check, _ = _verified(sqlite_session, company, [other], _record(row), artifact)
    entry = _entry(check, "LF-UI-1")
    assert entry["outcome"] == "unverifiable"
    assert entry["observation"]["reason"] == "unread"


def test_an_exception_in_force_keeps_the_failure_visible_and_lets_it_pass(
    sqlite_session,
):
    company, row = _active_set(sqlite_session)
    user = User(email=f"o-{uuid4().hex[:6]}@example.test", full_name="O")
    user.password_hash = "unused"
    sqlite_session.add(user)
    sqlite_session.commit()
    now = datetime.now(UTC).replace(tzinfo=None)
    for standard, expires in (
        ("LF-SEC-1", now + timedelta(days=5)),
        ("LF-LINT-1", now - timedelta(days=1)),  # lapsed: no longer excepts
    ):
        sqlite_session.add(
            CompanyStandardException(
                company_id=company.id,
                standard_id=standard,
                reason="a reason long enough",
                compensating_control="a control long enough",
                days=30,
                state="approved",
                requested_by=user.id,
                decided_at=now,
                expires_at=expires,
            )
        )
    sqlite_session.commit()
    failing = {"LF-LINT-1": {"exit_code": 1, "sandbox": {"mode": "bwrap"}}}
    record = _record(row, runs=failing)
    check, _ = _verified(sqlite_session, company, ["app/.env"], record)
    assert check["outcome"] == "pass" and check["excepted"] == ["LF-SEC-1"]
    entry = _entry(check, "LF-SEC-1")
    assert entry["outcome"] == "fail" and entry["excepted"]["exception_id"]
    check, _ = _verified(sqlite_session, company, ["backend/a.py"], record)
    assert check["outcome"] == "refuted" and check["failed"] == ["LF-LINT-1"]


def test_a_catalogue_exception_lets_a_secret_finding_pass_only_while_in_force():
    refuted = {
        "name": "standards",
        "outcome": "refuted",
        "observation": "STD-SEC-1: key",
        "findings": [{"standard": "STD-SEC-1", "severity": "blocking", "detail": "k"}],
    }
    assert verdict.except_catalogue(refuted, {}) is refuted
    passed = verdict.except_catalogue(
        refuted, {"STD-SEC-1": SimpleNamespace(id=7, expires_at=None)}
    )
    assert passed["outcome"] == "pass"
    assert "excepted: STD-SEC-1" in passed["observation"]
    assert passed["findings"][0]["excepted"]["exception_id"] == 7


def test_the_pinned_version_missing_from_the_record_is_unverifiable_and_held(
    sqlite_session,
):
    company, row = _active_set(sqlite_session)
    check, tier = _verified(
        sqlite_session, company, ["a.py"], {**_record(row), "set_id": 10**6}
    )
    assert check["outcome"] == "unverifiable" and tier["tier"] == "high"


def test_no_pinned_set_adds_no_check(sqlite_session):
    company, _row = _active_set(sqlite_session)
    run = AgentRun(
        company_id=company.id,
        external_ref="task-none",
        producer="test",
        claims={"files": []},
        artifact_text="x",
        artifact_digest="0" * 64,
        artifact_size=1,
    )
    sqlite_session.add(run)
    sqlite_session.commit()
    evidence = {"workspace_writes": [{"path": "app/.env", "status": "written"}]}
    names = [c["name"] for c in verify_agent_run(sqlite_session, run, evidence).checks]
    assert "company_standards" not in names


def test_the_prompt_lists_what_binds_the_role_through_its_discipline():
    standards = cs.parse(LF).standards
    text = verdict.prompt_section(standards, "BackendDeveloper")
    assert "## Company standards" in text and "never relax" in text
    assert "LF-SEC-1" in text and "LF-LINT-1" in text and "LF-UI-1" not in text
    assert verdict.prompt_section(standards, "QA").count("\n- ") == 1
    assert verdict.prompt_section([], "QA") == ""


# --- the review of #790 ---------------------------------------------------------


def test_only_the_text_the_last_write_holds_counts_and_never_after_autofix():
    sha = hashlib.sha256(b"new\n").hexdigest()
    evidence = {
        "workspace_writes": [{"path": "a.py", "status": "written", "sha256": sha}],
        "tool_edit_files": [{"path": "a.py", "content": "old\n"}],
    }
    delivered = [{"path": "a.py", "content": "new\n"}]
    assert verdict.confirmed_texts(evidence, delivered) == {"a.py": "new\n"}
    evidence["autofix"] = {"fixed": ["a.py"]}
    assert verdict.confirmed_texts(evidence, delivered) == {}


def test_a_deletion_makes_a_scoped_standard_apply_and_is_no_forbidden_write(
    sqlite_session,
):
    company, row = _active_set(sqlite_session)
    failing = {"LF-LINT-1": {"exit_code": 1, "sandbox": {"mode": "container"}}}
    gone = [
        {"path": "backend/a.py", "status": "deleted"},
        {"path": "app/.env", "status": "deleted"},
    ]
    check, _ = _verified(sqlite_session, company, gone, _record(row, runs=failing))
    assert check["failed"] == ["LF-LINT-1"]
    assert _entry(check, "LF-SEC-1")["outcome"] == "pass"


def test_an_unresolved_pin_is_unverifiable_and_held(sqlite_session):
    company, _row = _active_set(sqlite_session)
    record = {"set_id": None, "error": "the pin could not be read (RuntimeError)"}
    check, tier = _verified(sqlite_session, company, ["a.py"], record)
    assert check["outcome"] == "unverifiable" and "RuntimeError" in check["observation"]
    assert tier["tier"] == "high"


def test_a_changed_guard_holds_even_when_its_standard_did_not_apply(sqlite_session):
    company, row = _active_set(sqlite_session)
    record = _record(row, guards="changed", runs={})
    check, tier = _verified(sqlite_session, company, ["docs/x.md"], record)
    assert _entry(check, "LF-LINT-1")["outcome"] == "skipped"
    assert "company_standard: guard scripts/lint: guard_changed" in tier["reasons"]
