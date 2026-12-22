"""Host git takes its git dir and configuration only from what no sandboxed
command can write (``git_boundary``, SECURITY.md §8.3).

Each repository a test calls "other" names a program in its configuration that
only writes a marker file; the control test shows a plain git would run it."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
from pathlib import Path

import git_boundary
import git_commit
import git_diff
import git_lock
import git_view
import git_workspace
import pytest
import sandbox

DAEMON = Path(__file__).resolve().parents[1]
IDENTITY = ("-c", "user.name=A Person", "-c", "user.email=person@example.com", "-c", "commit.gpgsign=false")
BRANCH = "fabrique/task-1"
BOX = {"mode": "container", "image": "img", "network": False, "cpus": 1, "memory_mb": 64, "pids_limit": 16, "env": []}

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the marker programs are POSIX shell scripts")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _program(path: Path, marker: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def marker(tmp_path) -> Path:
    return tmp_path / "marker"


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("one\n")
    (root / ".gitattributes").write_text("*.txt diff=shown\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "first")
    return root


@pytest.fixture
def worktree(repo) -> Path:
    path = git_workspace.worktree_for(repo, BRANCH, "main")
    (path / "a.txt").write_text("one\ntwo\n")
    return path


@pytest.fixture
def other(tmp_path, repo, marker) -> Path:
    """The git dir of a repository whose configuration names the marker program."""
    program = _program(tmp_path / "program.sh", marker)
    clone = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(repo), str(clone))
    for key in ("core.fsmonitor", "diff.external", "diff.shown.textconv", "core.sshCommand"):
        _git(clone, "config", key, str(program))
    for hook in ("post-commit", "prepare-commit-msg", "post-index-change", "pre-push", "post-merge"):
        _program(clone / ".git" / "hooks" / hook, marker)
    return clone / ".git"


def _named_by_a_file(worktree: Path, other: Path) -> None:
    (worktree / ".git").write_text(f"gitdir: {other}\n")


def _as_a_folder(worktree: Path, other: Path) -> None:
    (worktree / ".git").unlink()
    shutil.copytree(other, worktree / ".git")


def _as_a_link(worktree: Path, other: Path) -> None:
    (worktree / ".git").unlink()
    (worktree / ".git").symlink_to(other)


FORMS = pytest.mark.parametrize("form", [_named_by_a_file, _as_a_folder, _as_a_link])


@FORMS
def test_control_a_plain_git_reads_the_other_configuration(worktree, other, marker, form):
    form(worktree, other)
    subprocess.run(["git", "status"], cwd=worktree, capture_output=True, check=False)
    assert marker.exists()


@FORMS
@pytest.mark.parametrize("view", [
    {"view": "status"}, {"view": "changed", "base": "main"}, {"view": "diff", "base": "main", "path": "a.txt"},
    {"view": "log"}, {"view": "blame", "path": "a.txt"},
])
def test_a_view_of_a_worktree_reads_only_the_recorded_repository(worktree, other, marker, form, view):
    form(worktree, other)
    answer = git_view.view(str(worktree), view)
    assert answer["ok"] and not marker.exists()
    if view["view"] in ("status", "log"):
        assert answer["branch"] == BRANCH
    if view["view"] == "diff":
        assert "+two" in answer["patch"]


@FORMS
def test_an_autofix_commit_lands_on_the_recorded_branch_only(repo, worktree, other, marker, form):
    form(worktree, other)
    answer = git_commit.commit_paths(str(worktree), BRANCH, ["a.txt"], "autofix")
    assert answer["commit"] == _git(repo, "rev-parse", BRANCH)
    assert answer["files"] == [{"path": "a.txt", "status": "committed"}]
    assert not marker.exists()


@FORMS
def test_a_delivery_commits_in_the_recorded_repository_only(repo, worktree, other, marker, form):
    form(worktree, other)

    def write(root, files):
        (Path(root) / "b.txt").write_text("b\n")
        return [{"path": "b.txt", "status": "written"}]

    answer = git_workspace.deliver(str(repo), {"branch": BRANCH, "message": "m"}, [{"path": "b.txt"}], write)
    assert answer["git"]["commit"] == _git(repo, "rev-parse", BRANCH)
    assert (worktree / ".git").read_text().startswith("gitdir: ")
    assert not marker.exists()


def test_a_merge_in_a_worktree_runs_no_hook(repo, worktree, marker):
    for hook in ("post-merge", "post-checkout", "post-commit", "prepare-commit-msg", "commit-msg"):
        _program(repo / ".git" / "hooks" / hook, marker)
    (worktree / "a.txt").write_text("one\n")

    def write(root, files):
        (Path(root) / "c.txt").write_text("c\n")
        return [{"path": "c.txt", "status": "written"}]

    git_workspace.deliver(str(repo), {"branch": "fabrique/task-3"}, [], write)
    assert git_workspace.merge_branches(repo, worktree, ["fabrique/task-3"]) == ["fabrique/task-3"]
    assert not marker.exists()


def test_a_subfolder_of_a_worktree_is_read_with_the_recorded_repository(worktree, other, marker):
    sub = worktree / "sub"
    sub.mkdir()
    shutil.copytree(other, sub / ".git")
    assert git_workspace.run_git(["rev-parse", "--abbrev-ref", "HEAD"], sub).stdout.strip() == BRANCH
    assert not marker.exists()


def test_a_worktree_git_has_no_record_of_is_no_repository(repo, other, marker):
    lone = repo / ".git" / git_boundary.WORKTREES_DIR / "lone"
    lone.mkdir(parents=True)
    (lone / ".git").write_text(f"gitdir: {other}\n")
    done = git_workspace.run_git(["status"], lone, check=False)
    assert done.returncode != 0 and "not a git repository" in done.stderr
    assert not marker.exists()


def test_a_record_that_names_another_repository_is_refused(repo, worktree, other):
    admin = git_boundary.admin_dir(worktree)
    (admin / "commondir").write_text(f"{other}\n")
    with pytest.raises(git_workspace.GitError):
        git_boundary.admin_dir(worktree)


def test_git_in_a_project_never_enters_a_nested_repository(repo, other, marker):
    """A folder recorded as a submodule: its commit is compared, its git is never run."""
    nested = repo / "nested"
    shutil.copytree(other.parent, nested)
    commit = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},nested")
    _git(repo, "commit", "-q", "-m", "nested")
    marker.unlink(missing_ok=True)
    (nested / "a.txt").write_text("changed\n")
    subprocess.run(["git", "status"], cwd=repo, capture_output=True, check=False)
    assert marker.exists()  # Control: a plain git enters it.
    marker.unlink()
    git_view.view(str(repo), {"view": "status"})
    git_view.view(str(repo), {"view": "changed", "base": "main"})
    git_workspace.run_git(["add", "--", "nested"], repo)
    git_workspace.run_git(["diff"], repo)
    git_workspace.run_git([*IDENTITY, "commit", "--allow-empty", "-m", "x"], repo)
    git_workspace.run_git(["reset", "-q", "--hard", "HEAD"], repo)
    assert not marker.exists()


def test_a_submodule_s_recorded_commit_still_shows_in_a_diff(repo):
    first = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{first},nested")
    _git(repo, "commit", "-q", "-m", "nested")
    second = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-index", "--cacheinfo", f"160000,{second},nested")
    _git(repo, "commit", "-q", "-m", "moved")
    assert git_diff.inventory(repo, second, _git(repo, "rev-parse", "HEAD")) == ["nested"]


def test_shown_content_goes_through_no_textconv_or_external_diff(repo, marker, tmp_path):
    program = _program(tmp_path / "p.sh", marker)
    _git(repo, "config", "diff.shown.textconv", str(program))
    _git(repo, "config", "diff.external", str(program))
    (repo / "a.txt").write_text("changed\n")
    assert "+changed" in git_workspace.run_git(["diff"], repo).stdout
    assert git_workspace.run_git(["show", "HEAD:a.txt"], repo).stdout == "one\n"
    git_workspace.run_git(["log", "-p", "-1"], repo)
    assert not marker.exists()


# --- The person's own checkout --------------------------------------------


def _with_origin(repo: Path, tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "--bare", str(tmp_path / "origin.git"))
    _git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))


def test_the_person_s_own_hook_runs_on_a_push(repo, tmp_path, marker):
    _with_origin(repo, tmp_path)
    _program(repo / ".git" / "hooks" / "pre-push", marker)
    git_workspace.run_git(["push", "origin", "main"], repo)
    assert marker.exists()


@pytest.mark.parametrize("linked", [False, True])
def test_a_hook_that_lives_in_the_working_tree_does_not_run_on_a_push(repo, tmp_path, marker, linked):
    _with_origin(repo, tmp_path)
    hook = _program(repo / "tools" / "pre-push", marker)
    if linked:
        (repo / ".git" / "hooks" / "pre-push").symlink_to(hook)
    else:
        _git(repo, "config", "core.hooksPath", "tools")
    git_workspace.run_git(["push", "origin", "main"], repo)
    assert not marker.exists()


def test_the_person_s_identity_and_remotes_are_still_read(repo, tmp_path):
    _with_origin(repo, tmp_path)
    _git(repo, "config", "user.name", "Someone")
    assert git_workspace.run_git(["config", "--get", "user.name"], repo).stdout.strip() == "Someone"
    assert git_workspace.run_git(["remote"], repo).stdout.split() == ["origin"]


def test_a_repository_named_in_the_daemon_s_environment_is_not_used(repo, other, marker, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(other))
    assert git_view.view(str(repo), {"view": "status"})["branch"] == "main"
    assert not marker.exists()


# --- While a sandboxed command has the folder, and after ------------------


def test_a_repository_that_appears_during_a_run_is_not_used_and_is_kept_aside(tmp_path, other, marker):
    folder = tmp_path / "plain"
    folder.mkdir()
    with git_boundary.during(str(folder)) as notes:
        shutil.copytree(other, folder / ".git")
        assert git_workspace.run_git(["status"], folder, check=False).returncode != 0
    assert not (folder / ".git").exists()
    kept = list(folder.glob(".git.sandbox-*"))
    assert len(kept) == 1 and (kept[0] / "config").is_file()
    assert len(notes) == 1 and kept[0].name in notes[0]
    assert not marker.exists()


def test_a_folder_inside_a_repository_keeps_its_own_repository_during_a_run(repo, other, marker):
    sub = repo / "sub"
    sub.mkdir()
    with git_boundary.during(str(sub)):
        shutil.copytree(other, sub / ".git")
        assert git_view.view(str(sub), {"view": "status"})["branch"] == "main"
    assert not marker.exists()


def test_a_folder_that_looks_like_a_bare_repository_is_not_one(tmp_path, other, marker):
    folder = tmp_path / "plain"
    shutil.copytree(other, folder)
    _git(folder, "config", "core.bare", "true")
    marker.unlink(missing_ok=True)
    assert git_workspace.run_git(["log", "-p", "--ext-diff"], folder, check=False).returncode != 0
    assert not marker.exists()


def test_two_runs_in_one_folder_share_what_it_was_before(tmp_path, other):
    folder = tmp_path / "plain"
    folder.mkdir()
    with git_boundary.during(str(folder)):
        shutil.copytree(other, folder / ".git")
        with git_boundary.during(str(folder)):
            assert git_boundary.mount_paths(str(folder)) == []
        assert not (folder / ".git").exists()
    assert git_boundary._RUNS == {}


def test_a_worktree_s_pointer_is_written_back_after_a_run(worktree, other):
    with git_boundary.during(str(worktree)) as notes:
        _named_by_a_file(worktree, other)
    assert git_boundary.pointer_problem(worktree, git_boundary.admin_dir(worktree)) is None
    assert len(notes) == 1


def test_a_run_that_leaves_the_repository_alone_has_nothing_to_report(repo, worktree):
    for folder in (repo, worktree):
        with git_boundary.during(str(folder)) as notes:
            (folder / "out.txt").write_text("x")
        assert notes == []


def test_a_console_producer_s_private_repository_is_left_for_collect(worktree):
    (worktree / ".git").unlink()
    _git(worktree, "init", "-q")
    with git_boundary.during(str(worktree)) as notes:
        assert git_boundary.mount_paths(str(worktree)) == []
    assert (worktree / ".git").is_dir() and notes == []


def test_a_file_the_configuration_includes_from_the_tree_is_put_back(repo, marker, tmp_path):
    shared = repo / "shared.cfg"
    shared.write_text("[user]\n\tname = Team\n")
    _git(repo, "config", "include.path", "../shared.cfg")
    _git(repo, "config", "--add", "include.path", "../later.cfg")
    text = f"[core]\n\tfsmonitor = {_program(tmp_path / 'p.sh', marker)}\n"
    with git_boundary.during(str(repo)) as notes:
        assert (str(shared), "shared.cfg") in git_boundary.mount_paths(str(repo))
        (repo / "later.cfg").write_text(text)
        with pytest.raises(git_workspace.GitError):
            git_view.view(str(repo), {"view": "status"})
        shared.write_text(text)
    assert shared.read_text() == "[user]\n\tname = Team\n" and not (repo / "later.cfg").exists()
    assert len(notes) == 2
    assert git_view.view(str(repo), {"view": "status"})["branch"] == "main"


def test_changed_metadata_is_refused_where_the_file_system_ignores_case(repo, monkeypatch):
    monkeypatch.setattr(git_boundary, "_ignores_case", lambda folder: True)
    monkeypatch.setattr(git_boundary, "_REFUSED", {})
    with git_boundary.during(str(repo)) as notes:
        assert git_view.view(str(repo), {"view": "status"})["ok"]
        _git(repo, "config", "core.editor", "true")
        with pytest.raises(git_workspace.GitError):
            git_view.view(str(repo), {"view": "status"})
    with pytest.raises(git_workspace.GitError, match="check it by hand"):
        git_view.view(str(repo), {"view": "status"})
    assert len(notes) == 1


# --- What the sandbox mounts ----------------------------------------------


def _mounts(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]


def test_the_container_mounts_a_worktree_s_pointer_read_only(repo, worktree):
    mounts = _mounts(sandbox.container_command("docker", BOX, "true", str(worktree), "n"))
    assert mounts[0] == f"{worktree}:/workspace:rw"
    assert f"{worktree}/.git:/workspace/.git:ro" in mounts
    admin = git_boundary.admin_dir(worktree)
    assert f"{admin}:{admin}:ro" in mounts and f"{repo}/.git/objects:{repo}/.git/objects:ro" in mounts


def test_the_container_mounts_a_real_repository_read_only(repo):
    mounts = _mounts(sandbox.container_command("podman", BOX, "true", str(repo), "n"))
    assert mounts == [f"{repo}:/workspace:rw", f"{repo}/.git:/workspace/.git:ro"]


def test_a_folder_without_a_repository_gets_no_extra_mount(tmp_path):
    assert _mounts(sandbox.container_command("docker", BOX, "true", str(tmp_path), "n")) == [f"{tmp_path}:/workspace:rw"]


def test_the_container_reads_only_the_worktree_s_own_repository(repo, worktree, other):
    """The folders mounted for git reads come from git's record, never from the pointer."""
    before = sandbox.git_mounts(str(worktree))
    _named_by_a_file(worktree, other)
    assert sandbox.git_mounts(str(worktree)) == before
    assert not any(str(other) in m for m in before)


