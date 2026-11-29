"""A sprint's integration as a queue, through the API (issue #781, points 6 and 2).

A branch that conflicts is skipped and the ones after it are still merged,
except those that build on it (the request names each branch's
dependencies); every conflict is recorded, the first stays the row's
``conflict``; a conflict the daemon resolves by rule (JSON keys added on both
sides) is committed and recorded in ``details["resolved"]``. Real git in
``tmp_path``; the shared fakes and rows are in ``sprint_integration_helpers``.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from services.release import integration_events, integration_queue

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import sprint_integration_helpers
import test_git_workflow
from sprint_integration_helpers import _Daemon, _deliver, _sprint, _task
from test_git_workflow import _member

published_repo = sprint_integration_helpers.published_repo
suite = sprint_integration_helpers.suite
enforcement = test_git_workflow.enforcement


def _json(value):
    return json.dumps(value, indent=2) + "\n"


def test_the_queue_merges_past_a_conflict_skips_its_dependents_and_resolves_json(
    sqlite_session, test_client, published_repo, suite, enforcement, monkeypatch
):
    root, _, _ = published_repo
    company, sprint = _sprint(sqlite_session, root)
    one = _task(sqlite_session, sprint, "One")
    two = _task(sqlite_session, sprint, "Two")
    three = _task(sqlite_session, sprint, "Builds on two", depends_on=[two.id])
    four = _task(sqlite_session, sprint, "Four")
    _deliver(root, one.id, {"app.py": "x = 1\n", "en.json": _json({"one": "1"})})
    _deliver(root, two.id, {"app.py": "x = 2\n"})
    _deliver(root, three.id, {"c.py": "c = 3\n"}, [f"fabrique/task-{two.id}"])
    _deliver(root, four.id, {"en.json": _json({"four": "4"})})
    manager = _member(sqlite_session, company.id, "Manager")
    nats = _Daemon()
    monkeypatch.setattr(test_client.app.state, "nats_client", nats)

    body = test_client.post(f"/v1/sprints/{sprint.id}/integrate", headers=manager)

    assert body.status_code == 201, body.text
    row = body.json()
    [(_, spec)] = nats.requests
    assert spec["depends_on"] == {
        f"fabrique/task-{three.id}": [f"fabrique/task-{two.id}"]
    }
    assert row["status"] == "conflict"
    assert row["conflict"]["task_id"] == two.id
    states = {t["task_id"]: t["state"] for t in row["tasks"]}
    assert states == {
        one.id: "merged",
        two.id: "conflict",
        three.id: "skipped",
        four.id: "merged",
    }
    details = row["details"]
    assert [c["task_id"] for c in details["conflicts"]] == [two.id]
    assert details["skipped"] == [
        {
            "task_id": three.id,
            "branch": f"fabrique/task-{three.id}",
            "after": [f"fabrique/task-{two.id}"],
        }
    ]
    [resolved] = details["resolved"]
    assert resolved["task_id"] == four.id
    assert resolved["files"] == [{"path": "en.json", "method": "union-json"}]


def test_an_older_daemon_s_single_conflict_is_still_read():
    reply = {
        "conflict": {"branch": "fabrique/task-2", "files": ["a.py"], "message": "m"},
        "merged": [{"branch": "fabrique/task-1", "commit": "c1"}],
    }
    task_of = {"fabrique/task-1": 1, "fabrique/task-2": 2}
    details = integration_queue.details(reply, task_of)
    assert details["conflicts"] == [
        {"task_id": 2, "branch": "fabrique/task-2", "files": ["a.py"], "message": "m"}
    ]
    assert (details["skipped"], details["resolved"]) == ([], [])
    context = {
        "tasks": [{"task_id": n, "branch": f"fabrique/task-{n}"} for n in (1, 2, 3)]
    }
    states = [t["state"] for t in integration_queue.task_states(context, reply)]
    assert states == ["merged", "conflict", "not_attempted"]


def test_each_task_s_event_names_its_own_conflict_and_what_it_waits_for():
    row = SimpleNamespace(
        id=7,
        sprint_id=3,
        branch="fabrique/sprint-3",
        conflict={"branch": "fabrique/task-2", "files": ["a.py"]},
        details={
            "conflicts": [
                {"branch": "fabrique/task-2", "files": ["a.py"]},
                {"branch": "fabrique/task-4", "files": ["b.py"]},
            ],
            "skipped": [{"branch": "fabrique/task-3", "after": ["fabrique/task-2"]}],
        },
    )

    second = integration_events.text_for(
        row, {"state": "conflict", "branch": "fabrique/task-4"}
    )
    assert "(b.py)" in second
    skipped = integration_events.text_for(
        row, {"state": "skipped", "branch": "fabrique/task-3"}
    )
    assert "builds on fabrique/task-2" in skipped
