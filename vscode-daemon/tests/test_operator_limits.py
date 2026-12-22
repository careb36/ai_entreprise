"""What the daemon's operator allows on their computer (``operator_limits.py``, issue #953).

Every request passes one check before its handler: the folder it names is
under a project root once links are resolved, a command without isolation
runs only where the operator said so, and only the variables the operator
lists reach the sandbox. The daemon announces the three limits.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import daemon
import git_workspace
import operator_limits as limits
import pytest
from jsonschema import Draft202012Validator

SCHEMAS = Path(__file__).resolve().parents[1] / "protocol" / "schemas" / "v1"


class _NC:
    max_payload = 1024 * 1024

    def __init__(self):
        self.published = []

    async def publish(self, subject, data, **_kwargs):
        self.published.append((subject, json.loads(data)))


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder with a project, and none of the operator's settings."""
    for name in (limits.ROOTS_ENV, limits.SANDBOX_ENV, limits.ENV_ALLOW_ENV, "WORKSPACE_ROOT",
                 "FABRIQUE_SELF_HOST_ROOT", "FABRIQUE_SELF_HOST_SOURCE"):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path.resolve() / "home"
    (folder / "code" / "app").mkdir(parents=True)
    (tmp_path / "elsewhere" / "app").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.setattr(limits, "own_checkouts", lambda: [])
    return folder


def ask(subject, body):
    nc = _NC()
    msg = SimpleNamespace(subject=subject, data=json.dumps(body).encode(), reply="_INBOX.backend.t")
    asyncio.run(dict(daemon.subscriptions(nc))[subject](msg))
    replies = [b for s, b in nc.published if s == msg.reply]
    assert len(replies) == 1, nc.published
    return replies[0]


def ok(path, **kwargs):
    return limits.refusal(str(path), **kwargs) is None


# -- the project roots ------------------------------------------------------


def test_unset_the_root_is_the_home_folder(home, tmp_path):
    assert ok(home / "code" / "app") and ok("~/code/app") and ok(home / "not-there-yet")
    assert not ok(home), "the home folder itself is not a project"
    assert not ok(tmp_path / "elsewhere" / "app")
    assert not ok(home.parent) and not ok("/") and not ok("  ")
    assert not ok(f"{home}/code/../../elsewhere/app")


def test_the_listed_folders_replace_the_default(home, tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    monkeypatch.setenv(limits.ROOTS_ENV, os.pathsep.join([str(other), "~/code"]))
    assert ok(other) and ok(other / "app") and ok(home / "code" / "app")
    assert not ok(home / "documents")
    assert not ok(tmp_path / "elsewhere-too"), "a name that starts alike is another folder"


def test_a_setting_with_nothing_usable_allows_nothing_and_says_so(home, monkeypatch):
    monkeypatch.setenv(limits.ROOTS_ENV, "code")
    assert not ok(home / "code" / "app")
    assert ask("workspace.browse", {})["error"]["status"] == 403
    assert any("not an absolute path" in p for p in limits.status()["project_roots"]["problems"])


def test_the_machine_s_own_folders_are_roots_too(home, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "elsewhere"))
    assert ok(tmp_path / "elsewhere" / "app")


def test_links_are_resolved(home, tmp_path):
    (home / "code" / "out").symlink_to(tmp_path / "elsewhere")
    (tmp_path / "in").symlink_to(home / "code")
    assert not ok(home / "code" / "out" / "app")
    assert ok(tmp_path / "in" / "app")


def test_hidden_folders_are_refused_unless_listed(home, monkeypatch):
    for name in (".ssh", ".config/app", "code/.cache/app"):
        (home / name).mkdir(parents=True)
        assert not ok(home / name)
    monkeypatch.setenv(limits.ROOTS_ENV, str(home / ".config"))
    assert ok(home / ".config" / "app")


@pytest.mark.parametrize("platform, name", [("darwin", "Library"), ("win32", "AppData")])
def test_the_home_s_application_data_is_refused(home, monkeypatch, platform, name):
    assert ok(home / name / "x")
    monkeypatch.setattr(limits.sys, "platform", platform)
    assert not ok(home / name / "x")


