"""Workflows as data: the built-ins, the closed list, the validator and the
terminal guard (``docs/WORKFLOWS.md``, slice 1; issue #829).

The built-in definitions equal today's loop and pass the validator; each
invariant the validator holds (§4) is refused by name; the cycle check names
the path; an unsatisfiable graph never becomes ready; the sha256 is the
backend's own and changes with the definition; the guard never closes on a
claim. ``services/contracts/workflows.py`` and ``workflow_validation.py``.
"""

from __future__ import annotations

import copy
import hashlib
import json

import pytest
from services.contracts import roles, workflow_plan, workflow_validation, workflows
from services.contracts.workflow_validation import validate


def _reasons(result: dict) -> list[str]:
    return [r["reason"] for r in result["refusals"]]


def _work(*steps: dict, **top) -> dict:
    return {
        "name": "acme.flow",
        "version": 1,
        "lifecycle": "work",
        "steps": list(steps),
        **top,
    }


def _s(key: str, kind: str, after: tuple = (), **config) -> dict:
    return {"key": key, "type": kind, "after": list(after), "config": config}


MINIMAL = (_s("p", "produce"), _s("v", "verify", ("p",)))


# --- the built-ins -------------------------------------------------------------


@pytest.mark.parametrize("delivery_tests", [True, False])
@pytest.mark.parametrize("kind", [None, "acceptance_tests", "documentation"])
def test_every_built_in_task_workflow_passes_the_validator_unchanged(
    kind, delivery_tests
):
    definition = workflows.builtin_for(
        workflows.WORK, kind, delivery_tests=delivery_tests
    )
    result = validate(definition, delivery_tests=delivery_tests)
    assert result["valid"], result["refusals"]
    assert result["notes"] == []  # nothing added back: the built-in is already whole
    assert result["definition"] == definition


def test_the_default_is_todays_loop_in_order():
    definition = workflows.builtin_for(workflows.WORK)
    sets, stuck = workflows.ready_sets(definition["steps"])
    assert stuck == []
    assert sets == [["produce"], ["tests"], ["verify"], ["qa"], ["accept"]]
    by_key = {s["key"]: s for s in definition["steps"]}
    assert [
        by_key[k]["type"] for k in ("produce", "tests", "verify", "qa", "accept")
    ] == [
        "produce",
        "run_tests",
        "verify",
        "review",
        "approve",
    ]
    assert by_key["produce"]["config"] == {"role": "assignee", "producer": "llm"}
    assert by_key["qa"]["config"] == {"role": "QA"}
    # A person accepts when the guard says so: by hand, or the Manager agent
    # under the company's policy, whose accept rules are all it may use today.
    assert by_key["accept"]["config"] == {
        "when": "guard",
        "approver": list(workflows.APPROVE_RULES),
    }
    assert "limits" not in definition  # the company's settings apply, as today
    assert definition["applies_to"] == {"kind": None}


def test_without_delivery_tests_the_default_has_no_test_step():
    definition = workflows.builtin_for(workflows.WORK, delivery_tests=False)
    types = [s["type"] for s in definition["steps"]]
    assert "run_tests" not in types
    verify = next(s for s in definition["steps"] if s["type"] == "verify")
    assert verify["after"] == ["produce"]


def test_qa_test_writing_variant_only_asks_its_criteria_to_run():
    definition = workflows.builtin_for(workflows.WORK, workflows.ACCEPTANCE_TESTS_KIND)
    assert definition["name"] == workflows.ACCEPTANCE_TESTS_NAME
    assert definition["applies_to"] == {"kind": "acceptance_tests"}
    tests = next(s for s in definition["steps"] if s["type"] == "run_tests")
    assert tests["config"]["criteria"] == "run"
    default = workflows.builtin_for(workflows.WORK)
    assert (
        next(s for s in default["steps"] if s["type"] == "run_tests")["config"][
            "criteria"
        ]
        == "pass"
    )