@pytest.fixture
def bwrap_path(monkeypatch):
    if not shutil.which("bwrap"):
        monkeypatch.setattr(sandbox.shutil, "which", lambda name: f"/usr/bin/{name}")


@pytest.mark.parametrize("which", ["repo", "worktree"])
def test_bwrap_mounts_the_repository_or_pointer_read_only(request, bwrap_path, which):
    folder = request.getfixturevalue(which)
    argv = sandbox.bwrap_command(BOX, "true", str(folder))
    at = argv.index(f"{folder}/.git")
    assert argv[at - 1:at + 2] == ["--ro-bind", f"{folder}/.git", "/workspace/.git"]
    assert at > argv.index("--bind")  # Bubblewrap applies its mounts in order.


def _bwrap_works() -> bool:
    path = shutil.which("bwrap")
    return bool(path) and subprocess.run(
        [path, "--ro-bind", "/", "/", "--unshare-all", "true"], capture_output=True, check=False).returncode == 0


def _container_image() -> str | None:
    if not shutil.which("docker"):
        return None
    for image in filter(None, (os.getenv("FABRIQUE_TEST_GIT_IMAGE"), "alpine/git:latest", "python:3.12")):
        done = subprocess.run(["docker", "run", "--rm", "--pull=never", "--entrypoint", "git", image, "--version"],
                              capture_output=True, check=False)
        if done.returncode == 0:
            return image
    return None


