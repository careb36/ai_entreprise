"""``workspace.git.resolve``: a sprint conflict resolved, verified, all or nothing (issue #781).

Sprint 5 (2026-11-28): tasks 19 and 20 both edited ``TaskDetails.tsx``;
resolving by hand with ``git checkout --ours`` took one side's whole file and
silently dropped task 19's change in a hunk that had merged cleanly. The
daemon commits a resolution only when no marker is left, the file parses
and every line both branches added is still there (``vscode-daemon/git_resolve.py``).
Real git in ``tmp_path``.
"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_resolve
import git_resolve_checks
import git_workspace
import sprint_integration
import sprint_integration_helpers
from sprint_integration_helpers import _deliver
from test_git_workflow import git

repo = sprint_integration_helpers.repo

BASE = "header\nloading = 'max-w-2xl'\nbody\nfooter\n"
# Task 1 widens the loading state and adds a line after the body.
ONE = "header\nloading = 'max-w-3xl'\nbody\nside = True\nfooter\n"
# Task 2 adds a different line after the body: a conflict with task 1's.
TWO = "header\nloading = 'max-w-2xl'\nbody\nwide = True\nfooter\n"


def _conflicted(repo):
    (repo / "page.py").write_text(BASE)
    git(repo, "add", "page.py")
    git(repo, "commit", "-q", "-m", "base")
    _deliver(repo, 1, {"page.py": ONE})
    _deliver(repo, 2, {"page.py": TWO})
    reply = sprint_integration.integrate(
        str(repo),
        {
            "branch": "fabrique/sprint-9",
            "merge": ["fabrique/task-1", "fabrique/task-2"],
        },
    )
    assert reply["conflict"]["files"] == ["page.py"]
    return reply


def test_the_conflict_report_carries_base_ours_and_theirs(repo):
    reply = _conflicted(repo)
    (stage,) = reply["conflict"]["stages"]
    assert (stage["base"], stage["ours"], stage["theirs"]) == (BASE, ONE, TWO)


def test_taking_one_side_whole_is_refused_and_nothing_is_committed(repo):
    reply = _conflicted(repo)
    before = git(repo, "rev-parse", "fabrique/sprint-9")
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "content": ONE}],
        "test",
    )
    assert result["ok"] is False and result["commit"] is None
    (page,) = result["files"]
    assert page["lost"] == {"theirs": ["wide = True"]}
    assert git(repo, "rev-parse", "fabrique/sprint-9") == before
    assert git(Path(reply["worktree"]), "status", "--porcelain") == ""


def test_markers_or_a_file_that_does_not_parse_are_refused(repo):
    _conflicted(repo)
    marked = ONE.replace(
        "side = True\n",
        "<<<<<<< ours\nside = True\n=======\nwide = True\n>>>>>>> theirs\n",
    )
    broken = ONE.replace("side = True\n", "side = True\nwide = (True\n")
    for content, problem in ((marked, "conflict marker"), (broken, "does not parse")):
        result = git_resolve.resolve(
            str(repo),
            "fabrique/sprint-9",
            "fabrique/task-2",
            [{"path": "page.py", "content": content}],
            "test",
        )
        assert result["ok"] is False and problem in " ".join(
            result["files"][0]["problems"]
        )


def test_a_resolution_that_keeps_both_sides_is_committed(repo):
    reply = _conflicted(repo)
    both = "header\nloading = 'max-w-3xl'\nbody\nside = True\nwide = True\nfooter\n"
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "content": both}],
        "DevOps",
    )
    assert result["ok"] is True and result["commit"]
    worktree = Path(reply["worktree"])
    assert (worktree / "page.py").read_text() == both
    assert git(worktree, "log", "-1", "--format=%P").count(" ") == 1  # a merge commit
    assert "resolved by DevOps" in git(worktree, "log", "-1", "--format=%B")
    again = sprint_integration.integrate(
        str(repo),
        {
            "branch": "fabrique/sprint-9",
            "merge": ["fabrique/task-1", "fabrique/task-2"],
        },
    )
    assert again["ok"] is True and again["already_merged"] == [
        "fabrique/task-1",
        "fabrique/task-2",
    ]


def test_only_the_conflicted_files_and_only_a_sprint_branch(repo):
    _conflicted(repo)
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "content": ONE}, {"path": "other.py", "content": "x\n"}],
        "t",
    )
    assert any("git merged on its own" in p for p in result["problems"])
    with pytest.raises(git_workspace.GitError, match="not a sprint or task branch"):
        git_resolve.resolve(str(repo), "main", "fabrique/task-2", [], "t")


def test_a_resolver_answers_region_by_region_and_the_rest_is_gits_merge(repo):
    reply = _conflicted(repo)
    (stage,) = reply["conflict"]["stages"]
    (region,) = stage["regions"]
    assert (region["ours"], region["base"], region["theirs"]) == (
        "side = True\n",
        "",
        "wide = True\n",
    )
    assert region["before"].endswith("body")
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "regions": ["side = True\nwide = True"]}],
        "DevOps",
    )
    assert result["ok"] is True, result
    text = (Path(reply["worktree"]) / "page.py").read_text()
    # Task 1's clean hunk (max-w-3xl) is git's, untouched by the resolver.
    assert (
        text
        == "header\nloading = 'max-w-3xl'\nbody\nside = True\nwide = True\nfooter\n"
    )


def test_regions_that_do_not_match_the_conflicts_are_refused(repo):
    _conflicted(repo)
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "regions": ["a\n", "b\n"]}],
        "t",
    )
    assert result["ok"] is False and result["commit"] is None
    assert any("do not match" in p for p in result["problems"])


def test_a_resolution_after_the_queue_lets_its_skipped_dependents_merge(repo):
    # Task 4 merges after task 2's conflict and edits the same file: the
    # conflict is reported against the branch as it stands, so the resolution
    # applies to it; integrating again merges task 3, which builds on task 2.
    tail = "\n\n\nend\n"
    (repo / "page.py").write_text(BASE + tail)
    git(repo, "add", "page.py")
    git(repo, "commit", "-q", "-m", "base")
    _deliver(repo, 1, {"page.py": ONE + tail})
    _deliver(repo, 2, {"page.py": TWO + tail})
    _deliver(repo, 3, {"c.py": "c = 3\n"}, ["fabrique/task-2"])
    _deliver(repo, 4, {"page.py": BASE + "\n\n\nend = True\n"})
    spec = {
        "branch": "fabrique/sprint-11",
        "merge": [f"fabrique/task-{n}" for n in (1, 2, 3, 4)],
        "depends_on": {"fabrique/task-3": ["fabrique/task-2"]},
    }
    reply = sprint_integration.integrate(str(repo), spec)
    merged = [m["branch"] for m in reply["merged"]]
    assert merged == ["fabrique/task-1", "fabrique/task-4"]
    (stage,) = reply["conflict"]["stages"]
    assert "end = True" in stage["ours"]
    texts = [r["ours"] + r["theirs"] for r in stage["regions"]]
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-11",
        "fabrique/task-2",
        [{"path": "page.py", "regions": texts}],
        "test",
    )
    assert result["ok"] is True, result

    again = sprint_integration.integrate(str(repo), spec)

    assert again["ok"] is True and again["skipped"] == []
    assert [m["branch"] for m in again["merged"]] == ["fabrique/task-3"]
    assert (Path(again["worktree"]) / "c.py").exists()


# --- what the platform measures beyond markers and parsing (git_resolve_checks)

BOTH = "header\nloading = 'max-w-3xl'\nbody\nside = True\nwide = True\nfooter\n"


def _resolve(repo, files):
    return git_resolve.resolve(
        str(repo), "fabrique/sprint-9", "fabrique/task-2", files, "DevOps"
    )


def test_a_whole_file_that_rewrites_a_clean_hunk_is_refused(repo):
    # Every line both sides added is kept, but a line git merged on its own
    # changed: only the conflict regions are the resolver's to write.
    _conflicted(repo)
    before = git(repo, "rev-parse", "fabrique/sprint-9")
    result = _resolve(repo, [{"path": "page.py", "content": "HEAD = 1\n" + BOTH[7:]}])
    assert result["ok"] is False and result["commit"] is None
    (page,) = result["files"]
    assert page["outside_unchanged"] is False
    assert any("outside the conflict regions" in p for p in page["problems"])
    assert git(repo, "rev-parse", "fabrique/sprint-9") == before


def test_a_kept_outside_is_observed_on_a_committed_resolution(repo):
    _conflicted(repo)
    result = _resolve(repo, [{"path": "page.py", "content": BOTH}])
    assert result["ok"] is True and result["held"] is False
    assert result["files"][0]["outside_unchanged"] is True


def test_a_named_drop_waits_for_a_person_and_nothing_is_committed(repo):
    reply = _conflicted(repo)
    before = git(repo, "rev-parse", "fabrique/sprint-9")
    drop = {"side": "theirs", "line": "wide = True", "reason": "side replaces it"}
    result = _resolve(
        repo, [{"path": "page.py", "regions": ["side = True\n"], "drops": [drop]}]
    )
    assert result["ok"] is False and result["held"] is True
    assert result["commit"] is None and result["problems"] == []
    (page,) = result["files"]
    assert page["ok"] is True and page["held"] is True
    assert page["dropped"] == [drop]
    assert git(repo, "rev-parse", "fabrique/sprint-9") == before
    assert git(Path(reply["worktree"]), "status", "--porcelain") == ""


def test_a_drop_the_resolver_did_not_name_still_fails(repo):
    _conflicted(repo)
    drop = {"side": "ours", "line": "side = True", "reason": "named the wrong one"}
    result = _resolve(
        repo, [{"path": "page.py", "regions": ["side = True\n"], "drops": [drop]}]
    )
    (page,) = result["files"]
    assert result["held"] is False and page["ok"] is False
    assert any("drops 1 line(s) theirs added" in p for p in page["problems"])
    assert page["named_not_lost"] == [{"side": "ours", "line": "side = True"}]


def test_a_person_accepts_exactly_the_drops_shown_and_it_is_committed(repo):
    reply = _conflicted(repo)
    before = git(repo, "rev-parse", "fabrique/sprint-9")
    drop = {"side": "theirs", "line": "wide = True", "reason": "side replaces it"}
    files = [{"path": "page.py", "regions": ["side = True\n"], "drops": [drop]}]
    shown = {"page.py": [{"side": "theirs", "line": "wide = True"}]}

    def accept(dropped, by="Ana"):
        return git_resolve.resolve(
            str(repo),
            "fabrique/sprint-9",
            "fabrique/task-2",
            files,
            "DevOps",
            accept={"by": by, "dropped": dropped},
        )

    # Other lines than those the person saw: nothing is written.
    other = accept({"page.py": [{"side": "ours", "line": "side = True"}]})
    assert other["commit"] is None and other["held"] is True
    assert any("differ from those Ana accepted" in p for p in other["problems"])
    for malformed in ({}, {"page.py": [{"side": "both", "line": "x"}]}):
        refused = accept(malformed)
        assert refused["commit"] is None
        assert "the acceptance is malformed" in refused["problems"]
    assert accept(shown, by=" ")["commit"] is None
    assert git(repo, "rev-parse", "fabrique/sprint-9") == before
    assert git(Path(reply["worktree"]), "status", "--porcelain") == ""

    done = accept(shown)
    assert done["ok"] is True and done["accepted_by"] == "Ana"
    assert git(repo, "rev-parse", "fabrique/sprint-9") == done["commit"]
    message = git(repo, "log", "-1", "--format=%B", done["commit"])
    assert "Fabrique-Accepted-By: Ana" in message
    assert "only the lines Ana accepted dropped" in message
    page = git(repo, "show", f"{done['commit']}:page.py")
    assert "side = True" in page and "wide = True" not in page


def test_a_person_edits_a_held_proposal_and_it_is_checked_again(repo):
    _conflicted(repo)
    before = git(repo, "rev-parse", "fabrique/sprint-9")

    def edit(text, drops=(), edited=True):
        dropped = {"page.py": [{"side": d["side"], "line": d["line"]} for d in drops]}
        return git_resolve.resolve(
            str(repo),
            "fabrique/sprint-9",
            "fabrique/task-2",
            [{"path": "page.py", "regions": [text], "drops": list(drops)}],
            "Ana, editing DevOps's proposal",
            accept={"by": "Ana", "dropped": dropped, "edited": edited},
        )

    # The edit is a claim: a line it loses without naming it fails the checks.
    lost = edit("side = True\n")
    assert lost["commit"] is None and lost["files"][0]["lost"] == {
        "theirs": ["wide = True"]
    }
    # Without `edited`, an acceptance of no dropped line is malformed.
    unedited = edit("side = True\nwide = True\n", edited=False)
    assert "the acceptance is malformed" in unedited["problems"]
    assert edit("<<<<<<< x\n")["commit"] is None
    assert git(repo, "rev-parse", "fabrique/sprint-9") == before

    # An edit that keeps both sides and writes a line of its own is committed, naming the person.
    done = edit("side = True\nwide = True\nnote = 'both'\n")
    assert done["ok"] is True and done["edited_by"] == "Ana"
    message = git(repo, "log", "-1", "--format=%B", done["commit"])
    assert (
        "Fabrique-Edited-By: Ana" in message and "Fabrique-Accepted-By: Ana" in message
    )
    assert "both sides kept" in message
    assert "note = 'both'" in git(repo, "show", f"{done['commit']}:page.py")


def test_a_person_edit_may_drop_only_the_lines_it_names(repo):
    _conflicted(repo)
    drop = {"side": "theirs", "line": "wide = True", "reason": "Ana keeps side only"}
    done = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "regions": ["side = True\n"], "drops": [drop]}],
        "Ana",
        accept={
            "by": "Ana",
            "dropped": {"page.py": [{"side": "theirs", "line": "wide = True"}]},
            "edited": True,
        },
    )
    assert done["ok"] is True and done["edited_by"] == "Ana"
    message = git(repo, "log", "-1", "--format=%B", done["commit"])
    assert "only the lines Ana accepted dropped" in message
    assert "wide = True" not in git(repo, "show", f"{done['commit']}:page.py")


def test_malformed_named_drops_are_refused(repo):
    _conflicted(repo)
    for drops in (
        [{"side": "both", "line": "x", "reason": "r"}],
        "x",
        [{"side": "ours"}],
    ):
        result = _resolve(
            repo, [{"path": "page.py", "regions": ["side = True\n"], "drops": drops}]
        )
        assert result["ok"] is False and result["held"] is False
        assert any("malformed" in p for p in result["problems"])


def test_outside_regions_finds_each_region_or_none():
    text = (
        "a\n<<<<<<< ours\nx\n||||||| base\n=======\ny\n>>>>>>> theirs\nb\n"
        "<<<<<<< ours\np\n||||||| base\n=======\nq\n>>>>>>> theirs\nc\n"
    )
    pattern = git_resolve._REGION
    found = git_resolve_checks.outside_regions
    assert found(text, "a\nX\nb\nPQ\nc\n", pattern) == ["X\n", "PQ\n"]
    assert found(text, "a\n\nb\n\nc\n", pattern) == ["\n", "\n"]
    assert found(text, "a\nb\nc\n", pattern) == ["", ""]
    assert found(text, "A\nX\nb\nP\nc\n", pattern) is None
    assert found(text, "a\nX\nB\nP\nc\n", pattern) is None
    assert found(text, "a\nX\nb\nP\nc", pattern) is None
    assert found("no conflict\n", "no conflict\n", pattern) is None


def test_a_test_either_side_holds_must_remain():
    missing = git_resolve_checks.missing_tests
    base = "def test_a():\n    pass\n"
    ours = base + "\n\ndef test_b():\n    pass\n"
    theirs = base + "\n\nclass TestC:\n    def test_c(self):\n        pass\n"
    seen = missing("tests/test_x.py", base, ours, theirs, theirs)
    assert seen == {
        "required": 4,
        "kept": 3,
        "missing": ["test_b"],
        "unverifiable": None,
    }
    # A side that deleted test_a: dropping it is that side's work.
    assert missing("t.py", base, "x = 1\n", theirs, theirs[23:])["missing"] == []
    js = "describe('page', () => {\n  it('shows the width', () => {})\n})\n"
    both = js.replace("})\n})", '})\n  it("keeps the side", () => {})\n})')
    seen = missing("Page.test.tsx", "", js, both, js)
    assert seen["missing"] == ["page > keeps the side"]
    assert missing("page.tsx", "", js, both, js) is None


def test_tests_that_cannot_be_counted_are_unverifiable_and_refused(repo):
    # Fail closed: a side that does not parse leaves no inventory to trust.
    seen = git_resolve_checks.missing_tests("a.test.ts", "", "it('x', () => {", "", "")
    assert seen["unverifiable"] and seen["required"] is None
    (repo / "page.test.ts").write_text("it('a', () => {})\n")
    git(repo, "add", "page.test.ts")
    git(repo, "commit", "-q", "-m", "base")
    _deliver(repo, 1, {"page.test.ts": "it('a', () => {})\nit('b', () => {})\n"})
    _deliver(repo, 2, {"page.test.ts": "it('a', () => {})\nit('c', () => {})\n"})
    spec = {
        "branch": "fabrique/sprint-9",
        "merge": ["fabrique/task-1", "fabrique/task-2"],
    }
    sprint_integration.integrate(str(repo), spec)
    # Every added line is kept, but the resolution disables test b in a comment.
    hidden = "/*\nit('b', () => {})\n*/\nit('c', () => {})\n"
    result = _resolve(repo, [{"path": "page.test.ts", "regions": [hidden]}])
    (check,) = result["files"]
    assert result["ok"] is False and check["tests"]["missing"] == ["b"]
    assert check["lost"] == {}  # only the test inventory sees it
    broken = "it('b', () => {})\nit('c, () => {})\n"
    result = _resolve(repo, [{"path": "page.test.ts", "regions": [broken]}])
    assert any("could not be counted" in p for p in result["files"][0]["problems"])


def test_a_clean_line_cannot_be_kept_inside_another_line(repo):
    # Copilot's review of #807: `footer` became `# footer`, a suffix match.
    _conflicted(repo)
    commented = BOTH.replace("footer\n", "# footer\n")
    result = _resolve(repo, [{"path": "page.py", "content": commented}])
    (page,) = result["files"]
    assert result["ok"] is False and page["outside_unchanged"] is False
    found = git_resolve_checks.outside_regions
    text = (
        "a\n<<<<<<< ours\nx\n||||||| base\n=======\ny\n>>>>>>> theirs\nb\n"
        "<<<<<<< ours\np\n||||||| base\n=======\nq\n>>>>>>> theirs\nc\n"
    )
    pattern = git_resolve._REGION
    # The middle piece `b` must start a line, and each region ends one.
    assert found(text, "a\nXb\nP\nc\n", pattern) is None
    assert found(text, "a\nX\nb\nPc\n", pattern) is None
    assert found(text, "a\nb\nb\nb\nc\n", pattern) == ["", "b\nb\n"]


CRLF_BASE = "header\r\nwidth = 1\r\nbody\r\nfooter\r\n"


def _crlf_conflict(repo):
    (repo / "page.py").write_bytes(CRLF_BASE.encode())
    git(repo, "add", "page.py")
    git(repo, "commit", "-q", "-m", "base")
    _deliver(
        repo,
        1,
        {
            "page.py": CRLF_BASE.replace("width = 1", "width = 3").replace(
                "body\r\n", "body\r\nside = True\r\n"
            )
        },
    )
    _deliver(
        repo, 2, {"page.py": CRLF_BASE.replace("body\r\n", "body\r\nwide = True\r\n")}
    )
    reply = sprint_integration.integrate(
        str(repo),
        {
            "branch": "fabrique/sprint-9",
            "merge": ["fabrique/task-1", "fabrique/task-2"],
        },
    )
    assert reply["conflict"]["files"] == ["page.py"]
    return Path(reply["worktree"])


CRLF_BOTH = "header\r\nwidth = 3\r\nbody\r\nside = True\r\nwide = True\r\nfooter\r\n"


def test_a_whole_crlf_file_is_compared_with_its_own_line_endings(repo):
    worktree = _crlf_conflict(repo)
    result = _resolve(repo, [{"path": "page.py", "content": CRLF_BOTH}])
    assert result["ok"] is True, result
    assert result["files"][0]["outside_unchanged"] is True
    assert (worktree / "page.py").read_bytes() == CRLF_BOTH.encode()


def test_a_region_of_a_crlf_file_keeps_its_line_endings(repo):
    worktree = _crlf_conflict(repo)
    # The regions git reports keep the file's CRLF endings.
    merge = ["merge", "--no-ff", "--no-commit", "fabrique/task-2"]
    # With an identity: a GitHub-hosted runner has no global one, and git
    # refuses the merge before it reaches the conflict.
    ident = ["-c", "user.name=Ana", "-c", "user.email=ana@example.com"]
    subprocess.run(
        ["git", *ident, *merge], cwd=worktree, capture_output=True, check=False
    )
    (region,) = git_resolve.regions_of(git_resolve._diff3(worktree, "page.py") or "")
    assert region["theirs"] == "wide = True\r\n"
    git(worktree, "merge", "--abort")
    # The resolver answers with LF lines; the file stays CRLF throughout.
    result = _resolve(
        repo, [{"path": "page.py", "regions": ["side = True\nwide = True"]}]
    )
    assert result["ok"] is True, result
    assert (worktree / "page.py").read_bytes() == CRLF_BOTH.encode()
    marked = (
        "x\r\n<<<<<<< ours\r\na\r\n||||||| base\r\n=======\r\nb\r\n>>>>>>> theirs\r\n"
    )
    assert git_resolve.apply_regions(marked, ["a\nb"]) == "x\r\na\r\nb\r\n"
    assert git_resolve._MARKER.search("x\r\n=======\r\ny\r\n")


def test_an_acceptance_is_read_and_compared_per_file():
    ok = git_resolve_checks.valid_acceptance(
        {"by": "  Ana\n B ", "dropped": {"a.py": [{"side": "ours", "line": "x"}]}}
    )
    assert ok["by"] == "Ana B"
    files = [{"path": "a.py", "dropped": [{"side": "ours", "line": "x"}]}]
    assert git_resolve_checks.acceptance_differs(files, ok["dropped"]) == []
    twice = git_resolve_checks.valid_acceptance(
        {"by": "Ana", "dropped": {"a.py": [{"side": "ours", "line": "x"}] * 2}}
    )
    assert git_resolve_checks.acceptance_differs(files, twice["dropped"]) == ["a.py"]
    assert git_resolve_checks.acceptance_differs([], ok["dropped"]) == ["a.py"]
    assert git_resolve_checks.valid_acceptance({"by": "Ana", "dropped": {}}) is None
    assert git_resolve_checks.valid_acceptance("Ana") is None


def test_named_drops_are_matched_against_what_was_lost():
    lost = {"theirs": ["wide = True", "wide = True"]}
    named = [{"side": "theirs", "line": "wide = True", "reason": "r"}]
    seen = git_resolve_checks.match_drops(lost, named, lambda line: line)
    assert seen["undeclared"] == {"theirs": ["wide = True"]}
    assert seen["dropped"] == [{"side": "theirs", "line": "wide = True", "reason": "r"}]
    bad = [{"side": "ours", "line": "a\nb", "reason": "r"}]
    assert git_resolve_checks.valid_drops(bad) is None
    assert git_resolve_checks.valid_drops(None) == []