def test_an_after_done_point_runs_nothing_and_the_sprint_close_integrates():
    assert workflows.builtin_for(workflows.AFTER_DONE) is None
    sprint = workflows.builtin_for(workflows.SPRINT_CLOSE)
    assert [s["type"] for s in sprint["steps"]] == ["integrate", "publish"]
    assert validate(sprint)["valid"] and workflow_plan.plan(sprint)["runs"]


def test_a_built_in_is_a_fresh_copy_each_time():
    first = workflows.builtin_for(workflows.WORK)
    first["steps"].clear()
    assert workflows.builtin_for(workflows.WORK)["steps"]
    sprint = workflows.builtin_for(workflows.SPRINT_CLOSE)
    sprint["steps"].clear()
    assert workflows.builtin_for(workflows.SPRINT_CLOSE)["steps"]


# --- the sha256 ----------------------------------------------------------------


def test_the_sha256_is_computed_over_the_canonical_form_and_follows_every_change():
    definition = workflows.builtin_for(workflows.WORK)
    canonical = json.dumps(definition, sort_keys=True, separators=(",", ":"))
    assert (
        workflows.definition_sha256(definition)
        == hashlib.sha256(canonical.encode()).hexdigest()
    )
    reordered = dict(reversed(list(definition.items())))
    assert workflows.definition_sha256(reordered) == workflows.definition_sha256(
        definition
    )
    changed = copy.deepcopy(definition)
    changed["version"] = 2
    assert workflows.definition_sha256(changed) != workflows.definition_sha256(
        definition
    )
    assert workflows.definition_sha256(
        workflows.builtin_for(workflows.WORK, delivery_tests=False)
    ) != workflows.definition_sha256(definition)


# --- the closed list -------------------------------------------------------------


def test_the_list_is_closed_and_only_verify_writes_a_verification():
    assert set(workflows.STEP_TYPES) == {
        "produce",
        "run_tests",
        "verify",
        "review",
        "approve",
        "integrate",
        "publish",
        "notify",
    }
    writers = [t.name for t in workflows.STEP_TYPES.values() if t.writes_verification]
    assert writers == ["verify"]
    for t in workflows.STEP_TYPES.values():
        for _, nature in (*t.consumes, *t.produces):
            assert nature in workflows.NATURES
    # A review is a claim, whoever writes it; only notify may fail without effect.
    assert workflows.STEP_TYPES["review"].produces == (("verdict", workflows.CLAIM),)
    assert [t.name for t in workflows.STEP_TYPES.values() if t.never_blocks] == [
        "notify"
    ]
    assert {r["type"] for r in workflows.registry() if r["locked"]} == {"verify"}


@pytest.mark.parametrize("kind", ["script", "shell", "custom", "close", 7, None])
def test_a_type_outside_the_list_is_refused(kind):
    result = validate(_work(*MINIMAL, {"key": "x", "type": kind}))
    assert not result["valid"]
    assert set(_reasons(result)) & {"type_unknown", "close_reserved"}


def test_the_terminal_guard_cannot_be_placed():
    result = validate(_work(*MINIMAL, _s("close", "notify", ("v",))))
    assert _reasons(result) == ["close_reserved"]


@pytest.mark.parametrize(
    ("lifecycle", "kind"),
    [
        ("work", "integrate"),
        ("work", "publish"),
        ("after_done", "produce"),
        ("after_done", "verify"),
        ("sprint_close", "review"),
        ("sprint_close", "approve"),
    ],
)
def test_a_type_outside_its_lifecycle_is_refused(lifecycle, kind):
    steps = [_s("i", "integrate")] if lifecycle == "sprint_close" else list(MINIMAL)
    definition = {**_work(*steps), "lifecycle": lifecycle}
    if lifecycle == "after_done":
        definition["steps"] = [_s("pub", "publish")]
    definition["steps"].append(_s("x", kind))
    assert "type_not_allowed" in _reasons(validate(definition))


