import re

from models.agent_run import AgentRun, Verification
from sqlmodel import Session

from services.contracts import verdict_gaps
from services.contracts.manifest import parse_file_manifest
from services.contracts.sandbox_report import check_sandbox
from services.contracts.tool_calls import summarize as summarize_tool_calls
from services.contracts.verdicts import (
    VERDICT_REFUTED,
    VERDICT_UNVERIFIABLE,
    VERDICT_VERIFIED,  # noqa: F401 - re-exported
)
from services.evidence import (
    app_check,
    changelog_diff,
    ci_conclusion,
    claimed_paths,
    command_runs,
    company_standards_verdict,
    context_read,
    criteria_tests,
    diff_paths,
    doc_build,
    doc_links,
    evidence_origin,
    file_loss,
    grounding,
    metric_matches,
    protected_check,
    required_checks,
    risk,
    secops_checks,
    security_probe,
    sources,
    standards,
    test_baseline,
    test_collection,
    test_counts,
    unwritten_code,
    verdict_basis,
    wstg_tests,
)
from services.evidence.claimed_paths import claim_strings, extract_claimed_paths
from services.evidence.console_run import check_console_run
from services.evidence.verdict_basis import aggregate_verdict  # noqa: F401 - re-exported
from services.platform import protected_paths_setting
from services.platform.agent_service import AgentService
from services.platform.orchestration_metrics import ACTION_AGENT_RUN_VERIFIED

_TEST_PATTERNS = (
    re.compile(r"\b\d+\s+(?:tests?\s+)?pass(?:ed|ing)?\b", re.IGNORECASE),
    re.compile(r"\ball tests pass\b", re.IGNORECASE),
    re.compile(
        r"\b(build|ci)\s+(?:is\s+)?(green|passing|passes|succeeds)\b", re.IGNORECASE
    ),
    re.compile(r"\bpytest\b.*\bpassed\b", re.IGNORECASE),
    re.compile(r"\bnpm (?:run )?test\b", re.IGNORECASE),
)


def check_artifact_nonempty(run: AgentRun) -> dict:
    if run.artifact_size == 0:
        if run.claims:
            return {
                "name": "artifact_nonempty",
                "outcome": VERDICT_REFUTED,
                "observation": "claims present but artifact is empty (0 bytes)",
            }
        return verdict_gaps.nothing("artifact_nonempty", "no claims and no artifact")
    return {
        "name": "artifact_nonempty",
        "outcome": "pass",
        "observation": f"artifact contains {run.artifact_size} bytes",
    }


def check_claimed_files_present(run: AgentRun, evidence: dict | None = None) -> dict:
    # A file the workspace edit tool changed comes from the tool's record (an
    # observation, ``services/workspace_edits.py``), not from the answer's text.
    edited = context_read.files_edited((evidence or {}).get("tool_calls"))
    paths = [p for p in extract_claimed_paths(run.claims) if p not in edited]
    if not paths:
        return verdict_gaps.nothing("claimed_files_present", "no file paths claimed")

    artifact = run.artifact_text or ""
    missing = [path for path in paths if path not in artifact]
    if missing:
        return {
            "name": "claimed_files_present",
            "outcome": VERDICT_REFUTED,
            "observation": f"claimed {', '.join(missing)}; absent from artifact",
        }
    return {
        "name": "claimed_files_present",
        "outcome": "pass",
        "observation": f"all {len(paths)} claimed file paths appear in artifact",
    }


def extract_test_claims(claims: dict | None) -> list[str]:
    matches = []
    seen = set()
    for text in claim_strings(claims):
        if any(pattern.search(text) for pattern in _TEST_PATTERNS) and text not in seen:
            seen.add(text)
            matches.append(text)
    return matches