@pytest.mark.parametrize("mode", ["bwrap", "container"])
@pytest.mark.parametrize("which", ["repo", "worktree"])
def test_a_real_sandbox_cannot_write_the_repository_and_can_write_the_rest(request, monkeypatch, which, mode):
    image = _container_image() if mode == "container" else None
    if not (image if mode == "container" else _bwrap_works()):
        pytest.skip(f"no {mode} sandbox with git on this machine")
    monkeypatch.delenv("FABRIQUE_SANDBOX_REQUIRED", raising=False)
    folder = request.getfixturevalue(which)
    dotgit = folder / ".git"
    before = dotgit.read_bytes() if dotgit.is_file() else (dotgit / "config").read_bytes()
    script = (
        "echo x > made.txt; "
        "(echo x > .git || echo x > .git/config || echo x > .git/new) 2>/dev/null && echo WROTE; "
        "mv .git moved 2>/dev/null && echo MOVED; rm -rf .git 2>/dev/null; "
        "git -c safe.directory='*' log --format=%s; "
        "mkdir own && cd own && git init -q && git -c user.name=t -c user.email=t@example.com "
        "commit -q --allow-empty -m own && git log --format=%s"
    )
    asked = {"mode": mode, **({"image": image} if image else {})}
    result = sandbox.run_sandboxed(script, str(folder), asked, 60)
    assert "WROTE" not in result["stdout"] and "MOVED" not in result["stdout"]
    assert (folder / "made.txt").is_file()
    assert (dotgit.read_bytes() if dotgit.is_file() else (dotgit / "config").read_bytes()) == before
    assert "own" in result["stdout"]
    if which == "repo" or mode == "container":  # bwrap does not mount a worktree's repository.
        assert "first" in result["stdout"]
    assert "git_restored" not in result["sandbox"]
    assert git_view.view(str(folder), {"view": "status"})["ok"]