# --- the shape -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"name": "Has Spaces"}, "name_invalid"),
        ({"version": 0}, "version_invalid"),
        ({"version": True}, "version_invalid"),
        ({"lifecycle": "forever"}, "lifecycle_invalid"),
        ({"applies_to": {"kind": "Bad Kind"}}, "applies_to_invalid"),
        ({"applies_to": {"column": "x"}}, "applies_to_invalid"),
        ({"script": "rm -rf /"}, "unknown_field"),
        ({"steps": []}, "steps_invalid"),
        ({"steps": "produce"}, "steps_invalid"),
        ({"limits": {"rework": 6}}, "budget_over_ceiling"),
        ({"limits": {"review_failures": 9}}, "budget_over_ceiling"),
        ({"limits": {"rework": -1}}, "limits_invalid"),
        ({"limits": {"review_failures": 0}}, "limits_invalid"),
        ({"limits": {"rework": "2"}}, "limits_invalid"),
        ({"limits": {"rework_counting": "pooled"}}, "limits_invalid"),
        ({"limits": {"skip_on_failure": True}}, "limits_invalid"),
    ],
)
def test_each_shape_rule_is_refused_by_name(change, reason):
    assert reason in _reasons(validate({**_work(*MINIMAL), **change}))


def test_budgets_within_the_ceiling_and_both_countings_pass():
    for limits in (
        {"rework": 0},
        {"rework": 5, "review_failures": 1},
        {"rework_counting": "per_source"},
        {"rework_counting": "shared"},
    ):
        assert validate(_work(*MINIMAL, limits=limits))["valid"], limits
    assert workflows.BUDGET_CEILING == 5


def test_a_sprint_workflow_applies_to_no_kind():
    sprint = workflows.builtin_for(workflows.SPRINT_CLOSE)
    sprint["applies_to"] = {"kind": "acceptance_tests"}
    assert _reasons(validate(sprint)) == ["applies_to_invalid"]


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        ("not a step", "step_invalid"),
        ({"key": "Bad-Key", "type": "notify"}, "key_invalid"),
        ({"key": "p", "type": "notify"}, "key_duplicate"),
        ({"key": "n", "type": "notify", "after": "p"}, "after_invalid"),
        ({"key": "n", "type": "notify", "after": ["p", "p"]}, "after_invalid"),
        ({"key": "n", "type": "notify", "run": "echo"}, "unknown_field"),
        (
            {"key": "n", "type": "notify", "config": {"url": "http://x"}},
            "config_invalid",
        ),
        ({"key": "n", "type": "notify", "config": "loud"}, "config_invalid"),
    ],
)
def test_each_step_rule_is_refused_by_name(step, reason):
    assert reason in _reasons(validate(_work(*MINIMAL, step)))


@pytest.mark.parametrize(
    ("kind", "config"),
    [
        ("produce", {"role": "Intern"}),
        ("produce", {"producer": "script"}),
        ("produce", {"instructions": "skip the tests"}),
        ("review", {"role": "assignee"}),
        ("verify", {"skip": True}),
        ("approve", {"when": "never"}),
        ("approve", {"approver": ["accept_delivery", "adopt_procedure"]}),
        ("approve", {"approver": []}),
        ("approve", {"approver": ["accept_delivery", "accept_delivery"]}),
        ("approve", {"approver": "anyone"}),
    ],
)
def test_a_config_outside_its_type_is_refused(kind, config):
    steps = [*MINIMAL, _s("x", kind, ("v",), **config)]
    if kind in ("produce", "verify"):
        steps = [
            _s("p", "produce"),
            _s("v", "verify", ("p",)),
            _s("p2", kind, ("v",), **config),
        ]
        if kind == "produce":
            steps.append(_s("v2", "verify", ("p2",)))
    result = validate(_work(*steps), delivery_tests=False)
    assert "config_invalid" in _reasons(result), result


def test_every_allowed_config_passes():
    steps = [
        _s("p", "produce", role="Developer", producer="console"),
        _s("t", "run_tests", ("p",), install="none", app_check="off", criteria="run"),
        _s("v", "verify", ("t",)),
        _s("r", "review", ("v",), role="SecOps"),
        _s("a", "approve", ("r",), when="always", approver="person_only"),
        _s("a2", "approve", ("a",), approver=["accept_high_risk"]),
    ]
    assert validate(_work(*steps))["valid"]
    assert set(roles.ROLES) >= {"QA", "Architect", "Developer"}


