"""``workspace.instructions``: the project's AGENTS.md / CLAUDE.md chain (PROTOCOL.md §5.16)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

import agent_instructions
import workspace_read


def _resolve(workspace_path: str, relative: str):
    """The daemon's resolver (``daemon._resolve_target_path``), without importing nats."""
    root = Path(workspace_path).resolve()
    candidate = (root / (relative or "")).resolve()
    try:
        parts = candidate.relative_to(root).parts + Path(relative or "").parts
    except ValueError:
        return None
    return None if {".git", ".svn", ".hg"}.intersection(parts) else candidate


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _collect(root: Path, **data):
    return agent_instructions.collect(str(root), data, _resolve)


def test_the_chain_runs_from_the_root_down_to_the_tasks_folder(tmp_path):
    _write(
        tmp_path,
        {
            "AGENTS.md": "root rules\n",
            "CLAUDE.local.md": "my local note\n",
            "pkg/AGENTS.md": "pkg rules\n",
            "pkg/sub/CLAUDE.md": "sub rules\n",
            "pkg/sub/mod.py": "x = 1\n",
            "other/AGENTS.md": "not on the path\n",
        },
    )
    reply = _collect(tmp_path, paths=["pkg/sub/mod.py"])
    assert [f["path"] for f in reply["files"]] == [
        "AGENTS.md",
        "CLAUDE.local.md",
        "pkg/AGENTS.md",
        "pkg/sub/CLAUDE.md",
    ]
    assert reply["folders"] == ["", "pkg", "pkg/sub"]
    first = reply["files"][0]
    assert first["sha256"] == hashlib.sha256(b"root rules\n").hexdigest()
    assert first["truncated"] is False and first["folder"] == ""


def test_without_paths_only_the_root_is_read(tmp_path):
    _write(tmp_path, {"AGENTS.md": "root\n", "pkg/AGENTS.md": "pkg\n"})
    reply = _collect(tmp_path)
    assert [f["path"] for f in reply["files"]] == ["AGENTS.md"]
    assert reply["folders"] == [""]


def test_a_duplicate_in_the_same_folder_is_sent_once(tmp_path):
    _write(tmp_path, {"AGENTS.md": "same\n", "CLAUDE.md": "  same  \n\n"})
    reply = _collect(tmp_path)
    assert [f["path"] for f in reply["files"]] == ["AGENTS.md"]
    assert reply["skipped"] == [
        {
            "path": "CLAUDE.md",
            "reason": "duplicate",
            "duplicate_of": "AGENTS.md",
            "sha256": hashlib.sha256(b"  same  \n\n").hexdigest(),
        }
    ]


def test_over_budget_the_broader_file_goes_first(tmp_path):
    _write(tmp_path, {"AGENTS.md": "r" * 300, "pkg/AGENTS.md": "p" * 300})
    reply = _collect(tmp_path, paths=["pkg"], max_bytes=400)
    assert [f["path"] for f in reply["files"]] == ["pkg/AGENTS.md"]
    assert {"path": "AGENTS.md", "reason": "budget"}.items() <= reply["skipped"][0].items()
    assert reply["bytes"] == 300


def test_the_most_specific_file_alone_is_cut_to_fit(tmp_path):
    _write(tmp_path, {"AGENTS.md": "é" * 1000})
    reply = _collect(tmp_path, max_bytes=500)
    (only,) = reply["files"]
    assert only["truncated"] is True
    assert len(only["text"].encode("utf-8")) <= 500
    assert only["text"].endswith(agent_instructions.TRUNCATED_NOTE)
    # The hash is the whole file's, as read.
    assert only["sha256"] == hashlib.sha256(("é" * 1000).encode()).hexdigest()
    assert only["bytes"] == 2000


def test_a_zero_budget_reads_nothing(tmp_path):
    _write(tmp_path, {"AGENTS.md": "rules\n"})
    reply = _collect(tmp_path, max_bytes=0)
    assert reply["files"] == [] and reply["bytes"] == 0


def test_the_budget_is_capped(tmp_path):
    reply = _collect(tmp_path, max_bytes=10**9)
    assert reply["max_bytes"] == agent_instructions.MAX_BYTES
    assert _collect(tmp_path, max_bytes="many")["max_bytes"] == agent_instructions.DEFAULT_MAX_BYTES


def test_paths_out_of_the_project_are_ignored(tmp_path):
    _write(tmp_path, {"AGENTS.md": "root\n"})
    reply = _collect(tmp_path, paths=["../x", "/etc/passwd", "C:/x", 3])
    assert reply["folders"] == [""]
    assert reply["ignored"] == ["../x", "/etc/passwd", "3", "C:/x"]


def test_skipped_and_secret_folders_are_not_entered(tmp_path):
    _write(
        tmp_path,
        {
            "node_modules/pkg/AGENTS.md": "dependency's rules\n",
            ".ssh/AGENTS.md": "never\n",
        },
    )
    assert _collect(tmp_path, paths=["node_modules/pkg/a.js"])["folders"] == [""]
    assert _collect(tmp_path, paths=[".ssh/x"])["folders"] == [""]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_symlink_out_of_the_project_is_never_read(tmp_path):
    project, outside = tmp_path / "project", tmp_path / "outside"
    project.mkdir()
    _write(outside, {"AGENTS.md": "outside rules\n"})
    (project / "AGENTS.md").symlink_to(outside / "AGENTS.md")
    reply = _collect(project)
    assert reply["files"] == []
    assert reply["skipped"] == [{"path": "AGENTS.md", "reason": "outside"}]


def test_a_folder_named_like_the_file_is_not_read(tmp_path):
    (tmp_path / "AGENTS.md").mkdir()
    reply = _collect(tmp_path)
    assert reply["skipped"] == [{"path": "AGENTS.md", "reason": "not_a_file"}]


def test_a_file_over_the_source_cap_is_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_instructions, "MAX_SOURCE_BYTES", 10)
    _write(tmp_path, {"AGENTS.md": "x" * 11})
    reply = _collect(tmp_path)
    assert reply["skipped"] == [{"path": "AGENTS.md", "reason": "too_large"}]


def test_an_empty_file_is_reported_not_sent(tmp_path):
    _write(tmp_path, {"AGENTS.md": "\n  \n"})
    reply = _collect(tmp_path)
    assert reply["files"] == [] and reply["skipped"][0]["reason"] == "empty"


def test_paths_must_be_a_bounded_list(tmp_path):
    with pytest.raises(workspace_read.ReadError) as not_a_list:
        _collect(tmp_path, paths="pkg")
    assert not_a_list.value.status == 400
    with pytest.raises(workspace_read.ReadError):
        _collect(tmp_path, paths=["a"] * (agent_instructions.MAX_PATHS + 1))


def test_a_missing_project_is_a_404(tmp_path):
    with pytest.raises(workspace_read.ReadError) as missing:
        _collect(tmp_path / "nope")
    assert missing.value.status == 404