def test_a_sandboxed_run_reports_what_it_put_right(worktree, other, bwrap_path, monkeypatch):
    def run(argv, timeout, **kwargs):
        _named_by_a_file(worktree, other)
        return {"exit_code": 0, "stdout": "", "stderr": "", "timed_out": False, "output_truncated": False}

    monkeypatch.setattr(sandbox, "run_bounded", run)
    monkeypatch.delenv("FABRIQUE_SANDBOX_REQUIRED", raising=False)
    result = sandbox.run_sandboxed("true", str(worktree), {"mode": "bwrap"}, 5)
    assert len(result["sandbox"]["git_restored"]) == 1
    assert (worktree / ".git").read_text() == f"gitdir: {git_boundary.admin_dir(worktree)}\n"


# --- One place builds git -------------------------------------------------


def test_the_index_lock_is_looked_for_in_the_recorded_git_dir(worktree, other):
    _named_by_a_file(worktree, other)
    assert git_lock.git_dir(worktree) == git_boundary.admin_dir(worktree)


def test_every_host_git_is_built_by_the_boundary():
    """``delivery_snapshot`` names its own store, in the daemon's state folder."""
    allowed = {"git_boundary.py", "delivery_snapshot.py"}
    found = set()
    for path in DAEMON.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.List) and node.elts and isinstance(node.elts[0], ast.Constant) \
                    and node.elts[0].value == "git" and path.name != "host_folders.py":
                found.add(path.name)
    assert found == allowed