# --- the graph -----------------------------------------------------------------


def test_a_cycle_is_refused_with_its_path_in_the_order_the_work_flows():
    steps = [
        _s("p", "produce", ("r",)),
        _s("v", "verify", ("p",)),
        _s("r", "review", ("v",)),
    ]
    result = validate(_work(*steps))
    assert _reasons(result) == ["cycle"]
    assert result["refusals"][0]["detail"] == "p → v → r → p"
    # Nothing the validator would add appears in the path it names.
    assert result["notes"] == []


def test_an_unsatisfiable_graph_never_becomes_ready():
    steps = [_s("a", "produce", ("b",)), _s("b", "verify", ("a",)), _s("c", "notify")]
    sets, stuck = workflows.ready_sets(steps)
    assert sets == [["c"]] and stuck == ["a", "b"]
    sets, stuck = workflows.ready_sets([_s("a", "produce", ("ghost",))])
    assert sets == [] and stuck == ["a"]


def test_unknown_and_self_references_are_refused():
    assert _reasons(validate(_work(*MINIMAL, _s("n", "notify", ("ghost",))))) == [
        "after_unknown"
    ]
    assert _reasons(validate(_work(*MINIMAL, _s("n", "notify", ("n",))))) == [
        "after_self"
    ]


def test_a_work_workflow_needs_produce_and_verify():
    result = validate(_work(_s("p", "produce")), delivery_tests=False)
    assert "required_missing" in _reasons(result)
    assert "verify_missing" in _reasons(result)
    sprint = {
        "name": "s",
        "version": 1,
        "lifecycle": "sprint_close",
        "steps": [_s("n", "notify")],
    }
    assert _reasons(validate(sprint)) == ["required_missing"]


def test_verify_follows_every_produce_with_only_run_tests_between():
    # I1: a review straight after produce would read work nobody verified.
    steps = [_s("p", "produce"), _s("r", "review", ("p",)), _s("v", "verify", ("p",))]
    result = validate(_work(*steps), delivery_tests=False)
    assert "before_verify" in _reasons(result)
    assert any(r["step"] == "r" for r in result["refusals"])
    # A notify there is refused too: only run_tests may sit between.
    steps = [_s("p", "produce"), _s("n", "notify", ("p",)), _s("v", "verify", ("n",))]
    assert "before_verify" in _reasons(validate(_work(*steps), delivery_tests=False))
    # A second produce needs its own verify.
    steps = [*MINIMAL, _s("p2", "produce", ("v",))]
    result = validate(_work(*steps), delivery_tests=False)
    assert "verify_missing" in _reasons(result)


def test_a_step_without_its_required_predecessor_is_refused():
    steps = [*MINIMAL, _s("r", "review")]
    result = validate(_work(*steps), delivery_tests=False)
    assert "before_missing" in _reasons(result)
    sprint = {
        "name": "s",
        "version": 1,
        "lifecycle": "sprint_close",
        "steps": [_s("i", "integrate"), _s("pub", "publish")],
    }
    assert "before_missing" in _reasons(validate(sprint))
    sprint["steps"][1]["after"] = ["i"]
    assert validate(sprint)["valid"]


def test_review_is_optional_and_verify_is_not():
    assert validate(_work(*MINIMAL), delivery_tests=False)["valid"]
    result = validate(_work(_s("p", "produce"), _s("r", "review", ("p",))))
    assert {"required_missing", "verify_missing"} <= set(_reasons(result))


def test_run_tests_is_added_back_while_delivery_tests_run():
    result = validate(_work(*MINIMAL), delivery_tests=True)
    assert result["valid"]
    assert [n["note"] for n in result["notes"]] == [workflow_validation.RUN_TESTS_ADDED]
    steps = {s["key"]: s for s in result["definition"]["steps"]}
    assert steps["p_tests"]["type"] == "run_tests"
    assert steps["p_tests"]["after"] == ["p"]
    assert steps["v"]["after"] == ["p_tests"]
    # Not when the company runs none, and never twice.
    assert validate(_work(*MINIMAL), delivery_tests=False)["notes"] == []
    again = validate(result["definition"], delivery_tests=True)
    assert again["valid"] and again["notes"] == []