def test_a_task_s_worktree_follows_its_project(home, tmp_path, monkeypatch):
    assert limits.WORKTREES_DIR == git_workspace.WORKTREES_DIR
    worktrees = home / "code" / "app" / ".git" / "fabrique-worktrees"
    (worktrees / "fabrique__task-1").mkdir(parents=True)
    assert ok(worktrees / "fabrique__task-1")
    assert not ok(worktrees) and not ok(worktrees.parent) and not ok(worktrees.parent / "hooks")
    hidden = home / ".x" / ".git" / "fabrique-worktrees" / "t"
    assert not ok(hidden)
    monkeypatch.setenv(limits.ROOTS_ENV, str(home / "code" / "app"))
    assert ok(worktrees / "fabrique__task-1")


def test_la_fabrique_s_own_checkout_is_refused_unless_listed(home, monkeypatch):
    own = home / "code" / "le-fabrique"
    (own / "backend").mkdir(parents=True)
    monkeypatch.setattr(limits, "own_checkouts", lambda: [own])
    assert not ok(own) and not ok(own / "backend")
    assert not ok(home / "code"), "a project that contains it"
    assert ok(home / "code", browsing=True) and not ok(own, browsing=True)
    assert ok(home / "code" / "app")
    monkeypatch.setenv(limits.ROOTS_ENV, str(own))
    assert ok(own) and ok(own / "backend")


def test_the_daemon_finds_its_own_checkout():
    assert Path(__file__).resolve().parents[2] in limits.own_checkouts()


