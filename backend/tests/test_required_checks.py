"""A required check that did not run is unverifiable, never a silent pass (issue #766).

On 2026-11-20 the factory's company held 66 verifications and none contained
a test run: with tests off nothing was recorded, the Verifier added
``tests_run`` only when ``test_run`` was present, and the verdict looked only
at the checks present. ``services/evidence/required_checks.py`` decides what a
delivery must show from the paths it changes, ``verdict_basis`` that at least
one check rests on an observation, and ``diff_paths`` reads the paths of a
diff the producer sent (issue #957).
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from models import Company
from models.agent_run import AgentRun
from services.evidence import diff_paths, required_checks, verdict_basis
from services.evidence.evidence_origin import PLATFORM
from services.evidence.verification import verify_agent_run

WRITTEN = {
    "workspace_writes": [
        {"path": "backend/app/sso.py", "status": "written", "sha256": "a" * 64}
    ],
    "expected": {"backend/app/sso.py": "a" * 64},
}


def test_code_needs_a_test_observation_and_docs_do_not():
    assert required_checks.required(["backend/app/sso.py"]) == ["tests_run"]
    assert required_checks.required(["docs/SSO.md", "changelog.d/1.md"]) == []
    assert required_checks.required(["LICENSE", "notes.txt"]) == []
    assert required_checks.required([]) == []


def test_a_missing_test_run_is_unverifiable_with_the_reason():
    [added] = required_checks.missing(["a.py", "b.ts", "README.md"], {}, [])
    assert added["name"] == "tests_run"
    assert added["outcome"] == "unverifiable"
    assert "a.py, b.ts" in added["observation"]
    assert "README.md" not in added["observation"]


def test_a_test_run_or_an_independent_ci_satisfies_it():
    ran = [{"name": "tests_run", "outcome": "pass"}]
    assert required_checks.missing(["a.py"], {}, ran) == []
    ci = {"ci": {"source": "github", "conclusion": "success"}}
    assert required_checks.missing(["a.py"], ci, []) == []
    # A CI entry without a conclusion observed nothing.
    assert required_checks.missing(["a.py"], {"ci": {"source": "x"}}, [])


def test_many_paths_are_named_briefly():
    paths = [f"m{i}.py" for i in range(8)]
    [added] = required_checks.missing(paths, {}, [])
    assert "and 3 more" in added["observation"]


def _run(session, files):
    company = Company(company_name=f"Req {uuid4().hex[:6]}")
    session.add(company)
    session.commit()
    run = AgentRun(
        company_id=company.id,
        external_ref=f"task-{uuid4().hex[:6]}",
        producer="le-fabrique-task-worker",
        claims={"files": files, "summary": "Done, tests pass."},
        artifact_text="".join(f"# Artifact: {f}\nx = 1\n" for f in files),
        artifact_digest="d",
        artifact_size=1,
    )
    session.add(run)
    session.commit()
    return run


def test_files_written_and_nothing_else_is_no_longer_verified(sqlite_session):
    """The shape of the 57 'verified' rows of sprint 3: files present, no test run."""
    run = _run(sqlite_session, ["backend/app/sso.py"])
    verification = verify_agent_run(sqlite_session, run, dict(WRITTEN))
    assert verification.verdict == "unverifiable"
    names = {c["name"]: c["outcome"] for c in verification.checks}
    assert names["files_written"] == "pass"
    assert names["tests_run"] == "unverifiable"
    assert verification.evidence["verdict_policy"]["required"] == ["tests_run"]


def test_the_reason_the_delivery_recorded_is_kept(sqlite_session):
    run = _run(sqlite_session, ["backend/app/sso.py"])
    evidence = dict(WRITTEN) | {
        "test_run": {
            "command": None,
            "reason": "tests are disabled for this deployment",
        }
    }
    verification = verify_agent_run(sqlite_session, run, evidence)
    tests_run = [c for c in verification.checks if c["name"] == "tests_run"]
    assert len(tests_run) == 1  # recorded once, not added twice
    assert "tests are disabled" in tests_run[0]["observation"]


def test_a_passing_run_is_verified_and_docs_need_none(sqlite_session):
    run = _run(sqlite_session, ["backend/app/sso.py"])
    evidence = dict(WRITTEN) | {
        "test_run": {"command": "pytest", "exit_code": 0, "output_tail": "1 passed"},
        "ci": {"source": "workspace daemon", "conclusion": "success"},
    }
    assert verify_agent_run(sqlite_session, run, evidence).verdict == "verified"

    docs = _run(sqlite_session, ["docs/SSO.md"])
    written = {
        "workspace_writes": [
            {"path": "docs/SSO.md", "status": "written", "sha256": "b" * 64}
        ],
        "expected": {"docs/SSO.md": "b" * 64},
    }
    verification = verify_agent_run(sqlite_session, docs, written)
    assert verification.verdict == "verified"
    assert verification.evidence["verdict_policy"]["required"] == []


# --- verified needs an observation (issue #957) ---------------------------------


def _settled(name, evidence=None, outcome="pass", origin=PLATFORM):
    checks = [
        {"name": "artifact_nonempty", "outcome": "pass", "observation": "9 bytes"},
        {"name": name, "outcome": outcome, "observation": "seen"},
    ]
    return verdict_basis.settle(checks, evidence, origin), checks


@pytest.mark.parametrize(
    ("name", "evidence"),
    [
        ("tests_run", {}),
        ("required_commands", {}),
        ("application_started", {}),
        ("docs_build", {}),
        ("files_written", {"workspace_writes": [{"path": "a", "status": "written"}]}),
        ("files_written", {"workspace_writes": [{"path": "a", "status": "deleted"}]}),
        ("claimed_tests_evidenced", {"ci": {"conclusion": "success"}}),
    ],
)
def test_an_observation_the_platform_made_verifies(name, evidence):
    verdict, checks = _settled(name, evidence)
    assert verdict == "verified"
    assert [c.get("basis") for c in checks] == [None, "observation"]


@pytest.mark.parametrize(
    ("name", "evidence"),
    [
        # Nothing to look at.
        ("files_written", {"workspace_writes": []}),
        ("files_written", {"workspace_writes": [{"path": "a", "status": "refused"}]}),
        ("claimed_tests_evidenced", {}),
        ("claimed_tests_evidenced", {"ci": {"conclusion": None}}),
        # What the producer sent, a record or a classification.
        ("claimed_files_present", {}),
        ("standards", {}),
        ("risk_tier", {}),
        ("tools_used", {"tool_calls": [{"tool": "read"}]}),
        ("grounded", {}),
        # A check nobody has classified earns nothing.
        ("a_check_from_tomorrow", {}),
    ],
)
def test_a_check_that_observed_nothing_does_not_verify(name, evidence):
    verdict, checks = _settled(name, evidence)
    assert verdict == "unverifiable"
    assert checks[-1]["name"] == verdict_basis.CHECK_NAME
    assert checks[-1]["cause"] == verdict_basis.NOTHING_OBSERVED


@pytest.mark.parametrize("outcome", ["refuted", "unverifiable"])
def test_a_refutation_or_a_gap_already_named_needs_no_other_reason(outcome):
    verdict, checks = _settled("standards", outcome=outcome)
    assert verdict == outcome
    assert len(checks) == 2


def test_a_text_only_answer_of_the_factory_is_unverifiable(sqlite_session):
    run = _run(sqlite_session, [])
    run.claims = {"files": [], "summary": "Here is my analysis."}
    run.artifact_text = "Here is my analysis."
    verification = verify_agent_run(sqlite_session, run, {"tool_calls": []})
    assert verification.verdict == "unverifiable"
    assert verification.checks[-1]["name"] == verdict_basis.CHECK_NAME


def test_a_deletion_the_daemon_reported_with_its_tests_stays_verified(sqlite_session):
    run = _run(sqlite_session, [])
    run.claims = {"files": [], "summary": "Removed the old module."}
    run.artifact_text = "Removed the old module."
    evidence = {
        "workspace_writes": [{"path": "old.py", "status": "deleted", "diff": ""}],
        "test_run": {"command": "pytest", "exit_code": 0, "output_tail": "4 passed"},
    }
    names = {
        c["name"]: c.get("basis")
        for c in verify_agent_run(sqlite_session, run, evidence).checks
    }
    assert names["files_written"] == names["tests_run"] == "observation"


# --- the paths a diff names ------------------------------------------------------

GIT_DIFF = (
    "diff --git a/app/auth.py b/app/auth.py\n--- a/app/auth.py\n+++ b/app/auth.py\n"
    "@@ -1 +1 @@\n-a = 1\n+a = 2\n"
)


@pytest.mark.parametrize(
    ("text", "paths"),
    [
        (GIT_DIFF, ["app/auth.py"]),
        ("Here it is:\n\n" + GIT_DIFF, ["app/auth.py"]),
        (GIT_DIFF.replace("\n", "\r\n"), ["app/auth.py"]),
        # No ``diff --git`` line, with timestamps.
        ("--- a/x.py\t2026-01-01\n+++ b/x.py\t2026-01-02\n", ["x.py"]),
        ("--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+a\n", ["new.py"]),
        ("--- a/gone.py\n+++ /dev/null\n", ["gone.py"]),
        # No prefixes, and git's other prefixes.
        ("diff --git src/x.py src/x.py\n", ["src/x.py"]),
        ("diff --git i/src/x.py w/src/x.py\n", ["src/x.py"]),
        # A rename names both sides; a binary file has no hunks.
        (
            "diff --git a/old.py b/new.py\nrename from old.py\nrename to new.py\n",
            ["new.py", "old.py"],
        ),
        (
            "diff --git a/k.bin b/k.bin\nBinary files a/k.bin and b/k.bin differ\n",
            ["k.bin"],
        ),
        # Spaces, and git's quoting of a name outside ASCII.
        ("diff --git a/my app.py b/my app.py\n", ["my app.py"]),
        ('--- /dev/null\n+++ "b/caf\\303\\251.py"\n', ["café.py"]),
        ('diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n', ["café.py"]),
        ("no diff here\n--- \n", []),
        (None, []),
    ],
)
def test_the_paths_a_diff_names(text, paths):
    assert sorted(diff_paths.paths_in(text)) == sorted(paths)


def test_an_undeclared_code_diff_sets_the_tier_and_needs_tests(sqlite_session):
    run = _run(sqlite_session, [])
    run.producer, run.claims = "copilot", {"summary": "small cleanup"}
    run.artifact_text = GIT_DIFF
    verification = verify_agent_run(sqlite_session, run, None)
    checks = {c["name"]: c for c in verification.checks}
    assert verification.verdict == "unverifiable"
    assert checks["risk_tier"]["tier"] == "high"
    assert "app/auth.py" in checks["tests_run"]["observation"]
    assert verification.evidence["verdict_policy"]["required"] == ["tests_run"]


def test_a_diff_quoted_in_a_delivered_document_changes_nothing(sqlite_session):
    """The daemon's report says what changed; the document only quotes a diff."""
    run = _run(sqlite_session, ["docs/HOWTO.md"])
    run.artifact_text = f"docs/HOWTO.md\n{GIT_DIFF}"
    evidence = {"workspace_writes": [{"path": "docs/HOWTO.md", "status": "written"}]}
    run.claims = {"files": ["docs/HOWTO.md"], "summary": "Wrote docs/HOWTO.md"}
    verification = verify_agent_run(sqlite_session, run, evidence)
    checks = {c["name"]: c for c in verification.checks}
    assert checks["risk_tier"]["tier"] == "low"
    assert "tests_run" not in checks