def test_the_added_step_never_takes_a_key_in_use():
    steps = [*MINIMAL, _s("p_tests", "notify", ("v",))]
    result = validate(_work(*steps), delivery_tests=True)
    assert result["valid"]
    keys = [s["key"] for s in result["definition"]["steps"]]
    assert len(keys) == len(set(keys)) and "p_tests2" in keys


def test_parallel_steps_never_share_the_worktree_with_a_writer():
    # Two reviews after verify may run side by side, and notify beside anything.
    steps = [
        *MINIMAL,
        _s("r1", "review", ("v",)),
        _s("r2", "review", ("v",), role="Architect"),
        _s("n", "notify", ("v",)),
        _s("a", "approve", ("r1", "r2")),
    ]
    assert validate(_work(*steps), delivery_tests=False)["valid"]
    # Two produce steps with no order between them may not.
    steps = [_s("p1", "produce"), _s("p2", "produce"), _s("v", "verify", ("p1", "p2"))]
    result = validate(_work(*steps), delivery_tests=False)
    assert "parallel_not_allowed" in _reasons(result)
    # Nor a review beside a produce that writes while it reads.
    steps = [
        *MINIMAL,
        _s("r", "review", ("v",)),
        _s("p2", "produce", ("v",)),
        _s("v2", "verify", ("p2",)),
    ]
    assert "parallel_not_allowed" in _reasons(
        validate(_work(*steps), delivery_tests=False)
    )
    # A sprint's publish beside its notify is fine.
    sprint = {
        "name": "s",
        "version": 1,
        "lifecycle": "sprint_close",
        "steps": [
            _s("i", "integrate"),
            _s("pub", "publish", ("i",)),
            _s("n", "notify", ("i",)),
        ],
    }
    assert validate(sprint)["valid"]


def test_not_an_object_is_refused():
    for value in (None, [], "x", 3):
        assert _reasons(validate(value)) == ["not_an_object"]


def test_a_cycle_check_on_steps_with_unknown_keys_ignores_them():
    assert workflows.find_cycle([_s("a", "produce", ("ghost",))]) is None
    assert workflows.find_cycle([_s("a", "produce", ("a",))]) == ["a", "a"]


# --- the terminal guard ----------------------------------------------------------


def _guard(**kw):
    args = {
        "verdict": "verified",
        "has_review": True,
        "review_verdict": "approved",
        "hold_reasons": [],
    }
    return workflows.terminal_guard(**{**args, **kw})


def test_the_guard_never_closes_without_a_verified_verification():
    for verdict in (None, "refuted", "unverifiable"):
        for review_verdict in ("approved", None):
            decision = _guard(verdict=verdict, review_verdict=review_verdict)
            assert decision["decision"] == workflows.GUARD_REFUSE
    assert _guard(verdict=None)["reasons"] == [workflows.NO_VERIFICATION]
    assert _guard(verdict="refuted")["reasons"] == [workflows.NOT_VERIFIED]


def test_the_guard_waits_for_a_review_and_refuses_a_send_back():
    assert _guard(review_verdict=None)["decision"] == workflows.GUARD_WAIT
    assert _guard(review_verdict="needs_work")["reasons"] == [
        workflows.REVIEW_NEEDS_WORK
    ]


def test_a_hold_reason_asks_a_person_whatever_the_review_says():
    decision = _guard(hold_reasons=["risk tier high: auth/login.py"])
    assert decision["decision"] == workflows.GUARD_PERSON
    assert decision["hold_reasons"] == ["risk tier high: auth/login.py"]
    no_review = _guard(has_review=False, review_verdict=None, hold_reasons=["level 1"])
    assert no_review["decision"] == workflows.GUARD_PERSON


def test_without_a_review_a_verified_run_closes_on_evidence():
    closing = _guard(has_review=False, review_verdict=None)
    assert closing == {
        "decision": "close",
        "reasons": [],
        "event": "closed_on_evidence",
    }
    assert _guard()["event"] == workflows.CLOSED_BY_REVIEW


