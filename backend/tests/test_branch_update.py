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
import git_resolve
from models import Agent
from services.loop import branch_overlap, task_branch_resolution
from services.tasks import board, task_events
from services.tools import task_worktree
from services.workspace import daemon_liveness, git_workflow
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


# DevOps keeps both sides of the TaskDetails.tsx region; then it drops one.
BOTH = "=== TaskDetails.tsx region 1\nwide\nside\n=== end\n"
ONE_SIDE = "=== TaskDetails.tsx region 1\nwide\n=== end\n"


def _daemon(subject, payload, _timeout):
    assert subject == "workspace.git.resolve"
    return git_resolve.resolve(
        payload["workspace_root"],
        payload["branch"],
        payload["merge"],
        payload["files"],
        payload["resolver"],
    )


def _devops(monkeypatch, session, sprint, answer, announced=True):
    session.add(
        Agent(company_id=sprint.company_id, role="DevOps", name="Ops", model="m")
    )
    session.commit()
    monkeypatch.setattr(
        task_branch_resolution.company_models, "resolve", lambda *a: "devops-model"
    )
    monkeypatch.setattr(
        daemon_liveness, "announces", lambda subject, feature=None: announced
    )
    prompts = []

    def ask(_company, _model, _system, prompt):
        prompts.append(prompt)
        return answer

    return prompts, ask


def test_devops_resolves_the_update_conflict_on_the_task_branch_verified_by_the_daemon(
    monkeypatch,
    sqlite_session,
    repo,  # noqa: F811
):
    sprint, side, widths, _gone = _world(sqlite_session, repo)
    _check(sqlite_session, repo, sprint, widths)
    engine = sqlite_session.get_bind()
    prompts, ask = _devops(monkeypatch, sqlite_session, sprint, BOTH)
    spec = git_workflow.task_spec(engine, sprint.company_id, widths.id)
    reply = _prepare(repo, spec)
    (update,) = reply["updated"]
    assert update["state"] == "conflict"
    (stage,) = update["stages"]  # the regions DevOps answers, at the final HEAD
    assert (stage["regions"][0]["ours"], stage["regions"][0]["theirs"]) == (
        "wide\n",
        "side\n",
    )

    done = task_branch_resolution.resolve_updates(
        engine, sprint.company_id, widths.id, reply, _daemon, ask
    )

    (prompt,) = prompts
    assert "into\nthis task's own branch" in prompt and "Page widths" in prompt
    (entry,) = done["updated"]
    assert "stages" not in entry  # never on the run's evidence
    assert entry["state"] == "resolved"
    assert entry["resolved"] == [{"path": "TaskDetails.tsx", "method": "devops"}]
    note = entry["resolution"]
    assert note["status"] == "committed" and note["resolver"] == "DevOps (devops-model)"
    assert note["claim"]["files"] == [
        {"path": "TaskDetails.tsx", "regions": ["wide\nside\n"]}
    ]
    assert note["observed"]["file_checks"][0]["ok"] is True
    branch = f"fabrique/task-{widths.id}"
    head = git(repo, "rev-parse", branch).strip()
    assert done["head"] == entry["commit"] == head
    # A merge on the task's own branch, never a rebase: both parents kept.
    assert git(repo, "rev-parse", f"{head}^1").strip() == update["parent"]
    git(repo, "merge-base", "--is-ancestor", f"fabrique/task-{side.id}", branch)
    assert (
        git(repo, "show", f"{branch}:TaskDetails.tsx")
        == "header\nbody\nwide\nside\nfooter"
    )
    assert "verified by La Fabrique" in git(repo, "log", "-1", "--format=%B", branch)

    assert branch_overlap.record_updates(engine, widths.id, done) == [
        f"fabrique/task-{side.id}"
    ]
    sqlite_session.expire_all()
    (seen,) = _updates(sqlite_session, widths.id)
    assert seen["state"] == "resolved" and seen["resolution"]["status"] == "committed"
    # Prepared again: the done task's branch is already in.
    again = _prepare(repo, git_workflow.task_spec(engine, sprint.company_id, widths.id))
    assert again["updated"][0]["state"] == "already"


def test_a_resolution_that_drops_a_side_writes_nothing_and_is_not_asked_again(
    monkeypatch,
    sqlite_session,
    repo,  # noqa: F811
):
    sprint, _side, widths, _gone = _world(sqlite_session, repo)
    _check(sqlite_session, repo, sprint, widths)
    engine = sqlite_session.get_bind()
    prompts, ask = _devops(monkeypatch, sqlite_session, sprint, ONE_SIDE)
    spec = git_workflow.task_spec(engine, sprint.company_id, widths.id)
    branch = f"fabrique/task-{widths.id}"
    before = git(repo, "rev-parse", branch).strip()

    done = task_branch_resolution.resolve_updates(
        engine, sprint.company_id, widths.id, _prepare(repo, spec), _daemon, ask
    )

    (entry,) = done["updated"]
    assert entry["state"] == "conflict" and "stages" not in entry
    note = entry["resolution"]
    assert note["status"] == "checks_failed"
    (checks,) = note["observed"]["file_checks"]
    assert checks["lost"] == {"theirs": ["side"]}
    assert git(repo, "rev-parse", branch).strip() == before
    assert done["head"] == before
    branch_overlap.record_updates(engine, widths.id, done)
    sqlite_session.expire_all()
    event = next(
        e
        for e in task_events.for_task(sqlite_session, widths.id)
        if "branch_update" in (e.payload or {})
    )
    assert "DevOps's resolution was checks_failed" in event.payload["text"]
    # The same done commit: DevOps is not asked again, the integration meets it.
    task_branch_resolution.resolve_updates(
        engine, sprint.company_id, widths.id, _prepare(repo, spec), _daemon, ask
    )
    assert len(prompts) == 1


