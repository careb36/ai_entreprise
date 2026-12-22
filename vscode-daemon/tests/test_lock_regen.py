"""A conflicted lock file is written again by its package manager, never merged (issue #1014).

Real git in ``tmp_path``. ``runner`` stands for the sandbox: it records each
command and runs a function in the merged copy. The tests marked with a real
tool run npm, Poetry or uv themselves in that copy (path dependencies, a local
folder of wheels: no network) and are skipped where the tool is missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import abilities
import console_run
import git_resolve
import lock_files
import lock_regen
import merge_mark
import pytest
import sandbox
import sprint_integration
import stack_image

BOX = {"mode": "container", "image": "tools:1", "network": True}
ASK = {"sandbox": BOX, "timeout_seconds": 120}
ONE, TWO, SPRINT = "fabrique/task-1", "fabrique/task-2", "fabrique/sprint-4"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Ana", "-c", "user.email=ana@example.com", *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _write(root, files):
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content, encoding="utf-8")


def _repo(tmp_path, base, one, two):
    """A repository whose two task branches change *base* to *one* and *two*."""
    root = tmp_path / "app"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for branch, files in ((None, base), (ONE, one), (TWO, two)):
        if branch:
            git(root, "checkout", "-q", "-b", branch, "main")
        _write(root, files)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", branch or "base")
    git(root, "checkout", "-q", "main")
    return root


def _integrate(root, ask=ASK):
    return sprint_integration.integrate(
        str(root), {"branch": SPRINT, "merge": [ONE, TWO], **({"lock_files": ask} if ask else {})})


def _clean(reply):
    worktree = Path(reply["worktree"])
    assert git(worktree, "status", "--porcelain") == ""
    assert not list(worktree.parent.glob("lock-*")), "the copy is removed"


# --- npm's shapes, with a stand-in for npm -----------------------------------


def _package(**dependencies):
    return json.dumps({"name": "app", "version": "1.0.0", "dependencies": dependencies}, indent=2) + "\n"


def _lock(name="app", **dependencies):
    packages = {"": {"name": name, "version": "1.0.0", "dependencies": dependencies}}
    packages |= {f"node_modules/{dep}": {"version": spec.lstrip("^")} for dep, spec in dependencies.items()}
    return json.dumps({"name": name, "lockfileVersion": 3, "packages": packages}, indent=2) + "\n"


def _npm_repo(tmp_path, folder="", **extra):
    def files(**deps):
        return {f"{folder}package.json": _package(**deps), f"{folder}package-lock.json": _lock(**deps)}

    base, one, two = extra.get("base", {}), extra.get("one", {}), extra.get("two", {})
    return _repo(tmp_path, {**files(a="^1.0.0"), **base},
                 {**files(a="^1.0.0", b="^1.0.0"), **one}, {**files(a="^1.0.0", c="^1.0.0"), **two})


def _fake_npm(folder: Path):
    """What npm does here: the lock file written from the manifest beside it."""
    (folder / "package-lock.json").write_text(_lock(**json.loads((folder / "package.json").read_text())["dependencies"]))
    return {"exit_code": 0, "stdout": "up to date", "stderr": ""}


@pytest.fixture
def runner(monkeypatch):
    """The sandbox: its calls, and what a command does (``runner.does``)."""
    class Runner:
        def __init__(self):
            self.calls, self.version, self.does = [], {"exit_code": 0, "stdout": "10.9.9\n"}, _fake_npm

        def __call__(self, command, cwd, request, timeout, *_rest):
            box = sandbox.normalize(request)
            self.calls.append((command, cwd, box, timeout))
            assert box["mode"] != "host"
            if command.endswith("--version"):
                return dict(self.version)
            folder = Path(cwd) / (command.split("'")[1] if command.startswith("cd '") else
                                  command.split()[1] if command.startswith("cd ") else ".")
            return {**self.does(folder), "sandbox": sandbox.report(box, "docker")}

    runs = Runner()
    monkeypatch.setattr(sandbox, "run_sandboxed", runs)
    for name in ("FABRIQUE_SANDBOX_REQUIRED", "FABRIQUE_COMMAND_DENY", "FABRIQUE_SANDBOX_ENV_ALLOW"):
        monkeypatch.delenv(name, raising=False)
    return runs


def test_two_dependencies_added_on_two_branches_give_one_regenerated_lock(tmp_path, runner):
    root = _npm_repo(tmp_path, "web app/")
    ours = git(root, "show", f"{ONE}:web app/package-lock.json") + "\n"

    reply = _integrate(root)

    assert reply["ok"] is True, reply["conflicts"]
    [resolved] = reply["resolved"]
    by_path = {f["path"]: f for f in resolved["files"]}
    assert by_path["web app/package.json"]["method"] == "union-json"
    lock = by_path["web app/package-lock.json"]
    assert lock["method"] == "lock-regenerated"
    written = (Path(reply["worktree"]) / "web app/package-lock.json").read_bytes()
    assert set(json.loads(written)["packages"][""]["dependencies"]) == {"a", "b", "c"}
    observed = lock["observed"]
    assert observed["command"] == ("cd './web app' && npm install --package-lock-only --ignore-scripts "
                                   "--no-audit --no-fund")
    assert observed["exit_code"] == 0 and observed["tool_version"] == "10.9.9"
    # Before: the side merged into, whose versions are kept. Never the conflicted text.
    assert observed["sha256_before"] == hashlib.sha256(ours.encode()).hexdigest()
    assert observed["sha256_after"] == hashlib.sha256(written).hexdigest()
    assert observed["other_files_changed"] == []
    assert observed["sandbox"]["mode"] == "container" and observed["sandbox"]["network"] == "on"
    message = git(root, "log", "-1", "--format=%B", SPRINT)
    assert "lock-regenerated web app/package-lock.json" in message
    # The version is read with the network off, in a copy, never in the worktree.
    probe, run = runner.calls
    assert probe[0] == "npm --version" and probe[2]["network"] is False and run[2]["network"] is True
    assert run[2]["purpose"] == "check" and run[1] != reply["worktree"]
    _clean(reply)


def test_a_manifest_in_conflict_keeps_the_lock_file_waiting_and_unsent(tmp_path, runner):
    root = _repo(
        tmp_path,
        {"package.json": _package(a="^1.0.0"), "package-lock.json": _lock(a="^1.0.0")},
        {"package.json": _package(a="^2.0.0"), "package-lock.json": _lock(a="^2.0.0")},
        {"package.json": _package(a="^3.0.0"), "package-lock.json": _lock(a="^3.0.0")},
    )
    reply = _integrate(root)

    assert reply["ok"] is False and runner.calls == []
    conflict = reply["conflict"]
    [note] = conflict["lock_files"]
    assert note["path"] == "package-lock.json" and note["state"] == "waiting" and "observed" not in note
    stages = {s["path"]: s for s in conflict["stages"]}
    assert stages["package-lock.json"] == {"path": "package-lock.json", "lock_file": True}
    assert stages["package.json"]["regions"]
    _clean(reply)

    # The manifest's resolution arrives: the daemon regenerates the lock itself.
    answer = [{"path": "package.json", "content": _package(a="^3.0.0")}]
    drop = {"side": "ours", "line": '    "a": "^2.0.0"', "reason": "3 replaces 2"}
    answer[0]["drops"] = [drop]
    held = git_resolve.resolve(str(root), SPRINT, TWO, answer, "DevOps", None, ASK)
    assert held["held"] is True and held["commit"] is None and runner.calls == []
    accept = {"by": "Ana", "dropped": {"package.json": [{"side": "ours", "line": drop["line"]}]}}
    done = git_resolve.resolve(str(root), SPRINT, TWO, answer, "DevOps", accept, ASK)
    assert done["ok"] is True, done["problems"]
    [note] = done["lock_files"]
    assert note["state"] == "regenerated" and note["observed"]["exit_code"] == 0
    lock = json.loads(git(root, "show", f"{SPRINT}:package-lock.json"))
    assert lock["packages"][""]["dependencies"] == {"a": "^3.0.0"}
    assert git(root, "log", "-1", "--format=%P", SPRINT).split()[1] == git(root, "rev-parse", TWO)


def test_a_resolution_never_brings_a_lock_file_of_its_own(tmp_path, runner):
    root = _npm_repo(tmp_path)
    _integrate(root, None)
    before = git(root, "rev-parse", SPRINT)
    done = git_resolve.resolve(str(root), SPRINT, TWO, [
        {"path": "package.json", "content": _package(a="^1.0.0", b="^1.0.0", c="^1.0.0")},
        {"path": "package-lock.json", "content": _lock(a="^1.0.0", b="^1.0.0", c="^1.0.0")},
    ], "DevOps", None, ASK)
    assert done["ok"] is False and "never taken from a resolution" in " ".join(done["problems"])
    assert git(root, "rev-parse", SPRINT) == before and runner.calls == []


def test_a_task_brought_up_to_date_regenerates_its_lock_file(tmp_path, runner):
    root = _npm_repo(tmp_path)
    spec = {"branch": TWO, "base": "", "update_from": [ONE]}
    reply = console_run.prepare(str(root), {"git": spec, "private_git": False, "lock_files": ASK})
    assert reply["ok"], reply
    [update] = reply["updated"]
    assert update["state"] == "resolved"
    assert {f["path"]: f["method"] for f in update["resolved"]}["package-lock.json"] == "lock-regenerated"
    lock = json.loads(git(root, "show", f"{TWO}:package-lock.json"))
    assert set(lock["packages"][""]["dependencies"]) == {"a", "b", "c"}


def test_without_a_sandbox_a_task_brought_up_to_date_says_why(tmp_path, runner):
    root = _npm_repo(tmp_path)
    spec = {"branch": TWO, "base": "", "update_from": [ONE]}
    [update] = console_run.prepare(str(root), {"git": spec, "private_git": False})["updated"]
    assert update["state"] == "conflict" and update["head_unchanged"] is True
    assert update["lock_files"][0]["state"] == "person"
    assert {"path": "package-lock.json", "lock_file": True} in update["stages"]


# --- left to a person, with the reason ---------------------------------------


def _held(root, ask=ASK):
    """The one note of an integration that left the lock file to a person."""
    reply = _integrate(root, ask)
    assert reply["ok"] is False and reply["resolved"] == []
    _clean(reply)
    # Nothing of the conflicted merge was written.
    merged = git(root, "branch", "--format=%(refname:short)", "--merged", SPRINT).splitlines()
    assert ONE in merged and TWO not in merged
    assert "<<<<" not in json.dumps(reply["conflict"]["stages"])
    [note] = reply["conflict"]["lock_files"]
    assert note["state"] == "person"
    return note


@pytest.mark.parametrize("ask", [None, {}, {"sandbox": {"mode": "host"}}, {"sandbox": {"mode": "chroot"}}])
def test_nothing_runs_without_a_sandbox(tmp_path, runner, monkeypatch, ask):
    monkeypatch.setenv("FABRIQUE_SANDBOX_REQUIRED", "host")  # Host mode allowed: still not for this.
    note = _held(_npm_repo(tmp_path), ask)
    assert "sandbox" in note["reason"] and runner.calls == [] and "observed" not in note


def test_a_sandbox_that_cannot_start_is_the_reason(tmp_path, runner, monkeypatch):
    def unavailable(*_args):
        raise sandbox.SandboxUnavailable("container mode needs Docker or Podman")

    monkeypatch.setattr(sandbox, "run_sandboxed", unavailable)
    assert "needs Docker or Podman" in _held(_npm_repo(tmp_path))["reason"]


def test_a_missing_tool_is_the_reason(tmp_path, runner):
    runner.version = {"exit_code": 127, "stdout": "", "stderr": "npm: not found"}
    note = _held(_npm_repo(tmp_path))
    assert "npm is not in the sandbox" in note["reason"] and len(runner.calls) == 1


def test_a_failed_command_is_the_reason_with_its_exit_status(tmp_path, runner):
    runner.does = lambda folder: {"exit_code": 1, "stdout": "", "stderr": "npm error ENOTFOUND registry"}
    note = _held(_npm_repo(tmp_path), {"sandbox": {**BOX, "network": False}})
    assert "exited 1" in note["reason"] and "with the network off" in note["reason"]
    assert note["observed"]["exit_code"] == 1
    assert note["observed"]["sha256_after"] == note["observed"]["sha256_before"]


def test_a_command_past_its_time_is_stopped(tmp_path, runner):
    runner.does = lambda folder: {"timed_out": True, "timeout_seconds": 9, "stdout": "", "stderr": ""}
    note = _held(_npm_repo(tmp_path))
    assert "was stopped after 9 s" in note["reason"] and note["observed"]["timed_out"] is True


@pytest.mark.parametrize("touched", ["package.json", "src/new.js", "readme.md", "gone"])
def test_any_other_file_changed_refuses_the_result(tmp_path, runner, touched):
    def also(folder):
        if touched == "gone":
            (folder / "readme.md").unlink()
        else:
            (folder / touched).parent.mkdir(exist_ok=True)
            with open(folder / touched, "a", encoding="utf-8") as handle:
                handle.write("\n")
        return _fake_npm(folder)

    runner.does = also
    note = _held(_npm_repo(tmp_path, base={"readme.md": "# App\n"}))
    assert "changed more than the lock file" in note["reason"]
    assert ("readme.md" if touched == "gone" else touched) in note["observed"]["other_files_changed"]


def test_a_lock_file_replaced_by_a_link_is_never_read(tmp_path, runner):
    outside = tmp_path / "outside.json"
    outside.write_text(_lock(a="^1.0.0", b="^1.0.0", c="^1.0.0"))

    def link(folder):
        (folder / "package-lock.json").unlink()
        os.symlink(outside, folder / "package-lock.json")
        return {"exit_code": 0, "stdout": "", "stderr": ""}

    runner.does = link
    note = _held(_npm_repo(tmp_path))
    assert "not a regular file" in note["reason"] and note["observed"]["sha256_after"] is None


def test_a_lock_that_lacks_a_side_s_dependency_is_refused(tmp_path, runner):
    runner.does = lambda folder: {"exit_code": 0, "stdout": "up to date", "stderr": ""}  # Left as ours.
    note = _held(_npm_repo(tmp_path))
    assert "does not hold what the merged manifest declares: c" in note["reason"]


def test_a_lock_file_no_tool_regenerates_is_a_person_s_and_unsent(tmp_path, runner):
    root = _repo(tmp_path, {"yarn.lock": "a\n"}, {"yarn.lock": "a\nb\n"}, {"yarn.lock": "a\nc\n"})
    assert "no package manager here" in _held(root)["reason"] and runner.calls == []


def test_a_deleted_lock_file_is_a_person_s(tmp_path, runner):
    root = _npm_repo(tmp_path)
    git(root, "checkout", "-q", TWO)
    git(root, "rm", "-q", "package-lock.json")
    git(root, "commit", "-q", "-m", "no lock")
    git(root, "checkout", "-q", "main")
    assert "one side deleted" in _held(root)["reason"]


def test_the_operator_s_deny_list_and_variables_apply(tmp_path, runner, monkeypatch):
    monkeypatch.setenv("FABRIQUE_COMMAND_DENY", "npm install")
    note = _held(_npm_repo(tmp_path), {"sandbox": {**BOX, "env": ["REGISTRY_ACCESS"]}})
    assert "was not run" in note["reason"]
    assert [c[0] for c in runner.calls] == ["npm --version"] and runner.calls[0][2]["env"] == []


def test_the_seconds_are_for_every_lock_file_together(tmp_path, runner, monkeypatch):
    clock = iter(range(0, 10_000, 50))
    monkeypatch.setattr(lock_regen.time, "monotonic", lambda: float(next(clock)))
    note = _held(_npm_repo(tmp_path), {"sandbox": BOX, "timeout_seconds": 40})
    assert "no time was left" in note["reason"] and len(runner.calls) == 1


def _start_merge(worktree):
    """The merge of task 2 left open, as git leaves it at a conflict."""
    subprocess.run(["git", "-c", "user.name=Ana", "-c", "user.email=ana@example.com", "merge", TWO],
                   cwd=worktree, capture_output=True, check=False)
    assert "package-lock.json" in git(worktree, "status", "--porcelain")


@pytest.mark.parametrize("asked", ["integrate", "resolve"])
def test_a_daemon_stopped_in_the_middle_of_a_merge_is_recovered(tmp_path, runner, monkeypatch, asked):
    root = _npm_repo(tmp_path)
    monkeypatch.setattr(merge_mark, "_drop", lambda *_a: None)  # Stopped: nothing after the run happens.

    def stopped(_folder):
        raise KeyboardInterrupt

    runner.does = stopped
    with pytest.raises(KeyboardInterrupt):
        _integrate(root)
    monkeypatch.undo()
    monkeypatch.setattr(sandbox, "run_sandboxed", runner)
    runner.does = _fake_npm
    worktree = root / ".git" / "fabrique-worktrees" / SPRINT.replace("/", "__")
    assert git(worktree, "rev-parse", "MERGE_HEAD") == git(root, "rev-parse", TWO)

    if asked == "integrate":
        assert _integrate(root)["ok"] is True
    else:
        whole = [{"path": "package.json", "content": _package(a="^1.0.0", b="^1.0.0", c="^1.0.0")}]
        done = git_resolve.resolve(str(root), SPRINT, TWO, whole, "DevOps", None, ASK)
        assert done["ok"] is True, done["problems"]
    assert git(worktree, "status", "--porcelain") == ""
    assert not (merge_mark.admin_dir(worktree) / merge_mark.MARK).exists()


@pytest.mark.parametrize("mark", [None, "0" * 40])
def test_a_person_s_merge_in_progress_refuses_the_request_and_stays(tmp_path, runner, mark):
    root = _npm_repo(tmp_path)
    worktree = Path(_integrate(root, None)["worktree"])
    _start_merge(worktree)
    (worktree / "package.json").write_text("half resolved by Ana\n")
    if mark:  # An older merge's, never cleared.
        (merge_mark.admin_dir(worktree) / merge_mark.MARK).write_text(mark)
    before = (git(worktree, "status", "--porcelain"), git(worktree, "rev-parse", "HEAD", "MERGE_HEAD"))

    for ask in (lambda: _integrate(root), lambda: git_resolve.resolve(str(root), SPRINT, TWO, [], "DevOps", None, ASK)):
        with pytest.raises(merge_mark.GitError, match="did not start is in progress.*nothing was changed"):
            ask()

    assert (worktree / "package.json").read_text() == "half resolved by Ana\n"
    assert (git(worktree, "status", "--porcelain"), git(worktree, "rev-parse", "HEAD", "MERGE_HEAD")) == before
    assert runner.calls == []


def test_a_merge_another_request_holds_is_never_dropped(tmp_path, runner):
    root = _npm_repo(tmp_path)

    def meanwhile(folder):
        with pytest.raises(merge_mark.GitError, match="another request is merging"):
            _integrate(root)
        return _fake_npm(folder)

    runner.does = meanwhile
    assert _integrate(root)["ok"] is True


# --- the names, the commands and the image -----------------------------------


def test_the_commands_keep_the_versions_already_chosen():
    def command(path, version):
        return lock_files.in_folder(path, lock_files.tool_for(path).command(version))

    assert command("poetry.lock", "2.1.3") == "POETRY_VIRTUALENVS_CREATE=false poetry lock --no-interaction"
    assert "poetry lock --no-update " in command("api/poetry.lock", "1.8.4")
    assert command("api/uv.lock", "0.11.32").startswith("cd ./api && uv lock --no-build")
    assert not any("upgrade" in command(p, "2.0") or "regenerate" in command(p, "2.0") for p in lock_files.TOOLS)


def test_lock_files_are_known_by_name():
    assert all(lock_files.is_lock_file(p) for p in (*lock_files.TOOLS, "a/Cargo.lock", "x/yarn.lock", "Gemfile.lock"))
    assert not any(lock_files.is_lock_file(p) for p in ("package.json", "go.sum", "lock.py", "src/uv.lock.md"))


@pytest.mark.parametrize("path, manifest, lock, wrong", [
    ("uv.lock", '[project]\nname="p"\ndependencies=["A.b>1", "p[x]"]', '[[package]]\nname="a-b"', None),
    ("uv.lock", '[project]\nname="p"\n[dependency-groups]\ndev=["b"]', '[[package]]\nname="a"', "declares: b"),
    ("poetry.lock", '[tool.poetry.dependencies]\npython="^3.9"\na="1"', '[[package]]\nname="a"', None),
    ("poetry.lock", '[tool.poetry.group.dev.dependencies]\nb="1"', "", "declares: b"),
    ("uv.lock", "", "<<<<<<< ours\n", "markers"),
    ("uv.lock", "", "not toml", "does not parse"),
    ("package-lock.json", '{"dependencies":{"a":"^2"}}',
     '{"packages":{"":{"dependencies":{"a":"^1"}}}}', "declares: a"),
    ("package-lock.json", '{"devDependencies":{"a":"^1"}}', '{"dependencies":{"a":{}}}', None),
    ("package-lock.json", "{}", "[]", "does not parse"),
])
def test_what_a_lock_file_must_hold(path, manifest, lock, wrong):
    said = lock_files.problem(path, manifest.encode(), lock.encode())
    assert (said is None) if wrong is None else (said and wrong in said)


def test_a_uv_project_s_image_has_uv_and_the_others_stay_as_they_were(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    without = stack_image.dockerfile(stack_image.toolchains(str(tmp_path)))
    (tmp_path / "uv.lock").write_text("")
    names = stack_image.toolchains(str(tmp_path))
    assert names == ["python", "uv"] and "uv" not in without
    assert f"RUN pip install --no-cache-dir {stack_image.UV}\n" in stack_image.dockerfile(names)


def test_the_image_is_built_within_the_seconds_left(tmp_path, runner, monkeypatch):
    asked = []
    monkeypatch.setattr(sandbox, "container_runtime", lambda: "docker")
    monkeypatch.setattr(stack_image, "ensure", lambda runtime, root, limit: asked.append(limit) or {
        "image": None, "error": "the stack image build took longer than 30s"})
    note = _held(_npm_repo(tmp_path), {"sandbox": {"mode": "container", "stack_image": True}, "timeout_seconds": 30})
    assert "took longer than 30s" in note["reason"] and asked == [30] and runner.calls == []


def test_the_daemon_announces_it():
    for subject in ("workspace.git.integrate", "workspace.git.resolve", "workspace.git.prepare",
                    "workspace.console.prepare"):
        assert "lock_files" in abilities.FEATURES[subject]


# --- the real package managers, with nothing fetched ---------------------------


def _real(folder: Path, command: str):
    home = folder / ".." / f"home-{folder.name}"
    env = {"PATH": os.environ["PATH"], "HOME": str(home.resolve()), "CI": "true", "LANG": "C.UTF-8"}
    done = subprocess.run(["/bin/sh", "-c", command], cwd=folder, env=env, capture_output=True, text=True, timeout=110)
    return {"exit_code": done.returncode, "stdout": done.stdout, "stderr": done.stderr}


@pytest.fixture
def real(monkeypatch, tmp_path):
    """The sandbox replaced by the real tool in the copy, with a home of its own."""
    def run(command, cwd, request, _timeout, *_rest):
        moved = tmp_path / "workspace"
        shutil.copytree(cwd, moved, symlinks=True)  # As the sandbox's mount: outside the repository.
        result = _real(moved, command)
        shutil.rmtree(cwd)
        shutil.copytree(moved, cwd, symlinks=True)
        shutil.rmtree(moved)
        return {**result, "sandbox": sandbox.report(sandbox.normalize(request), "docker")}

    monkeypatch.setattr(sandbox, "run_sandboxed", run)
    monkeypatch.delenv("FABRIQUE_SANDBOX_REQUIRED", raising=False)


def _needs(tool):
    return pytest.mark.skipif(shutil.which(tool) is None, reason=f"{tool} is not installed")


def _locked(root: Path, command: str) -> str:
    """*root*'s lock file as the real tool writes it for one branch."""
    done = _real(root, command)
    assert done["exit_code"] == 0, done
    return done