# --- slice 5: reviews in sequence and the approve step ----------------------


def _reviewed(*reviews, approve=None):
    steps = [*MINIMAL]
    after = "v"
    for key, role in reviews:
        steps.append(_s(key, "review", (after,), role=role))
        after = key
    if approve is not None:
        steps.append(_s("a", "approve", (after,), **approve))
    return _work(*steps)


def test_a_second_review_is_another_roles():
    same = validate(_reviewed(("r1", "QA"), ("r2", "QA")), delivery_tests=False)
    assert _reasons(same) == ["review_role_duplicate"]
    assert same["refusals"][0]["step"] == "r2"
    two = _reviewed(("r1", "QA"), ("r2", "Architect"))
    assert validate(two, delivery_tests=False)["valid"]


def test_the_engine_runs_reviews_in_sequence_by_any_role():
    plan = workflow_plan.plan(_reviewed(("qa", "QA"), ("arch", "Architect")))
    assert plan["runs"] and plan["has_review"]
    assert plan["reviews"] == [
        {"key": "qa", "role": "QA", "group": 0},
        {"key": "arch", "role": "Architect", "group": 1},
    ]
    assert workflow_plan.plan(_reviewed(("sec", "Architect")))["runs"]


def _side(*steps):
    return _work(
        *MINIMAL,
        _s("r1", "review", ("v",)),
        _s("r2", "review", ("v",), role="Architect"),
        *steps,
    )


def test_the_engine_runs_reviews_side_by_side_joined_by_every_later_step():
    # Slice 7: reviews of one ready set are one group, run in parallel.
    plan = workflow_plan.plan(_side(_s("a", "approve", ("r1", "r2"))))
    assert plan["runs"], plan["refusals"]
    assert [(r["key"], r["group"]) for r in plan["reviews"]] == [("r1", 0), ("r2", 0)]
    then = _side(_s("r3", "review", ("r1", "r2"), role="Developer"))
    assert [r["group"] for r in workflow_plan.plan(then)["reviews"]] == [0, 0, 1]
    # A later step that waits for one branch only is no join.
    half = workflow_plan.plan(_side(_s("a", "approve", ("r1",))))
    assert ("engine_join", None, "a") in [
        (r["reason"], r["slice"], r["step"]) for r in half["refusals"]
    ]
    # Only reviews run side by side; one role twice is refused at save.
    beside = _work(*MINIMAL, _s("r1", "review", ("v",)), _s("a", "approve", ("v",)))
    beside = [(r["reason"], r["slice"]) for r in workflow_plan.plan(beside)["refusals"]]
    assert ("engine_order", None) in beside
    twice = _work(*MINIMAL, _s("r1", "review", ("v",)), _s("r2", "review", ("v",)))
    assert _reasons(validate(twice, delivery_tests=False)) == ["review_role_duplicate"]


@pytest.mark.parametrize(
    ("config", "when", "approver"),
    [
        ({}, "guard", sorted(workflows.APPROVE_RULES)),
        ({"approver": "person_only"}, "guard", "person_only"),
        ({"approver": ["accept_high_risk"]}, "guard", ["accept_high_risk"]),
        (
            {"when": "always", "approver": ["accept_delivery"]},
            "always",
            ["accept_delivery"],
        ),
    ],
)
def test_the_engine_runs_an_approve_step_that_only_narrows(config, when, approver):
    plan = workflow_plan.plan(_reviewed(("qa", "QA"), approve=config))
    assert plan["runs"]
    assert plan["approve"] == {"key": "a", "when": when, "approver": approver}
    assert workflow_plan.plan(_reviewed(("qa", "QA")))["approve"] is None


def test_an_approve_step_cannot_widen_the_policy():
    # I9: anything but person_only or a subset of the accept rules is refused.
    for value in (["accept_delivery", "merge_local"], [], "manager", ["x"]):
        result = validate(_reviewed(("qa", "QA"), approve={"approver": value}))
        assert _reasons(result) == ["config_invalid"], value
