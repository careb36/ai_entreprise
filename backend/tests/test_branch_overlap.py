"""A conflict between task branches written on both timelines after a delivery (issue #781).

Sprint 5 (2026-11-28): tasks 19 and 20 both edited ``TaskDetails.tsx`` and
nothing said so until the sprint's integration. After a delivery the backend
asks the daemon (``workspace.git.overlap``) and writes each conflict on both
tasks as the System's ``integration`` event: an observation that moves no task
(``services/loop/branch_overlap.py``). Real git in ``tmp_path``, the daemon's
module behind a fake NATS client.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from services.loop import branch_overlap
from services.tasks import board, task_events
from services.workspace import daemon_liveness
from sprint_integration_helpers import _deliver, _sprint, _task
from test_git_workflow import git, repo  # noqa: F401 - repo is a fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_overlap


class _Nats:
    def __init__(self):
        self.requests = []

    async def request(self, subject, payload, timeout=5.0):
        self.requests.append((subject, payload))
        assert subject == "workspace.git.overlap"
        return git_overlap.overlap(
            payload["workspace_root"], payload["branch"], payload["others"]
        )


def _world(session, root):
    (root / "TaskDetails.tsx").write_text("header\nbody\nfooter\n")
    git(root, "add", "TaskDetails.tsx")
    git(root, "commit", "-q", "-m", "base")
    _company, sprint = _sprint(session, root)
    side = _task(session, sprint, "Side column", status="done")
    widths = _task(session, sprint, "Page widths", status="in_progress")
    gone = _task(session, sprint, "Dropped", status="discarded")
    _deliver(root, side.id, {"TaskDetails.tsx": "header\nbody\nside\nfooter\n"})
    _deliver(root, widths.id, {"TaskDetails.tsx": "header\nbody\nwide\nfooter\n"})
    _deliver(root, gone.id, {"TaskDetails.tsx": "header\nbody\ngone\nfooter\n"})
    return sprint, side, widths, gone


def _check(session, root, sprint, item, nats=None):
    engine = session.get_bind()
    git_spec = {"repository": str(root), "branch": f"fabrique/task-{item.id}"}
    return asyncio.run(
        branch_overlap.check(nats or _Nats(), engine, sprint.id, item.id, git_spec)
    )


def test_a_conflict_is_written_on_both_tasks_once(sqlite_session, repo):  # noqa: F811
    sprint, side, widths, gone = _world(sqlite_session, repo)
    nats = _Nats()
    written = _check(sqlite_session, repo, sprint, widths, nats)
    assert sorted(written) == sorted([widths.id, side.id])
    # A discarded task's branch is never asked about.
    assert nats.requests[0][1]["others"] == [f"fabrique/task-{side.id}"]
    sqlite_session.expire_all()
    for own, peer in ((widths, side), (side, widths)):
        (event,) = [
            e
            for e in task_events.for_task(sqlite_session, own.id)
            if e.event_type == "integration"
        ]
        overlap = event.payload["overlap"]
        assert overlap["observed"] is True
        assert overlap["with"] == peer.id
        assert overlap["files"] == ["TaskDetails.tsx"]
        assert overlap["delivered_task"] == widths.id
        assert (
            overlap["commit"]
            == git(repo, "rev-parse", f"fabrique/task-{own.id}").strip()
        )
        assert event.payload["text"].startswith(board.OVERLAP_PREFIX)
        assert event.payload["verdict"] is None and not event.payload["needs_person"]
    # The note is not a verdict and moves no task.
    item = sqlite_session.get(type(side), side.id)
    assert item.status == "done"
    assert board.verdict_comments(item.comments) == []
    # The same conflict after a rework: not written again.
    assert _check(sqlite_session, repo, sprint, widths) == []
    assert gone.status == "discarded"


def test_no_conflict_writes_nothing(sqlite_session, repo):  # noqa: F811
    (repo / "a.ts").write_text("a\n")
    git(repo, "add", "a.ts")
    git(repo, "commit", "-q", "-m", "base")
    _company, sprint = _sprint(sqlite_session, repo)
    one = _task(sqlite_session, sprint, "One", status="in_progress")
    two = _task(sqlite_session, sprint, "Two", status="todo")
    _deliver(repo, one.id, {"b.ts": "b\n"})
    # Task two has not delivered: its branch is missing.
    assert _check(sqlite_session, repo, sprint, one) == []
    assert task_events.for_task(sqlite_session, two.id) == []


def test_a_failing_daemon_is_only_logged(sqlite_session, repo):  # noqa: F811
    sprint, _side, widths, _gone = _world(sqlite_session, repo)

    class _Down:
        async def request(self, *a, **k):
            raise TimeoutError("nobody answered")

    assert _check(sqlite_session, repo, sprint, widths, _Down()) == []


def test_scheduled_only_with_a_task_branch_and_the_subject_announced(monkeypatch):
    git_spec = {"git": {"repository": "/r", "branch": "fabrique/task-1"}}
    monkeypatch.setattr(daemon_liveness, "announces", lambda *a, **k: None)
    assert branch_overlap.schedule(None, None, 1, 1, git_spec) is None
    monkeypatch.setattr(daemon_liveness, "announces", lambda *a, **k: True)
    assert branch_overlap.schedule(None, None, 1, 1, {"git": {}}) is None
    assert branch_overlap.schedule(None, None, None, 1, git_spec) is None
    started = []

    async def fake_check(*args):
        started.append(args)
        return []

    monkeypatch.setattr(branch_overlap, "check", fake_check)

    async def deliver():
        task = branch_overlap.schedule(None, None, 1, 1, git_spec)
        assert task is not None
        await task

    asyncio.run(deliver())
    assert started and not branch_overlap._TASKS
