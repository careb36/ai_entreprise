"""What the commonest checks observed, as English sentences with their codes.

A check's ``observation`` is the English sentence, as before: the record, the
gate, QA and the API read it. These functions write it with
``contracts/text_codes.say``, so it also knows its code, and ``record`` puts
the code beside it (``message_key``, ``message_params``, ``message_quote``)
once the verdict is settled: nothing that decides reads a code. A sentence
changed after it was said (a caller's evidence named in front of it) is a
plain text again and gets none. What an observation quotes, a tool's output, a
claim or a daemon's reason, stays as written.
"""

from __future__ import annotations

from typing import Any

from services.contracts import text_codes
from services.contracts.text_codes import CodedText

THE_TESTS = text_codes.say("observed.the_tests", "tests")


def record(checks: list[dict[str, Any]]) -> None:
    """Each check with the code of its observation beside it, when it has one."""
    for check in checks:
        said = check.get("observation")
        if isinstance(said, CodedText):
            check.update({"observation": str(said), **text_codes.fields(said)})


def artifact_empty() -> CodedText:
    return text_codes.say(
        "observed.artifact_empty", "claims present but artifact is empty (0 bytes)"
    )


def artifact_none() -> CodedText:
    return text_codes.say("observed.artifact_none", "no claims and no artifact")


def artifact(size: int) -> CodedText:
    return text_codes.say(
        "observed.artifact", f"artifact contains {size} bytes", count=size
    )


def paths_none() -> CodedText:
    return text_codes.say("observed.paths_none", "no file paths claimed")


def paths_missing(paths: list[str]) -> CodedText:
    return text_codes.say(
        "observed.paths_missing",
        f"claimed {', '.join(paths)}; absent from artifact",
        paths=paths,
    )


def paths_present(count: int) -> CodedText:
    return text_codes.say(
        "observed.paths_present",
        f"all {count} claimed file paths appear in artifact",
        count=count,
    )


def tests_claim_none() -> CodedText:
    return text_codes.say("observed.tests_claim_none", "no test or build claims made")


def ci_none(claim: str) -> CodedText:
    return text_codes.say(
        "observed.ci_none",
        f"agent claims {claim!r}; no CI evidence supplied",
        quote=claim,
    )


def ci_unfinished(claim: str) -> CodedText:
    return text_codes.say(
        "observed.ci_unfinished",
        f"agent claims {claim!r}; CI evidence has no conclusion "
        "(run not finished or malformed)",
        quote=claim,
    )


def ci_passed(source: str, conclusion: str, ref: str) -> CodedText:
    return text_codes.say(
        "observed.ci_passed",
        f"independent evidence from {source} reports {conclusion} ({ref})",
        source=source,
        conclusion=conclusion,
        ref=ref,
    )


def ci_failed(claim: str, source: str, conclusion: str, ref: str) -> CodedText:
    return text_codes.say(
        "observed.ci_failed",
        f"agent claims {claim!r}; {source} reports {conclusion} ({ref})",
        quote=claim,
        source=source,
        conclusion=conclusion,
        ref=ref,
    )


def ci_unsettled(claim: str, source: str, conclusion: str, ref: str) -> CodedText:
    return text_codes.say(
        "observed.ci_unsettled",
        f"agent claims {claim!r}; {source} reports {conclusion} "
        f"({ref}), which neither confirms nor refutes the claim",
        quote=claim,
        source=source,
        conclusion=conclusion,
        ref=ref,
    )


def files_none() -> CodedText:
    return text_codes.say("observed.files_none", "no files declared")


def files_unreported(paths: list[str], reason: str | None) -> CodedText:
    why = reason or text_codes.say(
        "observed.no_daemon_report", "no report from the workspace daemon"
    )
    return text_codes.say(
        "observed.files_unreported",
        f"{', '.join(paths)}: {why}",
        quote=why,
        paths=paths,
    )


def file_unreported(path: str) -> CodedText:
    return text_codes.say("observed.file_unreported", f"{path} not reported", path=path)


def file_not_written(path: str, status: str | None, error: Any) -> CodedText:
    reason = f": {error}" if error else ""
    if not status:
        return text_codes.say(
            "observed.file_not_written",
            f"{path} not written{reason}",
            quote=error,
            path=path,
        )
    return text_codes.say(
        "observed.file_status",
        f"{path} {status}{reason}",
        quote=error,
        path=path,
        status=status,
    )


def file_differs(path: str) -> CodedText:
    return text_codes.say(
        "observed.file_differs",
        f"{path} content on disk differs from what was sent",
        path=path,
    )


def files_wrong(problems: list[CodedText]) -> CodedText:
    return text_codes.say(
        "observed.files_wrong", "; ".join(problems), problems=problems
    )


