"""What the checks of a specification and an architecture say, and its codes.

The words in both languages are held by ``test_agent_language.py``; here, that
the table and the codes are the same, that every rule is one a check applies,
and that a finding keeps its English and what a person wrote (issue #1043).
"""

import re
import string
from pathlib import Path

from services.contracts import text_codes
from services.planning import arch_check, check_findings, spec_check

PLANNING = Path(check_findings.__file__).parent
PARTS = ("specification.step_", "specification.area_")


def _codes() -> set[str]:
    return {
        c for c in text_codes.CODES if c.startswith(("specification.", "architecture."))
    }


def test_the_table_and_the_codes_are_the_same_with_the_same_parameters():
    assert {c for c in _codes() if not c.startswith(PARTS)} == set(check_findings.RULES)
    for rule, (severity, _, sentence) in check_findings.RULES.items():
        named = {name for _, name, _, _ in string.Formatter().parse(sentence) if name}
        assert named == set(text_codes.CODES[rule]), rule
        assert severity in ("blocking", "warning"), rule


def test_every_rule_is_applied_by_a_check_and_every_area_and_step_has_its_code():
    source = "".join(
        (PLANNING / name).read_text() for name in ("spec_check.py", "arch_check.py")
    )
    applied = set(re.findall(r'"((?:specification|architecture)\.\w+)"', source))
    assert applied == set(check_findings.RULES)
    # A specification with no quality attribute misses every area of the standards.
    areas = {
        f["message_params"]["area"]["message_key"].removeprefix("serverText.")
        for f in spec_check.check({})["findings"]
        if f["code"] == "quality_area_missing"
    }
    assert {c for c in _codes() if c.startswith(PARTS)} == {
        *areas,
        *(f"specification.step_{step}" for step in ("given", "when", "then")),
    }


def test_a_specification_finding_keeps_its_english_and_carries_its_code():
    question = "Who signs in? " + "x" * 900
    result = spec_check.check(
        {
            "title": "Board",
            "requirements": [
                {
                    "id": "REQ-1",
                    "title": "Sort",
                    "description": "Columns sort in a fast way for everyone.",
                    "criteria": [
                        {"id": "REQ-1.1", "given": "", "when": "", "then": "x"}
                    ],
                }
            ],
            "quality": [{"id": "NFR-1", "attribute": "speed", "target": "200 ms"}],
            "questions": [{"question": question, "answer": None}],
        }
    )
    found = {f["code"]: f for f in result["findings"]}
    assert found["vague"] == {
        "severity": "warning",
        "where": "REQ-1",
        "code": "vague",
        "message": '"fast" promises without a number: say how it is measured.',
        "message_key": "serverText.specification.vague_requirement",
        "message_params": {"word": "fast"},
    }
    assert found["empty_step"]["message"] == "The criterion leaves given, when empty."
    assert [
        s["message_key"] for s in found["empty_step"]["message_params"]["steps"]
    ] == [
        "serverText.specification.step_given",
        "serverText.specification.step_when",
    ]
    asked = found["open_question"]
    assert asked["message"] == f"Unanswered: {question}"
    assert (asked["message_params"], asked["message_quote"]) == ({}, question)
    assert (result["ok"], result["blocking"], result["warnings"]) == (False, 2, 4)


def test_an_architecture_finding_keeps_a_name_and_a_long_circle_whole():
    modules = [
        {"id": f"MOD-{n}", "name": "{x}", "responsibility": "r", "path": "p"}
        | {"depends_on": [f"MOD-{n % 40 + 1}"], "covers": []}
        for n in range(1, 41)
    ]
    modules[0]["depends_on"].append("{Ghost}")
    result = arch_check.check({"title": "x", "modules": modules}, [])
    found = {f["code"]: f for f in result["findings"]}
    assert found["unknown_module"]["message"] == (
        'It depends on "{Ghost}", which is no module here.'
    )
    assert found["unknown_module"]["message_params"] == {"module": "{Ghost}"}
    circle = found["dependency_cycle"]
    shown = circle["message_params"]["cycle"]
    assert shown.endswith("MOD-40 → MOD-1")
    assert circle["message"] == f"The dependencies run in a circle: {shown}."
