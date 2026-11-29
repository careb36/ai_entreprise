"""Tasks of one plan naming a common file run one after the other (issue #781, point 1)."""

from services.planning import changelog_order, file_overlap, task_size

# ``criteria_tests.ACCEPTANCE_KIND``, written out: this test imports no evidence module.
ACCEPTANCE_KIND = "acceptance_tests"


def _task(title, description="", depends_on=(), **extra):
    return {
        "title": title,
        "description": description,
        "assignee": "Developer",
        "depends_on": list(depends_on),
        **extra,
    }


def test_sprint_5_task_19_waits_for_the_task_owning_task_details():
    pages = ", ".join(f"frontend/src/pages/Page{i}.tsx" for i in range(5))
    tasks = [
        _task("TaskDetails side column", "Edit frontend/src/pages/TaskDetails.tsx"),
        _task("Named page widths", f"Widths in {pages} and TaskDetails.tsx"),
    ]
    result = file_overlap.ordered(tasks)
    assert result[0] == tasks[0]
    assert result[1]["depends_on"] == [0]
    assert result[1]["overlap"] == [
        {
            "with": 0,
            "with_title": "TaskDetails side column",
            "files": ["TaskDetails.tsx"],
            "files_shared": 1,
        }
    ]
    assert "Ordered by the platform after task 1" in result[1]["description"]
    assert "TaskDetails.tsx" in result[1]["description"].split("Ordered")[1]


def test_disjoint_files_and_no_files_are_left_alone():
    tasks = [
        _task("A", "Edit src/a.py"),
        _task("B", "Edit src/b.py"),
        _task("C", "Write the docs"),
    ]
    assert file_overlap.ordered(tasks) == tasks


def test_a_pair_already_ordered_either_way_gets_no_edge():
    tasks = [
        _task("A", "Edit src/a.py", depends_on=[2]),
        _task("B", "Edit src/b.py"),
        _task("C", "Edit src/a.py"),
    ]
    # C after A would close a cycle (A waits for C): left as the PO wrote it.
    assert file_overlap.ordered(tasks) == tasks
    chain = [
        _task("A", "Edit src/a.py"),
        _task("B", "Edit src/b.py", depends_on=[0]),
        _task("C", "Edit src/a.py", depends_on=[1]),
    ]
    assert file_overlap.ordered(chain) == chain


def test_three_tasks_on_one_file_form_a_chain():
    tasks = [_task(t, "Edit src/app.ts") for t in ("A", "B", "C")]
    result = file_overlap.ordered(tasks)
    assert [t["depends_on"] for t in result] == [[], [0], [1]]
    assert result[2]["overlap"][0]["with"] == 1


def test_acceptance_and_changelog_tasks_are_never_ordered_here():
    tasks = [
        _task("Tests", "Write tests/test_app.py", kind=ACCEPTANCE_KIND),
        _task("App", "Edit tests/test_app.py and src/app.py"),
        _task("Changelog fragment", "Write changelog.d/1.md from src/app.py"),
    ]
    tasks = changelog_order.last(tasks)
    result = file_overlap.ordered(tasks)
    assert result == tasks
    assert result[2]["depends_on"] == [0, 1]


def test_the_same_file_by_suffix_not_by_bare_name_alone():
    assert file_overlap.shared_files(
        ["pages/TaskDetails.tsx", "src/x/index.ts"],
        ["frontend/src/pages/TaskDetails.tsx", "src/y/index.ts"],
    ) == ["pages/TaskDetails.tsx"]


def test_split_parts_stay_ordered_and_no_cycle_after_a_split():
    pages = [f"frontend/src/pages/P{i}.tsx" for i in range(12)]
    tasks = [
        _task("Widths", "Apply to " + ", ".join(pages)),
        _task("P3 header", "Edit frontend/src/pages/P3.tsx"),
    ]
    split = task_size.split_large(tasks, 8)
    result = file_overlap.ordered(split)
    assert result[0]["depends_on"] == [] and result[1]["depends_on"] == [0]
    last = result[-1]
    assert last["title"] == "P3 header"
    # Each part quotes the whole task's text: the latest part, so after both.
    assert last["depends_on"] == [1]
    assert last["overlap"][0]["files"] == ["frontend/src/pages/P3.tsx"]
