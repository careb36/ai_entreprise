"""The Verifier's ``file_shrink`` check (``services/evidence/file_shrink.py``).

In sprint 5 a Developer whose execute reply was cut at a length limit
delivered whole files shorter than the ones on disk (board notes #18, #19,
#21): the tail of each was silently gone and had to be restored from ``main``.
The check reads the daemon's report of each whole-file write
(``workspace_writes``), counts the lines before and after from the measured
counts or the unified diff (``vscode-daemon/file_diff.py``), and flags a write
that removes more than both 30% and 50 lines of a file that already existed.
A shrink is a reason for a person (``risk_tier`` high); the files the task asks
to lose lines from, the files it created and the edit tool's paths are excluded.
"""

from __future__ import annotations

import hashlib

import file_diff  # the daemon's module, on sys.path via conftest
from services.evidence import file_shrink

# A file large enough that losing a tail clears both limits: 200 lines, 120 gone.
_BEFORE = "".join(f"line_{i} = {i}\n" for i in range(200))
_AFTER = "".join(f"line_{i} = {i}\n" for i in range(80))
_EMPTY = hashlib.sha256(b"").hexdigest()


def _written(path: str, before: str | None, after: str) -> dict:
    """A ``written`` entry as the daemon's ``write_files`` reports it."""
    previous = None
    if before is not None:
        data = before.encode()
        previous = file_diff.Previous(hashlib.sha256(data).hexdigest(), data)
    return {
        "path": path,
        "status": "written",
        "sha256": hashlib.sha256(after.encode()).hexdigest(),
        **file_diff.describe_change(path, previous, after.encode()),
    }


def test_a_file_truncated_past_both_limits_is_held_for_a_person():
    write = _written("frontend/src/pages/Dashboard.test.tsx", _BEFORE, _AFTER)
    assert write["change"] == "modified"

    result = file_shrink.check({"workspace_writes": [write]})

    assert result["outcome"] == "refuted" and result["held"] is True
    assert result["shrinks"] == [
        {
            "path": "frontend/src/pages/Dashboard.test.tsx",
            "lines_before": 200,
            "lines_after": 80,
            "removed": 120,
        }
    ]
    assert "Dashboard.test.tsx (200 -> 80 lines, -120)" in result["observation"]
    reason = file_shrink.hold_reason(result)
    # The reason carries the path and the lines before and after, each on its
    # own, so the person reviewing the hold can see what and how much shrank.
    assert "Dashboard.test.tsx" in reason
    assert "200" in reason and "80" in reason
    assert "Dashboard.test.tsx (200->80)" in reason


def test_a_loss_under_fifty_lines_is_left_to_the_reviewer():
    before = "".join(f"x{i} = {i}\n" for i in range(100))
    after = "".join(f"x{i} = {i}\n" for i in range(60))  # -40 lines, 40%

    result = file_shrink.check(
        {"workspace_writes": [_written("app/big.py", before, after)]}
    )

    assert result["outcome"] == "pass" and result["held"] is False
    assert result["shrinks"] == []
    assert file_shrink.hold_reason(result) is None


def test_a_loss_under_thirty_percent_is_left_to_the_reviewer():
    before = "".join(f"x{i} = {i}\n" for i in range(500))
    after = "".join(f"x{i} = {i}\n" for i in range(460))  # -40 lines, 8%

    result = file_shrink.check(
        {"workspace_writes": [_written("app/big.py", before, after)]}
    )

    assert result["outcome"] == "pass" and result["held"] is False


def test_a_new_file_is_not_a_shrink():
    write = _written("app/new.py", None, _BEFORE)

    assert write["change"] == "added"
    assert file_shrink.check({"workspace_writes": [write]}) is None


def test_a_file_that_held_nothing_is_not_a_shrink():
    write = {**_written("app/empty.py", "", _AFTER), "previous_sha256": _EMPTY}

    assert file_shrink.check({"workspace_writes": [write]}) is None


def test_a_path_the_edit_tool_changed_is_excluded():
    write = _written("app/big.py", _BEFORE, _AFTER)
    evidence = {
        "workspace_writes": [write],
        "tool_calls": [
            {"tool": "workspace__edit", "arguments": {"path": "app/big.py"}}
        ],
    }

    assert file_shrink.check(evidence) is None


def test_a_path_the_task_created_earlier_is_excluded():
    write = _written("app/big.py", _BEFORE, _AFTER)

    assert (
        file_shrink.check({"workspace_writes": [write]}, created={"app/big.py"}) is None
    )


def test_a_file_the_task_asks_to_shrink_is_excluded():
    released = file_shrink.shrunk_by_task(
        "Split task_projection.py into smaller modules"
    )
    write = _written("backend/app/services/tasks/task_projection.py", _BEFORE, _AFTER)

    assert released
    assert file_shrink.check({"workspace_writes": [write]}, released=released) is None


def test_a_task_that_names_no_file_releases_none():
    assert file_shrink.shrunk_by_task("Add a health check endpoint") == set()
    assert file_shrink.shrunk_by_task(None) == set()


def test_a_rewrite_with_no_diff_to_count_is_unverifiable():
    write = _written("app/big.py", _BEFORE, _AFTER)
    write["diff"] = None
    write["diff_omitted"] = "reply_size"
    write.pop("lines_before", None)
    write.pop("lines_after", None)

    result = file_shrink.check({"workspace_writes": [write]})

    assert result["outcome"] == "unverifiable" and result["held"] is False
    assert result["uncounted"] == [
        {"path": "app/big.py", "reason": "no diff (reply_size)"}
    ]


def test_the_line_counts_come_from_the_diff_when_the_daemon_sends_none():
    write = _written("app/big.py", _BEFORE, _AFTER)
    write.pop("lines_before", None)
    write.pop("lines_after", None)

    result = file_shrink.check({"workspace_writes": [write]})

    assert result["outcome"] == "refuted" and result["shrinks"][0]["removed"] == 120


def test_no_whole_file_rewrite_gives_no_check():
    assert file_shrink.check({"workspace_writes": []}) is None
    assert file_shrink.check({}) is None
    assert file_shrink.check(None) is None
