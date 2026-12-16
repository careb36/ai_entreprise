"""Tasks of one plan naming a common file are ordered, or the file given to one (issue #781, point 1)."""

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


def test_sprint_5_task_details_is_given_to_the_task_owning_it_not_ordered():
    # Task 19 named 45 pages, among them the one task 20 restructured: the
    # file is incidental to it (rule incidental-overlap), so it goes to task
    # 20 and task 19 runs beside it instead of waiting for it.
    pages = ", ".join(f"frontend/src/pages/Page{i}.tsx" for i in range(5))
    tasks = [
        _task("TaskDetails side column", "Edit frontend/src/pages/TaskDetails.tsx"),
        _task("Named page widths", f"Widths in {pages} and TaskDetails.tsx"),
    ]
    result = file_overlap.ordered(tasks)
    assert [t["depends_on"] for t in result] == [[], []]
    assert result[0]["overlap"] == [
        {
            "with": 1,
            "with_title": "Named page widths",
            "files": ["frontend/src/pages/TaskDetails.tsx"],
            "files_shared": 1,
            "decision": "assign",
            "rule": "incidental-overlap",
            "shares": {"this": 1.0, "other": 0.167},
            "owner": 0,
            "access": "write",
        }
    ]
    (given,) = result[1]["overlap"]
    assert (given["owner"], given["access"], given["files"]) == (
        0,
        "read",
        ["TaskDetails.tsx"],
    )
    assert "Given by the platform to task 1" in result[1]["description"]
    assert "does not edit them" in result[1]["description"]
    owner_note = result[0]["description"].split("Given to this task")[1]
    assert "task 2 ('Named page widths')" in owner_note
    assert "Widths in frontend/src/pages/Page0.tsx" in owner_note


def test_a_file_central_to_both_tasks_orders_them_and_records_why():
    tasks = [
        _task("Side column", "Edit frontend/src/pages/TaskDetails.tsx"),
        # Three files, one shared: too few for a wider change, so it is central.
        _task("Header", "Edit TaskDetails.tsx, a.ts, b.ts"),
    ]
    result = file_overlap.ordered(tasks)
    assert result[1]["depends_on"] == [0]
    (entry,) = result[1]["overlap"]
    assert entry["decision"] == "order" and entry["rule"] == "incidental-overlap"
    assert entry["shares"] == {"this": 0.333, "other": 1.0}
    assert "Ordered by the platform after task 1" in result[1]["description"]
    assert "overlap" not in result[0]


def test_the_rule_gives_the_file_to_the_task_it_is_central_to():
    decide = file_overlap.decide
    assert decide(1, 1, 1, 1)["decision"] == "order"
    assert decide(4, 2, 1, 1)["decision"] == "order"  # 50%: central
    assert decide(4, 1, 1, 1) == {
        "decision": "assign",
        "owner": "earlier",
        "rule": "incidental-overlap",
        "shares": {"later": 0.25, "earlier": 1.0},
    }
    assert decide(1, 1, 8, 1)["owner"] == "later"
    # Both wide and the same share: the earlier task keeps it.
    assert decide(8, 1, 8, 1)["owner"] == "earlier"
    assert decide(3, 0, 3, 0)["decision"] == "order"  # fewer than 4 files


def test_a_given_file_is_no_longer_the_wide_tasks_so_two_owners_never_race():
    pages = ", ".join(f"src/p{i}.ts" for i in range(7))
    tasks = [
        _task("A", "Edit src/app.ts"),
        _task("Wide", f"Touch {pages} and src/app.ts"),
        _task("C", "Edit src/app.ts"),
    ]
    result = file_overlap.ordered(tasks)
    # app.ts goes to A; the wide task no longer writes it; C waits for A.
    assert [t["depends_on"] for t in result] == [[], [], [0]]
    assert [o["access"] for o in result[1]["overlap"]] == ["read"]
    assert {o["decision"] for o in result[0]["overlap"]} == {"assign"}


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
    # P3.tsx is one of twelve for each part: given to the task about it, which
    # waits for nothing; each part reads it.
    assert last["depends_on"] == []
    assert {o["access"] for o in last["overlap"]} == {"write"}
    assert last["overlap"][0]["files"] == ["frontend/src/pages/P3.tsx"]
    assert all(r["overlap"][0]["access"] == "read" for r in result[:-1])
    # Each part quotes the whole task's text: its intent is handed over once.
    assert last["description"].count("Given to this task by the platform") == 1