@_needs("npm")
def test_npm_itself_writes_the_lock_of_both_branches(tmp_path, real):
    def lib(name):
        return {f"libs/{name}/package.json": json.dumps(
            {"name": name, "version": "1.0.0", "scripts": {"install": "touch ran", "prepare": "touch ran"}})}

    def branch(*names):
        folder = tmp_path / "-".join(("npm", *names))
        manifest = _package(**{n: f"file:libs/{n}" for n in names})
        _write(folder, {"package.json": manifest, **{k: v for n in ("a", "b", "c") for k, v in lib(n).items()}})
        _locked(folder, lock_files.TOOLS["package-lock.json"].command(""))
        return {"package.json": manifest, "package-lock.json": (folder / "package-lock.json").read_text()}

    libs = {k: v for n in ("a", "b", "c") for k, v in lib(n).items()}
    reply = _integrate(_repo(tmp_path, {**libs, **branch("a")}, branch("a", "b"), branch("a", "c")))

    assert reply["ok"] is True, reply["conflict"]
    worktree = Path(reply["worktree"])
    lock = json.loads((worktree / "package-lock.json").read_text())
    assert set(lock["packages"][""]["dependencies"]) == {"a", "b", "c"}
    assert {"node_modules/a", "node_modules/b", "node_modules/c"} <= set(lock["packages"])
    assert not list(worktree.rglob("ran")) and not (worktree / "node_modules").exists()
    _clean(reply)


