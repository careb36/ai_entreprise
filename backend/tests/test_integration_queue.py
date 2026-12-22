"""A sprint's integration as a queue, through the API (issue #781, points 6 and 2).

A branch that conflicts is skipped and the ones after it are still merged,
except those that build on it (the request names each branch's
dependencies); every conflict is recorded, the first stays the row's
``conflict``; a conflict the daemon resolves by rule (JSON keys added on both
sides) is committed and recorded in ``details["resolved"]``. Real git in
``tmp_path``; the shared fakes and rows are in ``sprint_integration_helpers``.
"""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from config import settings
from services.contracts import conflict_prompt, lock_files
from services.release import (
    conflict_resolution,
    integration_events,
    integration_queue,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import lock_files as daemon_lock_files
import sandbox as sandbox_module
import sprint_integration_helpers
import stack_image
import test_git_workflow
from sprint_integration_helpers import _Daemon, _deliver, _sprint, _task
from test_conflict_resolution import ANSWER, CONFLICT, STAGES, _rows, _setup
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


# --- a dependency lock file in conflict (issue #1014) ------------------------


def _npm(*names):
    deps = {n: "^1.0.0" for n in names}
    lock = {"lockfileVersion": 3, "packages": {"": {"dependencies": deps}}}
    return {
        "package.json": _json({"dependencies": deps}),
        "package-lock.json": _json(lock),
    }


def _two_dependencies(session, root):
    company, sprint = _sprint(session, root)
    company.delivery_sandbox = "container"
    session.add(company)
    session.commit()
    one = _task(session, sprint, "One")
    two = _task(session, sprint, "Two")
    _deliver(root, one.id, _npm("a", "b"))
    _deliver(root, two.id, _npm("a", "c"))
    return company, sprint, two


def _integrated(client, monkeypatch, company, sprint, session):
    manager = _member(session, company.id, "Manager")
    nats = _Daemon()
    monkeypatch.setattr(client.app.state, "nats_client", nats)
    done = client.post(f"/v1/sprints/{sprint.id}/integrate", headers=manager)
    assert done.status_code == 201, done.text
    plan = client.get(f"/v1/sprints/{sprint.id}/integration", headers=manager)
    [(_, spec)] = [r for r in nats.requests if r[0] == "workspace.git.integrate"]
    return done.json(), plan.json()["history"][0], spec["lock_files"]


def test_a_regenerated_lock_file_is_recorded_with_what_the_daemon_observed(
    sqlite_session, test_client, published_repo, suite, enforcement, monkeypatch
):
    root, _, _ = published_repo
    company, sprint, two = _two_dependencies(sqlite_session, root)

    def run(command, cwd, _box, _seconds):
        if not command.endswith("--version"):
            (Path(cwd) / "package-lock.json").write_text(
                _npm("a", "b", "c")["package-lock.json"]
            )
        return {"exit_code": 0, "stdout": "10.9.9", "stderr": "", "sandbox": {}}

    monkeypatch.setattr(sandbox_module, "run_sandboxed", run)
    monkeypatch.setattr(sandbox_module, "container_runtime", lambda: "docker")
    monkeypatch.setattr(stack_image, "ensure", lambda *_a: {"image": "stack:1"})
    row, seen, asked = _integrated(
        test_client, monkeypatch, company, sprint, sqlite_session
    )

    assert row["conflict"] is None and row["details"].get("reason") is None
    [lock] = seen["lock_files"]
    assert lock["branch"] == f"fabrique/task-{two.id}"
    assert (lock["path"], lock["state"]) == ("package-lock.json", "regenerated")
    assert lock["observed"]["exit_code"] == 0
    assert lock["observed"]["sha256_before"] != lock["observed"]["sha256_after"]
    # The installs' network and time, in the company's sandbox.
    assert asked["sandbox"]["mode"] == "container" and asked["sandbox"]["network"]
    assert asked["timeout_seconds"] == settings.DELIVERY_INSTALL_TIMEOUT_SECONDS


def test_a_lock_file_left_to_a_person_says_why(
    sqlite_session, test_client, published_repo, suite, enforcement, monkeypatch
):
    root, _, _ = published_repo
    company, sprint, _two = _two_dependencies(sqlite_session, root)
    monkeypatch.setattr(settings, "DELIVERY_INSTALL_ENABLED", False)

    def none():
        raise sandbox_module.SandboxUnavailable("no container runtime was found")

    monkeypatch.setattr(sandbox_module, "container_runtime", none)
    row, seen, asked = _integrated(
        test_client, monkeypatch, company, sprint, sqlite_session
    )

    assert asked["sandbox"]["network"] is False  # No install may use it either.
    assert row["status"] == "conflict"
    assert "no container runtime was found" in row["details"]["reason"]
    [lock] = seen["lock_files"]
    assert lock["state"] == "person" and "observed" in lock
    # DevOps is not asked, whatever the daemon said of the other files.
    assert not conflict_prompt.resolvable(row["conflict"])


def test_the_daemon_and_the_backend_name_the_same_lock_files():
    assert lock_files.NAMES == daemon_lock_files.NAMES
    assert lock_files.is_lock_file("web/Cargo.lock")
    assert not lock_files.is_lock_file("package.json")


# --- a lock file beside the files DevOps answers for (issue #1014) -----------

LOCKED = {
    **CONFLICT,
    "files": ["page.py", "uv.lock"],
    "stages": [*STAGES, {"path": "uv.lock", "lock_file": True}],
    "lock_files": [{"path": "uv.lock", "state": "waiting", "reason": "waits"}],
}


def test_devops_is_never_asked_about_a_lock_file():
    assert conflict_prompt.resolvable(LOCKED)
    assert "uv.lock" not in conflict_prompt.prompt_for(LOCKED, [])
    files, why = conflict_prompt.parse(ANSWER, LOCKED["stages"])
    assert why is None and [f["path"] for f in files] == ["page.py"]
    _none, why = conflict_prompt.parse(
        ANSWER + "=== uv.lock region 1\nx\n=== end\n", LOCKED["stages"]
    )
    assert "not in conflict" in why
    # Left to a person, alone, or sent whole by an older daemon: nobody is asked.
    person = [{"path": "uv.lock", "state": "person", "reason": "no sandbox"}]
    alone = {"files": ["uv.lock"], "stages": LOCKED["stages"][1:]}
    older = [*STAGES, {**STAGES[0], "path": "uv.lock"}]
    for conflict in (
        {**LOCKED, "lock_files": person},
        {**LOCKED, **alone},
        {**CONFLICT, "files": LOCKED["files"], "stages": older},
    ):
        assert not conflict_prompt.resolvable(conflict)


def test_the_daemon_is_asked_to_regenerate_it_after_the_answer(
    monkeypatch, sqlite_session
):
    _sprint, row = _rows(sqlite_session)
    row.conflict = LOCKED
    sqlite_session.add(row)
    sqlite_session.commit()
    observed = [{"path": "uv.lock", "state": "person", "reason": "uv exited 1"}]
    report = {
        "ok": False,
        "commit": None,
        "files": [],
        "problems": ["uv.lock: uv exited 1"],
        "lock_files": observed,
    }
    engine, sent = _setup(monkeypatch, sqlite_session, ANSWER, report)
    note = asyncio.run(conflict_resolution.resolve(None, engine, row.id))
    ((_subject, body),) = sent
    assert [f["path"] for f in body["files"]] == ["page.py"]
    assert body["lock_files"]["sandbox"]["network"] is True
    assert note["status"] == "checks_failed"
    # What the daemon saw of the lock file is its observation, never DevOps's claim.
    assert note["observed"]["lock_files"] == observed
    assert "uv.lock" not in str(note["claim"])
    _part, wait = conflict_resolution.lock_files_part(
        sqlite_session, row.company_id, CONFLICT
    )
    assert (_part, wait) == ({}, conflict_resolution.RESOLVE_TIMEOUT_SECONDS)