def check_claimed_tests_evidenced(run: AgentRun, evidence: dict | None) -> dict:
    test_claims = extract_test_claims(run.claims)
    if not test_claims:
        return verdict_gaps.nothing(
            "claimed_tests_evidenced", "no test or build claims made"
        )

    if not isinstance(evidence, dict) or "ci" not in evidence:
        return {
            "name": "claimed_tests_evidenced",
            "outcome": VERDICT_UNVERIFIABLE,
            "observation": (
                f"agent claims {test_claims[0]!r}; no CI evidence supplied"
            ),
        }

    ci = evidence.get("ci")
    if not isinstance(ci, dict):
        return {
            "name": "claimed_tests_evidenced",
            "outcome": VERDICT_UNVERIFIABLE,
            "observation": (
                f"agent claims {test_claims[0]!r}; CI evidence has no conclusion "
                "(run not finished or malformed)"
            ),
        }

    conclusion = ci.get("conclusion")
    source = ci.get("source")
    source = source if isinstance(source, str) and source else "CI"
    ref = ci.get("ref")
    ref = ref if isinstance(ref, str) and ref else "unknown ref"
    if conclusion is None:
        return {
            "name": "claimed_tests_evidenced",
            "outcome": VERDICT_UNVERIFIABLE,
            "observation": (
                f"agent claims {test_claims[0]!r}; CI evidence has no conclusion "
                "(run not finished or malformed)"
            ),
        }
    if conclusion == "success":
        return {
            "name": "claimed_tests_evidenced",
            "outcome": "pass",
            "observation": (
                f"independent evidence from {source} reports {conclusion} ({ref})"
            ),
        }
    if isinstance(conclusion, str) and conclusion in {"failure", "timed_out"}:
        return {
            "name": "claimed_tests_evidenced",
            "outcome": VERDICT_REFUTED,
            "observation": (
                f"agent claims {test_claims[0]!r}; {source} reports "
                f"{conclusion} ({ref})"
            ),
        }
    if not isinstance(conclusion, str):
        return {
            "name": "claimed_tests_evidenced",
            "outcome": VERDICT_UNVERIFIABLE,
            "observation": (
                f"agent claims {test_claims[0]!r}; {source} reports a malformed "
                f"conclusion ({ref}), which neither confirms nor refutes the claim"
            ),
        }
    return {
        "name": "claimed_tests_evidenced",
        "outcome": VERDICT_UNVERIFIABLE,
        "observation": (
            f"agent claims {test_claims[0]!r}; {source} reports {conclusion} "
            f"({ref}), which neither confirms nor refutes the claim"
        ),
    }


def evaluate_workspace_writes(
    claimed_paths: list[str], evidence: dict | None
) -> tuple[str, str]:
    """
    Compare the files an agent declared with what the workspace daemon observed.

    ``evidence["expected"]`` holds the sha256 the backend computed from the
    content it sent; ``evidence["workspace_writes"]`` is the daemon's per-file
    report, with the sha256 of the bytes it read back from disk.  Neither comes
    from the agent.  Returns ``(outcome, observation)``.
    """
    if not claimed_paths:
        return "pass", "no files declared"
    evidence = evidence or {}
    writes = evidence.get("workspace_writes")
    if writes is None:
        reason = evidence.get("reason") or "no report from the workspace daemon"
        return VERDICT_UNVERIFIABLE, f"{', '.join(claimed_paths)}: {reason}"

    expected = evidence.get("expected") or {}
    by_path = {w.get("path"): w for w in writes if isinstance(w, dict)}
    problems = []
    for path in claimed_paths:
        write = by_path.get(path)
        if write is None:
            problems.append(f"{path} not reported")
        elif write.get("status") in ("deleted", "deleted_folder"):
            continue  # An emptied file or folder, removed as asked.
        elif write.get("status") != "written":
            reason = f": {write['error']}" if write.get("error") else ""
            problems.append(f"{path} {write.get('status') or 'not written'}{reason}")
        elif path in expected and write.get("sha256") != expected[path]:
            problems.append(f"{path} content on disk differs from what was sent")
    if problems:
        return VERDICT_REFUTED, "; ".join(problems)
    return "pass", f"{len(claimed_paths)} file(s) written: {', '.join(claimed_paths)}"


def check_files_written(run: AgentRun, evidence: dict | None) -> dict:
    claimed = [p for p in (run.claims or {}).get("files") or [] if isinstance(p, str)]
    outcome, observation = evaluate_workspace_writes(claimed, evidence)
    if not claimed:
        gone = claimed_paths.deletions_done(evidence)
        if not gone:
            return verdict_gaps.nothing("files_written", observation)
        observation = f"{len(gone)} deleted as asked: {', '.join(gone)}"
    return {"name": "files_written", "outcome": outcome, "observation": observation}


