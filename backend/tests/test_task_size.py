"""A task too large for one delivery is split by area (issue #782, point 6)."""

from services.planning import changelog_order, task_size


def _paths(folder, count, ext="tsx"):
    return [f"{folder}/Page{i}.{ext}" for i in range(count)]


def _task(title, paths=(), depends_on=(), **extra):
    return {
        "title": title,
        "description": "Apply the widths to " + ", ".join(paths),
        "assignee": "Developer",
        "depends_on": list(depends_on),
        **extra,
    }


def test_named_files_reads_paths_not_urls_versions_or_abbreviations():
    text = (
        "Change frontend/src/App.tsx and ./backend/app/main.py, see "
        "https://example.com/docs/guide.md, e.g. version 1.2, and README.md; "
        "frontend/src/App.tsx again, /src/test/setup.ts."
    )
    assert task_size.named_files(text) == [
        "frontend/src/App.tsx",
        "backend/app/main.py",
        "src/test/setup.ts",
        "README.md",
    ]


def test_a_task_within_the_limit_is_left_alone():
    tasks = [_task("A", _paths("src", task_size.MAX_FILES)), _task("B", [], [0])]
    assert task_size.split_large([dict(t) for t in tasks], 12) == tasks


def test_a_large_task_is_split_by_folder_with_dependencies_kept():
    paths = _paths("frontend/src/pages", 6) + _paths("frontend/src/components", 6)
    tasks = [
        _task("Setup", ["src/a.py"]),
        _task("Widths", paths, [0]),
        _task("Docs", ["docs/x.md"], [1]),
    ]
    result = task_size.split_large(tasks, 8)
    assert [t["title"] for t in result] == [
        "Setup",
        "Widths (1/2: frontend/src/components)",
        "Widths (2/2: frontend/src/pages)",
        "Docs",
    ]
    parts = result[1:3]
    assert parts[0]["split_from"]["files"] == sorted(
        _paths("frontend/src/components", 6)
    )
    assert parts[1]["split_from"] == {
        "title": "Widths",
        "part": 2,
        "parts": 2,
        "files_named": 12,
        "files": sorted(_paths("frontend/src/pages", 6)),
    }
    assert "frontend/src/pages/Page0.tsx" in parts[1]["description"]
    assert "Part 2 of 2" in parts[1]["description"]
    # Each part keeps what the task waited for and follows the part before.
    assert [t["depends_on"] for t in result] == [[], [0], [0, 1], [1, 2]]


def test_one_large_folder_is_cut_into_pieces_within_the_scope():
    tasks = [_task("Widths", _paths("frontend/src/pages", 45)), _task("Other")]
    result = task_size.split_large(tasks, 8)
    assert len(result) == 7  # ceil(45 / 8) = 6 parts and the other task
    sizes = [len(t["split_from"]["files"]) for t in result[:6]]
    assert sum(sizes) == 45 and max(sizes) <= task_size.MAX_FILES
    assert result[6]["depends_on"] == []


def test_the_split_never_passes_the_scope_limit():
    tasks = [_task("Widths", _paths("src/pages", 45)), _task("B"), _task("C")]
    result = task_size.split_large(tasks, 4)
    assert len(result) == 4
    assert sum(len(t["split_from"]["files"]) for t in result[:2]) == 45


def test_without_room_the_task_is_kept_whole_and_flagged():
    tasks = [_task("Widths", _paths("src/pages", 20)), _task("B")]
    result = task_size.split_large(tasks, 2)
    assert [t["title"] for t in result] == ["Widths", "B"]
    assert result[0]["oversized"] == {"files_named": 20, "limit": task_size.MAX_FILES}
    assert "several small edits" in result[0]["description"]
    assert "split_from" not in result[0]


def test_acceptance_and_changelog_tasks_are_never_split():
    many = _paths("src", 20)
    tests = _task("Tests", many, kind="acceptance_tests")
    changelog = _task("Write the changelog", many)
    assert changelog_order.is_changelog_task(changelog)
    result = task_size.split_large([tests, changelog], 12)
    assert [t["title"] for t in result] == ["Tests", "Write the changelog"]
    assert not any("oversized" in t or "split_from" in t for t in result)


def test_a_task_waiting_on_a_split_one_waits_for_every_part():
    tasks = [
        _task("Big", _paths("a", 9) + _paths("b", 9)),
        _task("Update the changelog", ["CHANGELOG.md"], [0]),
    ]
    result = task_size.split_large(tasks, 12)
    assert len(result) == 4
    assert result[-1]["depends_on"] == [0, 1, 2]
    assert changelog_order.last([dict(t) for t in result])[-1]["depends_on"] == [
        0,
        1,
        2,
    ]


def test_parts_keep_folders_whole_when_they_fit():
    paths = _paths("c", 4) + _paths("a", 3) + _paths("b", 2)
    parts = task_size.parts_of(paths, 2)
    assert parts == [_paths("a", 3) + _paths("b", 2), _paths("c", 4)]


def test_parts_fall_back_to_plain_cuts_when_folders_do_not_pack():
    paths = _paths("a", 3) + _paths("b", 3) + _paths("c", 4)
    parts = task_size.parts_of(paths, 2)
    assert parts == [paths[:5], paths[5:]]