def files_written(paths: list[str]) -> CodedText:
    return text_codes.say(
        "observed.files_written",
        f"{len(paths)} file(s) written: {', '.join(paths)}",
        count=len(paths),
        paths=paths,
    )


def files_deleted(paths: list[str]) -> CodedText:
    return text_codes.say(
        "observed.files_deleted",
        f"{len(paths)} deleted as asked: {', '.join(paths)}",
        count=len(paths),
        paths=paths,
    )


def output_cut(run: dict[str, Any]) -> str:
    """What to say after a run whose output the daemon had to cut; else ``""``."""
    if not run.get("output_truncated"):
        return ""
    total, limit = run.get("output_bytes"), run.get("output_limit")
    if isinstance(total, int) and isinstance(limit, int):
        return text_codes.say(
            "observed.output_cut",
            f" [output truncated to the last {limit} bytes of {total}]",
            limit=limit,
            total=total,
        )
    return text_codes.say("observed.output_cut_unknown", " [output truncated]")


def tests_target(command: Any) -> str:
    return f"`{command}`" if command else THE_TESTS


def tests_timed_out(command: str, seconds: Any, cut: str) -> CodedText:
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
        return text_codes.say(
            "observed.tests_timed_out",
            f"{command} did not finish within {seconds:g}s (timed out, killed){cut}",
            command=command,
            seconds=f"{seconds:g}",
            cut=cut,
        )
    return text_codes.say(
        "observed.tests_killed",
        f"{command} timed out and was killed{cut}",
        command=command,
        cut=cut,
    )


def tests_excused(command: str, code: int, criteria: list[str], cut: str) -> CodedText:
    return text_codes.say(
        "observed.tests_excused",
        f"{command} exited {code}: only the acceptance tests of "
        f"criteria not implemented yet failed ({', '.join(criteria)}){cut}",
        command=command,
        exit=code,
        criteria=criteria,
        cut=cut,
    )


def tests_failed(command: str, code: int, detail: str, cut: str) -> CodedText:
    return text_codes.say(
        "observed.tests_failed",
        f"{command} exited {code}" + (f": {detail}" if detail else "") + cut,
        quote=detail,
        command=command,
        exit=code,
        cut=cut,
    )


def tests_not_run(command: str, reason: str | None) -> CodedText:
    why = reason or text_codes.say("observed.no_exit_status", "no exit status reported")
    return text_codes.say(
        "observed.tests_not_run",
        f"{command} not run: {why}",
        quote=why,
        command=command,
    )


def tests_not_found(command: str, code: Any, reason: str, cut: str) -> CodedText:
    return text_codes.say(
        "observed.tests_not_found",
        f"{reason}; {command} exited {code}. Where the company's test command "
        "looks and where the tests are disagree: that is configuration, not "
        "code, and no rework changes it. A person fixes the test command "
        f"(the stack profile) or moves the tests{cut}",
        quote=reason,
        command=command,
        exit=code,
        cut=cut,
    )


def tests_required(paths: list[str], shown: int) -> CodedText:
    lead = "not run: no test observation for a delivery that changes code"
    listed, more = paths[:shown], len(paths) - shown
    if more > 0:
        return text_codes.say(
            "observed.tests_required_more",
            f"{lead} ({', '.join(listed)} and {more} more)",
            paths=listed,
            more=more,
        )
    return text_codes.say(
        "observed.tests_required", f"{lead} ({', '.join(listed)})", paths=listed
    )


def tests_uncounted(command: str, cut: str) -> CodedText:
    return text_codes.say(
        "observed.tests_uncounted",
        f"{command} exited 0; how many tests passed is unknown "
        f"(its output states no count this platform reads){cut}",
        command=command,
        cut=cut,
    )


def tests_passed(
    command: str, passed: int, failed: int | None, skipped: int | None, cut: str
) -> CodedText:
    """Only the counts the run stated: one it did not is not said to be zero."""
    counts = [text_codes.say("observed.count_passed", f"{passed} passed", count=passed)]
    if failed:
        counts.append(
            text_codes.say("observed.count_failed", f"{failed} failed", count=failed)
        )
    if skipped:
        counts.append(
            text_codes.say(
                "observed.count_skipped", f"{skipped} skipped", count=skipped
            )
        )
    return text_codes.say(
        "observed.tests_passed",
        f"{command} exited 0: {', '.join(counts)}{cut}",
        command=command,
        counts=counts,
        cut=cut,
    )


def _none(skipped: int | None) -> CodedText:
    if skipped:
        return text_codes.say(
            "observed.none_passed",
            f"no test passed ({skipped} skipped)",
            count=skipped,
        )
    return text_codes.say("observed.none_ran", "no test ran")


