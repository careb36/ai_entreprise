"""After an observed overlap, the later task builds on the earlier one by merge (issue #781, point 1).

Sprint 5 (2026-11-28): tasks 19 and 20 both edited ``TaskDetails.tsx``; the
overlap was recorded on both timelines after a delivery
(``services/loop/branch_overlap.py``) and nothing acted on it. Now, once one
of them is done, the other's next attempt starts from a worktree into which
the daemon merged the done task's branch (``git_workflow.task_spec``'s
``update_from``, ``vscode-daemon/git_overlap.update_from`` in
``workspace.console.prepare``): always a merge, never a rebase; a conflict is
resolved by rule when it can be, else aborted with nothing written, and what
happened is the System's event on the task. Real git in ``tmp_path``.
"""

from __future__ import annotations

import json

import console_run  # the daemon's modules, on sys.path via conftest
from services.loop import branch_overlap
from services.tasks import board, task_events
from services.workspace import git_workflow
from sprint_integration_helpers import _deliver
from test_branch_overlap import _check, _world
from test_git_workflow import git, repo  # noqa: F401 - repo is a fixture


def _prepare(root, spec):
    return console_run.prepare(str(root), {"git": spec, "private_git": False})


def _updates(session, item_id):
    return [
        e.payload["branch_update"]
        for e in task_events.for_task(session, item_id)
        if "branch_update" in (e.payload or {})
    ]


def test_the_later_task_merges_the_done_one_it_overlaps_or_records_the_conflict(
    sqlite_session,
    repo,  # noqa: F811
):
    sprint, side, widths, gone = _world(sqlite_session, repo)
    _check(sqlite_session, repo, sprint, widths)  # the overlap, on both timelines
    engine = sqlite_session.get_bind()
    company_id = sprint.company_id

    spec = git_workflow.task_spec(engine, company_id, widths.id)
    # Only the done task's branch: never a discarded or unfinished one.
    assert spec["update_from"] == [f"fabrique/task-{side.id}"]
    assert "update_from" not in git_workflow.task_spec(engine, company_id, side.id)

    before = git(repo, "rev-parse", f"fabrique/task-{widths.id}").strip()
    reply = _prepare(repo, spec)
    assert reply["ok"], reply
    (update,) = reply["updated"]
    # The same line on both sides: git cannot merge it and no rule applies.
    assert update["state"] == "conflict"
    assert update["files"] == ["TaskDetails.tsx"]
    assert update["head_unchanged"] is True
    assert git(repo, "rev-parse", f"fabrique/task-{widths.id}").strip() == before

    written = branch_overlap.record_updates(engine, widths.id, reply)
    assert written == [f"fabrique/task-{side.id}"]
    sqlite_session.expire_all()
    (seen,) = _updates(sqlite_session, widths.id)
    assert seen["state"] == "conflict" and seen["observed"] is True
    event = next(
        e
        for e in task_events.for_task(sqlite_session, widths.id)
        if "branch_update" in (e.payload or {})
    )
    assert event.payload["text"].startswith(board.OVERLAP_PREFIX)
    assert "nothing was written" in event.payload["text"]
    assert event.payload["verdict"] is None
    # The next attempt sees the same conflict: written once.
    assert branch_overlap.record_updates(engine, widths.id, _prepare(repo, spec)) == []
    assert gone.status == "discarded"


def test_a_conflict_a_rule_resolves_is_merged_and_a_clean_one_too(repo):  # noqa: F811
    catalogue = {"title": "Tasks"}
    (repo / "en.json").write_text(json.dumps(catalogue, indent=2) + "\n")
    git(repo, "add", "en.json")
    git(repo, "commit", "-q", "-m", "catalogue")
    _deliver(
        repo, 1, {"en.json": json.dumps({**catalogue, "wide": "Wide"}, indent=2) + "\n"}
    )
    _deliver(repo, 3, {"notes.md": "notes\n"})
    _deliver(
        repo, 2, {"en.json": json.dumps({**catalogue, "side": "Side"}, indent=2) + "\n"}
    )
    spec = {
        "branch": "fabrique/task-2",
        "base": "",
        "update_from": [
            "fabrique/task-1",
            "fabrique/task-3",
            "fabrique/task-9",
            "main",
        ],
    }

    reply = _prepare(repo, spec)

    by_branch = {u["branch"]: u for u in reply["updated"]}
    assert by_branch["fabrique/task-1"]["state"] == "resolved"
    assert by_branch["fabrique/task-1"]["resolved"] == [
        {"path": "en.json", "method": "union-json"}
    ]
    assert by_branch["fabrique/task-3"]["state"] == "merged"
    assert by_branch["fabrique/task-9"]["state"] == "missing"
    assert by_branch["main"]["state"] == "refused"
    head = git(repo, "rev-parse", "fabrique/task-2").strip()
    assert head == by_branch["fabrique/task-3"]["commit"] == reply["head"]
    # Merges, never a rebase: both branches' commits are ancestors, the task's own first parent kept.
    for other in ("fabrique/task-1", "fabrique/task-3"):
        git(repo, "merge-base", "--is-ancestor", other, "fabrique/task-2")
    merged = json.loads(git(repo, "show", "fabrique/task-2:en.json"))
    assert merged == {**catalogue, "side": "Side", "wide": "Wide"}
    # Prepared again: already in, nothing new.
    again = {u["branch"]: u["state"] for u in _prepare(repo, spec)["updated"]}
    assert again["fabrique/task-1"] == again["fabrique/task-3"] == "already"


def test_only_the_systems_overlap_events_name_a_branch_to_merge(
    sqlite_session,
    repo,  # noqa: F811
):
    sprint, side, widths, _gone = _world(sqlite_session, repo)
    # A person's or an agent's text naming the other task is not an observation.
    task_events.record(
        sqlite_session,
        widths,
        "integration",
        task_events.PERSON,
        text="merge task side please",
        payload={"overlap": {"with": side.id, "subject": "workspace.git.overlap"}},
    )
    sqlite_session.commit()
    engine = sqlite_session.get_bind()
    assert git_workflow.overlapping_done(sqlite_session, widths.id) == []
    assert "update_from" not in git_workflow.task_spec(
        engine, sprint.company_id, widths.id
    )


def test_recording_tolerates_any_reply_and_never_raises():
    assert branch_overlap.record_updates(None, 1, {"updated": []}) == []
    assert branch_overlap.record_updates(object(), None, {"updated": []}) == []
    assert branch_overlap.record_updates(object(), 1, None) == []
    # A broken engine is logged, not raised.
    assert (
        branch_overlap.record_updates(object(), 1, {"updated": [{"state": "merged"}]})
        == []
    )
    text = branch_overlap.update_text(
        {
            "branch": "fabrique/task-1",
            "state": "resolved",
            "source": "a" * 40,
            "commit": "b" * 40,
            "resolved": [{"path": "en.json", "method": "union-json"}],
        }
    )
    assert "resolved by rule (union-json)" in text and "never a rebase" in text