def check_tests_run(evidence: dict) -> dict:
    """
    The project's tests as run by the workspace daemon after delivery.

    Exit 0 passes unless no test did (``test_counts``), any other exit refutes. A
    command that hung refutes too, and says so. Only a run that never
    happened (no test command, daemon silent, command error) is unverifiable —
    the code was not shown to work, which is different from it failing, as is
    one that found no tests (``test_collection``).

    When the daemon had to cut the output, the observation says it, so a
    truncated tail is never read as the whole story. When the output named
    the tests that failed, they come first — with the criteria they speak
    for — and the end of the output comes last (``failure_summary``).
    """
    run = evidence.get("test_run") or {}
    command = run.get("command")
    target = f"`{command}`" if command else "tests"
    truncated = ""
    if run.get("output_truncated"):
        total = run.get("output_bytes")
        limit = run.get("output_limit")
        truncated = (
            f" [output truncated to the last {limit} bytes of {total}]"
            if isinstance(total, int) and isinstance(limit, int)
            else " [output truncated]"
        )
    if run.get("timed_out"):
        timeout = run.get("timeout_seconds")
        killed = (
            f"did not finish within {timeout:g}s (timed out, killed)"
            if isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
            else "timed out and was killed"
        )
        return {
            "name": "tests_run",
            "outcome": VERDICT_REFUTED,
            "observation": f"{target} {killed}{truncated}",
        }
    if found := test_collection.no_tests_in(evidence):  # configuration, not code
        return test_collection.check(target, found, truncated)
    exit_code = run.get("exit_code")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        if exit_code == 0:
            said = test_counts.judge(run, evidence, target)
            said["observation"] += truncated
            return {"name": "tests_run", **said}
        all_excused, excused = criteria_tests.excused_failures(evidence)
        if all_excused:
            # An acceptance test fails before its implementation, by design;
            # only those failed here (``services.evidence.acceptance``).
            return {
                "name": "tests_run",
                "outcome": "pass",
                "observation": (
                    f"{target} exited {exit_code}: only the acceptance tests of "
                    f"criteria not implemented yet failed ({', '.join(excused)})"
                    f"{truncated}"
                ),
            }
        explained, excused, unwritten = unwritten_code.explain(evidence)
        if explained:
            # QA's extra tests fail for the same reason as its criteria's:
            # the code is not written yet (``unwritten_code``).
            return {
                "name": "tests_run",
                "outcome": "pass",
                "observation": f"{target} exited {exit_code}: "
                + unwritten_code.observation(excused, unwritten)
                + truncated,
            }
        explained, excused, earlier = test_baseline.explain(evidence)
        if explained:
            # Without Git the folder is shared: a test that already failed in
            # it, in a file this delivery did not write, is not its failure.
            return {
                "name": "tests_run",
                "outcome": "pass",
                "observation": f"{target} exited {exit_code}: "
                + test_baseline.observation(evidence, excused, earlier)
                + truncated,
            }
        tail = (run.get("output_tail") or "").strip()[-400:]
        detail = criteria_tests.failure_summary(run) or tail
        return {
            "name": "tests_run",
            "outcome": VERDICT_REFUTED,
            "observation": f"{target} exited {exit_code}"
            + (f": {detail}" if detail else "")
            + truncated,
        }
    reason = run.get("reason") or "no exit status reported"
    return {
        "name": "tests_run",
        "outcome": VERDICT_UNVERIFIABLE,
        "observation": f"{target} not run: {reason}",
    }


def declared_paths(run: AgentRun, evidence: dict | None) -> list[str]:
    """The paths the producer declared (``claimed_paths.declared_paths``)."""
    return claimed_paths.declared_paths(run.claims, evidence)


def check_risk_tier(
    run: AgentRun,
    evidence: dict | None,
    protected: tuple[str, ...] | None = None,
    diffed: list[str] | None = None,
) -> dict:
    """
    How much the delivery needs a person (``services/risk.py``).

    A classification, not a verdict: its outcome is always ``pass`` and the
    tier travels in ``tier`` and ``reasons``. The paths are the ones the
    daemon reports written plus the ones the producer declared or its diff
    names (*diffed*, ``diff_paths``), which can only raise the tier.
    *protected* is the protected list in force when the company hosts the
    factory: a match is ``high``, area ``grader``, and the files the daemon
    saw a console producer change are classified too.
    """
    claims = run.claims or {}
    writes = (evidence or {}).get("workspace_writes") or []
    written = [
        w.get("path")
        for w in writes
        if isinstance(w, dict) and w.get("status") == "written"
    ]
    declared = [p for p in claims.get("files") or [] if isinstance(p, str)]
    if protected:
        written += protected_check.observed_paths(evidence) or []
        declared = declared_paths(run, evidence)
    result = risk.classify(
        [*written, *declared, *(diffed or []), *extract_claimed_paths(claims)],
        claims.get("risk"),
        protected=protected,
    )
    result = risk.raise_for_tool_calls(result, (evidence or {}).get("tool_calls"))
    result = risk.raise_for_unread_changes(
        result, context_read.check_context_read(evidence)
    )
    observation = result["tier"]
    if result["reasons"]:
        observation += " — " + "; ".join(result["reasons"])
    return {
        "name": "risk_tier",
        "outcome": "pass",
        "observation": observation,
        "tier": result["tier"],
        "reasons": result["reasons"],
    }


