"""Deterministic resolvers before the agent (issue #781, point 2).

When a merge of the sprint integration conflicts, the daemon first tries the
shapes it can resolve by rule (``vscode-daemon/git_auto_resolve.py``): both
sides identical, changelog fragments as a union of lines, JSON files merged
key by key. It commits only when every conflicted file of the merge resolves
and passes ``git_resolve``'s checks; anything else is reported as before.
Real git in ``tmp_path``.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_auto_resolve
import sprint_integration
import sprint_integration_helpers
from sprint_integration_helpers import _deliver
from test_git_workflow import git

repo = sprint_integration_helpers.repo


def _base(repo, files):
    for path, content in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(content)
        git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "base")


def _integrate(repo, sprint=4):
    return sprint_integration.integrate(
        str(repo),
        {
            "branch": f"fabrique/sprint-{sprint}",
            "merge": ["fabrique/task-1", "fabrique/task-2"],
        },
    )


def _dumped(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def test_i18n_keys_added_on_both_sides_are_merged_and_committed(repo):
    base = {"nav": {"review": "Review", "sprints": "Sprints"}}
    _base(repo, {"frontend/en.json": _dumped(base)})
    one = {"nav": {**base["nav"], "quotas": "Quotas"}}
    two = {"nav": {**base["nav"], "memory": "Memory"}}
    _deliver(repo, 1, {"frontend/en.json": _dumped(one)})
    _deliver(repo, 2, {"frontend/en.json": _dumped(two)})

    reply = _integrate(repo)

    assert reply["ok"] is True and reply["conflict"] is None
    assert reply["conflicts"] == []
    [resolved] = reply["resolved"]
    assert resolved["branch"] == "fabrique/task-2"
    assert resolved["files"] == [{"path": "frontend/en.json", "method": "union-json"}]
    assert reply["merged"][1]["resolved"] == resolved["files"]
    merged = json.loads((Path(reply["worktree"]) / "frontend/en.json").read_text())
    assert merged == {"nav": {**base["nav"], "quotas": "Quotas", "memory": "Memory"}}
    message = git(repo, "log", "-1", "--format=%B", "fabrique/sprint-4")
    assert "deterministic: union-json frontend/en.json" in message
    assert git(Path(reply["worktree"]), "status", "--porcelain") == ""


def test_a_compact_json_keeps_its_layout(repo):
    # contexts.json writes some lists on one line: not json.dumps's layout.
    base = '{\n  "tests": {\n    "a.py": ["x"],\n    "b.py": ["y"]\n  }\n}\n'
    one = '{\n  "tests": {\n    "a.py": ["x"],\n    "b.py": ["y"],\n    "c.py": ["z"]\n  }\n}\n'
    two = '{\n  "tests": {\n    "a.py": ["x"],\n    "b.py": ["y"],\n    "d.py": ["w", "v"]\n  }\n}\n'
    _base(repo, {"contexts.json": base})
    _deliver(repo, 1, {"contexts.json": one})
    _deliver(repo, 2, {"contexts.json": two})

    reply = _integrate(repo)

    assert reply["ok"] is True, reply["conflicts"]
    text = (Path(reply["worktree"]) / "contexts.json").read_text()
    assert '    "c.py": ["z"],\n    "d.py": ["w", "v"]\n' in text
    assert json.loads(text)["tests"]["d.py"] == ["w", "v"]


def test_a_key_changed_differently_on_both_sides_is_a_real_conflict(repo):
    _base(repo, {"en.json": _dumped({"a": "x", "b": "y"})})
    _deliver(repo, 1, {"en.json": _dumped({"a": "one", "b": "y"})})
    _deliver(repo, 2, {"en.json": _dumped({"a": "two", "b": "y"})})

    reply = _integrate(repo)

    assert reply["ok"] is False and reply["resolved"] == []
    assert reply["conflict"]["files"] == ["en.json"]
    assert git(Path(reply["worktree"]), "status", "--porcelain") == ""


def test_changelog_fragments_are_a_union_of_lines(repo):
    _base(repo, {"changelog.d/781-x.md": "Added\n\n* first\n"})
    _deliver(repo, 1, {"changelog.d/781-x.md": "Added\n\n* first\n* one\n"})
    _deliver(repo, 2, {"changelog.d/781-x.md": "Added\n\n* first\n* two\n"})

    reply = _integrate(repo)

    assert reply["ok"] is True
    assert reply["resolved"][0]["files"][0]["method"] == "union-lines"
    text = (Path(reply["worktree"]) / "changelog.d/781-x.md").read_text()
    assert text == "Added\n\n* first\n* one\n* two\n"


def test_the_merge_is_all_or_nothing_across_its_files(repo):
    # The JSON resolves by rule, the Python file does not: nothing is committed.
    _base(repo, {"en.json": _dumped({"a": "x"}), "app.py": "x = 0\n"})
    _deliver(repo, 1, {"en.json": _dumped({"a": "x", "b": "1"}), "app.py": "x = 1\n"})
    _deliver(repo, 2, {"en.json": _dumped({"a": "x", "c": "2"}), "app.py": "x = 2\n"})

    reply = _integrate(repo)

    assert reply["ok"] is False and reply["resolved"] == []
    assert sorted(reply["conflict"]["files"]) == ["app.py", "en.json"]
    assert git(Path(reply["worktree"]), "status", "--porcelain") == ""


def test_the_rules_alone():
    merge = git_auto_resolve.merge_json
    assert merge({"l": [1]}, {"l": [1, 2]}, {"l": [1, 3]}) == {"l": [1, 2, 3]}
    assert merge({"a": 1, "b": 2}, {"a": 1}, {"a": 1, "b": 2, "c": 3}) == {
        "a": 1,
        "c": 3,
    }
    for base, ours, theirs in (
        ({"a": 1}, {"a": 2}, {"a": 3}),
        ({"l": [1, 2]}, {"l": [2]}, {"l": [1, 2, 3]}),
        ({"a": 1}, {"a": True}, {"a": 2}),
    ):
        try:
            merge(base, ours, theirs)
        except git_auto_resolve._Conflict:
            continue
        raise AssertionError((base, ours, theirs))
    marked = (
        "x\n<<<<<<< ours\nsame\n||||||| base\nold\n=======\nsame\n>>>>>>> theirs\ny\n"
    )
    content, method = git_auto_resolve.resolve_file("a.py", marked, "", "", "")
    assert (content, method) == ("x\nsame\ny\n", "identical")
    assert git_auto_resolve.resolve_file(
        "a.py", marked.replace("\nsame\n>", "\nother\n>"), "", "", ""
    ) == (None, None)