def tests_none_no_code(
    command: str, skipped: int | None, folder: str | None, cut: str
) -> CodedText:
    none = _none(skipped)
    text = f"{command} exited 0, but {none}; the delivery changes no code"
    if folder:
        return text_codes.say(
            "observed.tests_none_no_code_in",
            f"{text} in {folder}/{cut}",
            command=command,
            none=none,
            folder=folder,
            cut=cut,
        )
    return text_codes.say(
        "observed.tests_none_no_code",
        f"{text}{cut}",
        command=command,
        none=none,
        cut=cut,
    )


def tests_none_passed(command: str, skipped: int | None, cut: str) -> CodedText:
    none = _none(skipped)
    return text_codes.say(
        "observed.tests_none_passed",
        f"{command} exited 0, but {none}: an exit status of 0 with no passing "
        f"test does not show that the code works{cut}",
        command=command,
        none=none,
        cut=cut,
    )


def criteria_not_run(criteria: list[str], reason: str | None) -> CodedText:
    why = reason or text_codes.say(
        "observed.tests_were_not_run", "the tests were not run"
    )
    return text_codes.say(
        "observed.criteria_not_run",
        f"{', '.join(criteria)}: {why}",
        quote=why,
        criteria=criteria,
    )


def criteria_unnamed(criteria: list[str], name: str) -> CodedText:
    return text_codes.say(
        "observed.criteria_unnamed",
        f"no test ran for {', '.join(criteria)} (name one {name}"
        " and import the code under test inside it)",
        criteria=criteria,
        name=name,
    )


def criteria_all_ran(results: str) -> CodedText:
    return text_codes.say(
        "observed.criteria_all_ran",
        f"a test ran for every criterion: {results}",
        quote=results,
    )


def criteria_failed(results: str) -> CodedText:
    return text_codes.say("observed.criteria_failed", results, quote=results)


def criteria_unmeasured(results: str) -> CodedText:
    return text_codes.say(
        "observed.criteria_unmeasured",
        f"{results} (no test named for it ran)",
        quote=results,
    )


def criteria_passed(results: str) -> CodedText:
    return text_codes.say("observed.criteria_passed", results, quote=results)


def acceptance_edited(paths: list[str], restored: list[str]) -> CodedText:
    text = (
        f"edits the acceptance test {', '.join(paths)}: a change to a "
        "criterion's test is the specification's to decide"
    )
    if not restored:
        return text_codes.say("observed.acceptance_edited", text, paths=paths)
    return text_codes.say(
        "observed.acceptance_restored",
        f"{text}; restored from QA's delivery: {', '.join(restored)}",
        paths=paths,
        restored=restored,
    )


def acceptance_untouched() -> CodedText:
    return text_codes.say(
        "observed.acceptance_untouched", "no acceptance test file written"
    )


def read_unchanged(count: int) -> CodedText:
    return text_codes.say(
        "observed.read_unchanged",
        f"read {count} file(s); no existing file was changed",
        count=count,
    )


def read_first(count: int) -> CodedText:
    return text_codes.say(
        "observed.read_first",
        f"every modified file was read first ({count})",
        count=count,
    )


def read_missing(paths: list[str]) -> CodedText:
    return text_codes.say(
        "observed.read_missing",
        f"modified without reading first: {', '.join(paths)}",
        paths=paths,
    )


def risk(tier: str, reasons: list[str]) -> CodedText:
    if not reasons:
        return text_codes.say(
            "observed.risk", str(tier), tier=text_codes.risk_tier(tier)
        )
    return text_codes.say(
        "observed.risk_reasons",
        f"{tier} — {'; '.join(reasons)}",
        tier=text_codes.risk_tier(tier),
        reasons=[text_codes.risk_reason(reason) for reason in reasons],
    )


def standards_clean(count: int) -> CodedText:
    return text_codes.say(
        "observed.standards_clean",
        f"{count} file(s) checked, nothing found",
        count=count,
    )


# Each standard of the catalogue ``standards.py`` reads, and how its finding's
# detail starts; what follows is where it was found.
_FINDINGS = {
    "STD-SEC-1": ("observed.finding_secret", ""),
    "STD-DEV-1": ("observed.finding_no_test", "code delivered without a test: "),
    "STD-DEV-2": ("observed.finding_todo", "left behind at "),
    "STD-SEC-3": ("observed.finding_unpinned", "unpinned: "),
}


def standards_findings(findings: list[tuple[str, str]]) -> CodedText:
    """The findings, each ``(standard, detail)``."""
    said: list[str] = []
    for standard, detail in findings:
        text = f"{standard}: {detail}"
        code, lead = _FINDINGS.get(standard, ("", ""))
        if code and detail.startswith(lead):
            text = text_codes.say(
                code, text, quote=detail.removeprefix(lead), standard=standard
            )
        said.append(text)
    return text_codes.say("observed.findings", "; ".join(said), findings=said)