def test_nothing_is_asked_without_the_feature_or_a_devops_agent(
    monkeypatch,
    sqlite_session,
    repo,  # noqa: F811
):
    sprint, _side, widths, _gone = _world(sqlite_session, repo)
    _check(sqlite_session, repo, sprint, widths)
    engine = sqlite_session.get_bind()
    prompts, ask = _devops(monkeypatch, sqlite_session, sprint, BOTH, announced=None)
    spec = git_workflow.task_spec(engine, sprint.company_id, widths.id)
    done = task_branch_resolution.resolve_updates(
        engine, sprint.company_id, widths.id, _prepare(repo, spec), _daemon, ask
    )
    (entry,) = done["updated"]
    assert entry["state"] == "conflict" and "resolution" not in entry
    assert "stages" not in entry and prompts == []
    # The daemon refuses a task branch brought up to date with a non-task branch.
    try:
        git_resolve.resolve(str(repo), f"fabrique/task-{widths.id}", "main", [], "t")
    except git_resolve.GitError as exc:
        assert "another task's branch" in str(exc)
    else:
        raise AssertionError("a non-task branch was accepted")
    # Outside an attempt that prepared a worktree, there is no bridge to ask on.
    task_worktree.leave()
    try:
        task_worktree.request("workspace.git.resolve", {}, 1.0)
    except RuntimeError as exc:
        assert "no task worktree" in str(exc)
    else:
        raise AssertionError("asked without a prepared worktree")


def test_a_task_brought_up_to_date_regenerates_a_lock_file_or_says_why(
    monkeypatch,
    sqlite_session,
    repo,  # noqa: F811
):
    sprint, side, widths, _gone = _world(sqlite_session, repo)
    _check(sqlite_session, repo, sprint, widths)
    engine = sqlite_session.get_bind()
    monkeypatch.setattr(
        task_worktree, "subject_to_ask", lambda: "workspace.git.prepare"
    )
    sent = []

    def request(subject, payload, timeout):
        sent.append((payload, timeout))
        return {"ok": False, "error": "stop here"}

    task_worktree.enter(
        request, lambda _c: str(repo), sprint.company_id, widths.id, engine
    )
    task_worktree.enter(
        request, lambda _c: str(repo), sprint.company_id, side.id, engine
    )
    (updating, longer), (plain, usual) = sent
    # Only a preparation that merges an overlapping branch may take that long.
    assert updating["lock_files"]["sandbox"]["network"] is True
    assert "lock_files" not in plain and longer > usual

    # The manifest is DevOps's, the lock file the daemon's: asked together.
    monkeypatch.setattr(
        daemon_liveness, "announces", lambda subject, feature=None: True
    )
    _prompts, ask = _devops(monkeypatch, sqlite_session, sprint, BOTH)
    branch = f"fabrique/task-{side.id}"
    region = {"ours": "wide\n", "base": "", "theirs": "side\n"}
    waiting = {"path": "uv.lock", "state": "waiting"}
    entry = {
        "branch": branch,
        "state": "conflict",
        "source": "a" * 40,
        "files": ["TaskDetails.tsx", "uv.lock"],
        "stages": [
            {"path": "TaskDetails.tsx", "regions": [region]},
            {"path": "uv.lock", "lock_file": True},
        ],
        "lock_files": [waiting],
    }
    reply = {
        "ok": True,
        "worktree": "/w",
        "branch": f"fabrique/task-{widths.id}",
        "updated": [entry],
    }
    sent.clear()
    task_branch_resolution.resolve_updates(
        engine, sprint.company_id, widths.id, reply, request, ask
    )
    ((payload, _timeout),) = sent
    assert [f["path"] for f in payload["files"]] == ["TaskDetails.tsx"]
    assert payload["lock_files"]["timeout_seconds"] > 0

    entry["lock_files"] = [{**waiting, "state": "person", "reason": "no sandbox"}]
    assert "Not regenerated: uv.lock: no sandbox" in branch_overlap.update_text(entry)
    sent.clear()
    task_branch_resolution.resolve_updates(
        engine, sprint.company_id, widths.id, reply, request, ask
    )
    assert sent == []