def _folder_subjects():
    for path in sorted(SCHEMAS.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        request = doc["$defs"].get("request", {}).get("properties", {})
        if doc["x-kind"] == "request" and ("workspace_root" in request or doc["x-subject"] in limits.FOLDER_SUBJECTS):
            yield doc["x-subject"]


@pytest.mark.parametrize("subject", _folder_subjects())
def test_every_request_that_names_a_folder_is_refused_outside_the_roots(home, tmp_path, subject):
    outside = tmp_path / "elsewhere" / "app"
    field = "path" if subject in limits.FOLDER_SUBJECTS else "workspace_root"
    reply = ask(subject, {field: str(outside), "files": [{"path": "a.txt", "content": "a"}],
                          "command": "echo ran", "sandbox": {"mode": "container"}})
    assert limits.ROOTS_ENV in json.dumps(reply)
    assert list(outside.iterdir()) == []
    doc = json.loads((SCHEMAS / f"{subject}.json").read_text(encoding="utf-8"))
    schema = {**doc, "$ref": "#/$defs/reply"}
    assert not list(Draft202012Validator(schema).iter_errors(reply)), reply


def test_a_request_that_names_no_folder_is_held_to_the_same_roots(home, tmp_path, monkeypatch):
    monkeypatch.setenv(limits.ROOTS_ENV, str(tmp_path / "elsewhere"))
    assert limits.ROOTS_ENV in ask("workspace.execute", {"command": "echo ran"})["error"]


def test_a_queued_delivery_is_held_to_the_same_roots(home, tmp_path, monkeypatch):
    monkeypatch.setenv("FABRIQUE_DAEMON_STATE", str(tmp_path / "state"))
    outside = tmp_path / "elsewhere" / "app"
    sent = []

    class _JS:
        async def publish(self, subject, data, headers=None):
            sent.append(json.loads(data))

    class _Msg:
        data = json.dumps({"job_id": "j1", "workspace_root": str(outside),
                           "files": [{"path": "a.txt", "content": "a"}]}).encode()

        async def ack(self):
            pass

    asyncio.run(daemon.process_queued_delivery(_NC(), _JS(), _Msg()))
    assert sent[0]["ok"] is False and limits.ROOTS_ENV in sent[0]["error"]
    assert list(outside.iterdir()) == []


def test_the_folder_picker_offers_only_what_may_be_opened(home, tmp_path, monkeypatch):
    (home / "code" / "out").symlink_to(tmp_path / "elsewhere")
    first = ask("workspace.browse", {})
    assert first["path"] == str(home) and first["parent"] is None
    assert [r["path"] for r in first["roots"]] == [str(home)]
    inside = ask("workspace.browse", {"path": str(home / "code")})
    assert [e["name"] for e in inside["entries"]] == ["app"] and inside["parent"] == str(home)
    monkeypatch.setenv(limits.ROOTS_ENV, str(home / "code"))
    only = ask("workspace.browse", {})
    assert only["path"] == str(home / "code") and only["parent"] is None
    assert [s["path"] for s in only["shortcuts"]] == [str(home / "code")]


# -- host mode ---------------------------------------------------------------


@pytest.mark.parametrize("sandbox", [None, {"mode": "host"}, {"mode": " HOST "}, {}])
@pytest.mark.parametrize("floor", ["", "contaner"])
def test_host_mode_runs_only_where_the_operator_allows_it(home, monkeypatch, sandbox, floor):
    monkeypatch.setenv(limits.SANDBOX_ENV, floor)
    body = {"workspace_root": str(home / "code" / "app"), "command": "echo ran > ran.txt"}
    if sandbox is not None:
        body["sandbox"] = sandbox
    refused = ask("workspace.execute", body)
    assert refused["success"] is False and refused["error"].startswith("sandbox unavailable: host mode is off")
    app = ask("workspace.app.check", {**body, "start_command": "echo ran > ran.txt", "port": 59322})
    assert app["error"].startswith("sandbox unavailable: host mode is off")
    assert not (home / "code" / "app" / "ran.txt").exists()

    monkeypatch.setenv(limits.SANDBOX_ENV, "host")
    assert ask("workspace.execute", body)["success"] is True
    assert (home / "code" / "app" / "ran.txt").exists()


def test_a_floor_still_raises_a_host_request(home, monkeypatch):
    monkeypatch.setenv(limits.SANDBOX_ENV, "container")
    monkeypatch.setenv("FABRIQUE_SANDBOX_RUNTIME", "fabrique-no-such-runtime")
    reply = ask("workspace.execute", {"workspace_root": str(home / "code" / "app"), "command": "echo hi"})
    assert "container mode needs" in reply["error"]
    assert limits.status()["host_mode"] == {"allowed": False, "required": "container"}


# -- the sandbox's variables --------------------------------------------------


def test_only_the_listed_variables_reach_the_sandbox_and_the_rest_are_reported(home, monkeypatch):
    import sandbox

    seen = []

    def run(argv, *args, **kwargs):
        seen.append(argv)
        return {"exit_code": 0, "stdout": "", "stderr": "", "timed_out": False, "output_truncated": False}

    monkeypatch.setattr(sandbox, "run_bounded", run)
    monkeypatch.setattr(sandbox.shutil, "which", lambda name, **_: f"/usr/bin/{name}")
    names = ["PROJECT_MODE", "OTHER", "NATS_URL", "FABRIQUE_DAEMON_STATE", "nats_seed", "WORKSPACE_ROOT"]
    for name in names:
        monkeypatch.setenv(name, f"value-of-{name}")
    monkeypatch.setenv("WORKSPACE_ROOT", str(home / "code"))
    body = {"workspace_root": str(home / "code" / "app"), "command": "true",
            "sandbox": {"mode": "bwrap", "env": names, "env_refused": ["FORGED"]}}

    nothing = ask("workspace.execute", body)["sandbox"]
    assert nothing["env"] == [] and nothing["env_refused"] == sorted(names)

    # Naming the daemon's own settings does not pass them.
    monkeypatch.setenv(limits.ENV_ALLOW_ENV, ", ".join(n for n in names if n != "OTHER"))
    report = ask("workspace.execute", body)["sandbox"]
    assert report["env"] == ["PROJECT_MODE"]
    assert report["env_refused"] == sorted(set(names) - {"PROJECT_MODE"})
    assert "value-of-PROJECT_MODE" in seen[-1]
    assert not any("value-of-" in a and "PROJECT_MODE" not in a for a in seen[-1])
    assert limits.status()["sandbox_variables"] == {"allowed": ["PROJECT_MODE"]}
    # A request that asks for nothing is told nothing.
    body["sandbox"] = {"mode": "bwrap"}
    assert "env_refused" not in ask("workspace.execute", body)["sandbox"]


def test_the_status_announces_the_limits(home):
    body = ask("workspace.status", {})
    assert body["project_roots"] == {"configured": False, "roots": [str(home)], "problems": []}
    assert body["host_mode"] == {"allowed": False, "required": None}


def test_a_real_task_worktree_is_served(home):
    """The backend asks with the worktree the daemon itself made."""
    app = home / "code" / "app"
    git = ["git", "-c", "user.name=T", "-c", "user.email=t@example.test", "-C", str(app)]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    (app / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "a"], check=True)
    prepared = ask("workspace.git.prepare", {"workspace_root": str(app), "git": {"branch": "fabrique/task-1", "base": "main"}})
    assert prepared["ok"] is True, prepared
    listed = ask("workspace.list", {"workspace_root": prepared["worktree"]})
    assert "a.txt" in json.dumps(listed)