def _wheel(folder: Path, name: str, version: str):
    folder.mkdir(parents=True, exist_ok=True)
    info = f"{name}-{version}.dist-info"
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as z:
        z.writestr(zipfile.ZipInfo(f"{info}/METADATA"), f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        z.writestr(zipfile.ZipInfo(f"{info}/WHEEL"), "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(zipfile.ZipInfo(f"{info}/RECORD"), "")


@_needs("uv")
def test_uv_itself_keeps_the_versions_already_locked(tmp_path, real):
    wheels = tmp_path / "wheels"
    for name in ("aa", "bb", "cc"):
        _wheel(wheels, name, "1.0.0")

    def branch(*names):
        folder = tmp_path / "-".join(("uv", *names))
        manifest = ('[project]\nname = "p"\nversion = "1.0"\nrequires-python = ">=3.9"\ndependencies = [\n'
                    + "".join(f'  "{n}>=1",\n' for n in names)
                    + f']\n[tool.uv]\nno-index = true\nfind-links = ["{wheels.as_posix()}"]\n')
        _write(folder, {"pyproject.toml": manifest})
        _locked(folder, lock_files.TOOLS["uv.lock"].command(""))
        return {"pyproject.toml": manifest, "uv.lock": (folder / "uv.lock").read_text()}

    root = _repo(tmp_path, branch("aa"), branch("aa", "bb"), branch("aa", "cc"))
    _wheel(wheels, "aa", "2.0.0")  # Published after both branches locked 1.0.0.
    reply = _integrate(root)

    # No rule merges the TOML manifest: the lock waits for its resolution.
    assert [n["state"] for n in reply["conflict"]["lock_files"]] == ["waiting"]
    done = git_resolve.resolve(str(root), SPRINT, TWO, [
        {"path": "pyproject.toml", "regions": ['  "bb>=1",\n  "cc>=1",\n']}], "DevOps", None, ASK)
    assert done["ok"] is True, (done["problems"], done["lock_files"])
    held = dict(line for line in _names_and_versions(git(root, "show", f"{SPRINT}:uv.lock")))
    assert held == {"aa": "1.0.0", "bb": "1.0.0", "cc": "1.0.0", "p": "1.0"}


def _names_and_versions(text):
    packages = lock_files.manifest_deps._toml.loads(text)["package"]
    return [(p["name"], p["version"]) for p in packages]


@_needs("poetry")
def test_poetry_itself_writes_the_lock_of_both_branches(tmp_path, real):
    libs = {f"libs/{n}/pyproject.toml": f'[project]\nname = "{n}"\nversion = "1.0"\nrequires-python = ">=3.9"\n'
            for n in ("aa", "bb", "cc")}

    def branch(*names):
        folder = tmp_path / "-".join(("poetry", *names))
        manifest = ('[project]\nname = "p"\nversion = "1.0"\nrequires-python = ">=3.9"\n[tool.poetry]\n'
                    "package-mode = false\n[tool.poetry.dependencies]\n"
                    + "".join(f'{n} = {{ path = "libs/{n}" }}\n' for n in names))
        _write(folder, {"pyproject.toml": manifest, **libs, "poetry.toml": "[virtualenvs]\nin-project = true\n"})
        version = lock_files.version_in(_real(folder, "poetry --version")["stdout"])
        _locked(folder, lock_files.TOOLS["poetry.lock"].command(version))
        assert not (folder / ".venv").exists()
        return {"pyproject.toml": manifest, "poetry.lock": (folder / "poetry.lock").read_text()}

    root = _repo(tmp_path, {**libs, **branch("aa")}, branch("aa", "bb"), branch("aa", "cc"))
    assert _integrate(root)["conflict"]["lock_files"][0]["state"] == "waiting"
    regions = ['bb = { path = "libs/bb" }\ncc = { path = "libs/cc" }\n']
    done = git_resolve.resolve(str(root), SPRINT, TWO, [{"path": "pyproject.toml", "regions": regions}], "DevOps",
                               None, ASK)
    assert done["ok"] is True, (done["problems"], done["lock_files"])
    assert {n for n, _v in _names_and_versions(git(root, "show", f"{SPRINT}:poetry.lock"))} == {"aa", "bb", "cc"}
