"""Manager policy rules (services.management.manager_policy)."""

from services.management.manager_policy import Policy, _rule_holds


def test_accept_delivery_holds():
    facts = {
        "frozen": False,
        "human_led_hold": True,
        "verdict": "verified",
        "risk_tier": "low",
        "files": 3,
        "criteria": 2,
    }
    assert (
        _rule_holds("accept_delivery", facts, Policy(max_files=10, max_criteria=5))
        is None
    )


def test_accept_delivery_fails_on_unverified():
    facts = {
        "frozen": False,
        "human_led_hold": True,
        "verdict": "refuted",
        "risk_tier": "low",
        "files": 1,
        "criteria": 1,
    }
    assert _rule_holds("accept_delivery", facts, Policy()) is not None


def test_new_rules_present_in_catalogue():
    from services.management.manager_policy import RULE_DECISIONS, RULES

    for name in (
        "merge_local",
        "undo_delivery",
        "send_back_blocked",
        "carry_over",
        "answer_question",
        "publish",
        "resume_after_credit",
        "approve_specification",
        "approve_architecture",
        "accept_high_risk",
    ):
        assert name in RULES
        assert name in RULE_DECISIONS


def test_a_workflow_approve_step_names_only_rules_that_accept_a_delivery():
    """An ``approve`` step may narrow the policy to these, never widen it
    (``contracts/workflows.APPROVE_RULES``, docs/WORKFLOWS.md I9)."""
    from services.contracts.workflows import APPROVE_RULES
    from services.management.manager_policy import ALWAYS_ESCALATE, RULE_DECISIONS

    for name in APPROVE_RULES:
        assert RULE_DECISIONS[name][1] == "accept"
        assert name not in ALWAYS_ESCALATE
    accepting = {
        n for n, (_, decision) in RULE_DECISIONS.items() if decision == "accept"
    }
    assert accepting == set(APPROVE_RULES)