def check_tools_used(evidence: dict) -> dict:
    """
    The MCP tool calls the backend made for the producer (``mcp_tools``).

    A record, not a verdict: the outcome is always ``pass``. Each call in
    ``evidence["tool_calls"]`` names the server and tool, its arguments,
    whether it erred and the sha256 of what came back; the producer's account
    of what the tools told it stays in its claims.
    """
    calls = [c for c in evidence.get("tool_calls") or [] if isinstance(c, dict)]
    return {
        "name": "tools_used",
        "outcome": "pass",
        "observation": summarize_tool_calls(calls),
        "calls": calls,
    }


def _declared_files(artifact: str | None) -> list[dict]:
    return parse_file_manifest(artifact or "")


def verify_agent_run(
    session: Session,
    run: AgentRun,
    evidence: dict | None,
    origin: dict = evidence_origin.PLATFORM,
) -> Verification:
    """Check *run* against *evidence* and record the verdict. *origin* says who
    observed the evidence: only the platform's can make a run ``verified``."""
    checks = [
        check_artifact_nonempty(run),
        check_claimed_files_present(run, evidence),
        check_claimed_tests_evidenced(run, evidence),
    ]
    # A claim that files were written is only settleable against a daemon
    # report. Running the check on the claim alone (not on the presence of the
    # evidence key) means "no report" reads as unverifiable instead of as
    # "nothing to check" — a caller that posts evidence without the daemon's
    # per-file results must not get a verified run out of the omission.
    claimed_files = (run.claims or {}).get("files") or []
    delivered = _declared_files(run.artifact_text) + context_read.edited_texts(evidence)
    diffed = diff_paths.from_artifact(run, evidence, origin)
    if claimed_files or (evidence and "workspace_writes" in evidence):
        checks.append(check_files_written(run, evidence))
    # What an outside CI concluded, when the platform itself read it.
    if ci_check := ci_conclusion.check(evidence, origin, diffed):
        checks.append(ci_check)
    if evidence and "test_run" in evidence:
        checks.append(check_tests_run(evidence))
        # Where the tests ran, as the daemon reported it (contracts/sandbox_report.py);
        # a record, never the verdict.
        sandbox_check = check_sandbox(evidence)
        if sandbox_check:
            checks.append(sandbox_check)
    # The folders' suites and installs and the every-delivery commands
    # (``services/evidence/command_runs.py``), each as the daemon replied.
    required = command_runs.check(evidence)
    if required:
        checks.append(required)
    # The dependency install, the application started and probed, and its
    # e2e run (``services/app_check.py``), as the daemon reported them.
    checks.extend(app_check.checks(evidence))
    # The running application's answers to the daemon's security probe, as
    # WSTG items (``services/evidence/security_probe.py``, issue #540).
    probe_check = security_probe.check(evidence)
    if probe_check:
        checks.append(probe_check)
    # Tests named after an OWASP WSTG test, as the daemon ran them: the
    # project's security test plan reads the items (issue #539).
    wstg_check = wstg_tests.check(evidence)
    if wstg_check:
        checks.append(wstg_check)
    if evidence and evidence.get("acceptance"):
        # The acceptance tests per criterion (``services.evidence.acceptance``): what the
        # observed run said of this task's criteria, and that an implementation
        # task left the test files alone.
        for check in (
            criteria_tests.check_criteria(evidence),
            criteria_tests.check_untouched(
                [p for p in claimed_files if isinstance(p, str)], evidence
            ),
        ):
            if check:
                checks.append(check)
    if evidence and "tool_calls" in evidence:
        checks.append(check_tools_used(evidence))
        # Which of the files the delivery modified the Developer read first
        # (``services/context_read.py``); a record, never the verdict.
        context = context_read.check_context_read(evidence)
        if context:
            checks.append(context)
        # The sources the run consulted (``evidence/sources.py``) and
        # the dependencies it named without a registry lookup; a record.
        consulted = sources.check_sources(evidence, delivered)
        if consulted:
            checks.append(consulted)
    # Do the packages, versions and imports the delivery names exist?
    # (``services/evidence/grounding.py``): a package no registry has, a
    # version that does not exist or an import that names no observed file
    # refutes; the rest are findings.
    grounded_check = grounding.check_grounded(evidence, delivered)
    if grounded_check:
        checks.append(grounded_check)
    # Documentation: its links and cited paths against the delivered tree,
    # as the daemon listed and read it back (``doc_links``).
    checks.extend(doc_links.checks(evidence, _declared_files(run.artifact_text)))
    # Its build and its snippets' project names, as the loop observed them.
    checks.extend(doc_build.checks(evidence))
    # A changelog fragment against the task's diff (``changelog_diff``).
    if chlog := changelog_diff.check(evidence):
        checks.append(chlog)
    # A console producer's run (``services/producers/console_producer.py``): who ran,
    # how it ended and what the daemon saw it change (``evidence/console_run.py``).
    console_check = check_console_run(evidence)
    if console_check:
        checks.append(console_check)
    # The factory's standards over the files the deliverable declares
    # (``services.evidence.standards``): a secret refutes, the rest is for the reviewer.
    # The company's own (``company_standards_verdict``), exceptions in force applied.
    standards_check = standards.check_delivery(
        run.artifact_text, context_read.edited_texts(evidence)
    )
    standard_checks, standard_holds = company_standards_verdict.checks(
        session, run, evidence, standards_check, delivered
    )
    checks.extend(standard_checks)
    # SecOps scans (``services/secops_checks``): dependency audit, secret scan,
    # SAST. Only the ones that reported a result become checks.
    if evidence and any(
        k in evidence for k in ("dependency_audit", "secret_scan", "sast")
    ):
        checks.extend(secops_checks.check_all(evidence))
    # The protected paths of a company that hosts the factory
    # (``protected_check``): a match holds it for a person; no list: unverifiable, high.
    protected, guard = None, None
    if protected_paths_setting.enabled(session, run.company_id):
        try:
            protected = protected_check.patterns_in_force()
            guard = protected_check.check(
                evidence, declared_paths(run, evidence) + diffed, protected
            )
        except protected_check.ProtectedListUnavailable as exc:
            guard = protected_check.unavailable(str(exc))
        checks.append(guard)
    # Test definitions removed and whole-file shrinks, counted together by the
    # daemon's diffs (``tests_removed``, ``file_shrink``): a person decides.
    loss_checks, loss_holds = file_loss.checks_and_holds(session, run, evidence)
    checks.extend(loss_checks)
    tier_check = check_risk_tier(run, evidence, protected, diffed)
    if guard is not None and guard["outcome"] == VERDICT_UNVERIFIABLE:
        tier_check = risk.held_for_a_person(tier_check, protected_check.UNAVAILABLE)
    for reason, area in loss_holds + standard_holds:
        tier_check = risk.held_for_a_person(tier_check, reason, area)
    if reason := changelog_diff.hold_reason(chlog):
        tier_check = risk.held_for_a_person(
            tier_check, reason, changelog_diff.HOLD_AREA
        )
    # Claimed metrics and thresholds against the observed ones, at this tier.
    checks.extend(metric_matches.checks(run.claims, evidence, tier_check.get("tier")))
    checks.append(tier_check)
    # What the delivery had to show, whatever ran (``required_checks``): a
    # required check that did not run is unverifiable, never a silent pass.
    changed = diff_paths.changed_paths(run, evidence, delivered, diffed)
    checks.extend(required_checks.missing(changed, evidence, checks))
    # What each check rests on, and the verdict: verified needs an observation.
    verdict = verdict_basis.settle(checks, evidence, origin)
    verification = Verification(
        company_id=run.company_id,
        agent_run_id=run.id,
        verdict=verdict,
        checks=checks,
        evidence=evidence_origin.stored(
            evidence, origin, required_checks.policy(changed, evidence)
        ),
        evidence_origin=dict(origin),
    )
    session.add(verification)
    session.flush()

    audit_log = AgentService().audit_interaction(
        session=session,
        company_id=run.company_id,
        interaction_id=f"agent-run:{run.external_ref}",
        agent_id="verifier",
        action=ACTION_AGENT_RUN_VERIFIED,
        details={
            "company_id": str(run.company_id),
            "agent_run_id": run.id,
            "version": run.version,
            "evidence_origin": dict(origin),
        },
        result={"verdict": verdict, "checks": checks},
        decision_signature=None,
        cost_tokens=0,
    )
    verification.audit_log_id = audit_log.id
    run.status = verdict
    session.add(verification)
    session.add(run)
    session.commit()
    session.refresh(verification)
    return verification
