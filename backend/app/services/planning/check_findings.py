"""What the checks of a specification and of an architecture say, in one table.

``spec_check`` and ``arch_check`` decide *whether* something is wrong and where;
this module holds what each finding is: its severity, its ``code`` (the one the
API has always served, which several sentences may share) and its English
sentence. The sentence is said with ``contracts/text_codes``, so a finding also
carries ``message_key`` and ``message_params`` and the page words it in the
person's language (``serverText.specification`` and ``serverText.architecture``
in ``frontend/src/i18n``). What a person or a model wrote (a question, a name, a
vague word) is a parameter or a quote: shown as written.

A finding is computed at each read and never stored. Its ``message`` stays the
English sentence for every reader that is not the page: an API client, the
Manager agent's inbox.
"""

from __future__ import annotations

from typing import Any

from services.contracts import text_codes

BLOCKING = "blocking"
WARNING = "warning"

# The text's code: severity, the finding's code, the sentence. A sentence that
# ends in what it quotes (``open_question``) is said with ``quote``.
RULES: dict[str, tuple[str, str, str]] = {
    "specification.no_title": (
        BLOCKING,
        "no_title",
        "The specification has no title.",
    ),
    "specification.no_requirements": (
        BLOCKING,
        "no_requirements",
        "The specification lists no requirement.",
    ),
    "specification.empty_title": (
        BLOCKING,
        "empty_title",
        "The requirement has no title.",
    ),
    "specification.short_description": (
        WARNING,
        "short_description",
        "The description has under {minimum} characters; say what is expected and why.",
    ),
    "specification.vague_requirement": (
        WARNING,
        "vague",
        '"{word}" promises without a number: say how it is measured.',
    ),
    "specification.no_criteria": (
        BLOCKING,
        "no_criteria",
        "The requirement has no acceptance criterion; add at least one given / when / then.",
    ),
    "specification.empty_step": (
        BLOCKING,
        "empty_step",
        "The criterion leaves {steps} empty.",
    ),
    "specification.vague_criterion": (
        WARNING,
        "vague",
        '"{word}" cannot be tested as written: say what is observed.',
    ),
    "specification.no_quality": (
        WARNING,
        "no_quality",
        "No quality attribute (performance, availability, security…) with a number to measure it by.",
    ),
    "specification.empty_attribute": (
        BLOCKING,
        "empty_attribute",
        "The quality attribute has no name.",
    ),
    "specification.no_number": (
        BLOCKING,
        "no_number",
        "The target carries no number; a quality attribute without one cannot be measured.",
    ),
    "specification.open_question": (BLOCKING, "open_question", "Unanswered: "),
    "specification.quality_area_missing": (
        WARNING,
        "quality_area_missing",
        "No quality attribute says what is expected of {area}.",
    ),
    "architecture.no_title": (BLOCKING, "no_title", "The architecture has no title."),
    "architecture.no_overview": (
        WARNING,
        "no_overview",
        "Say in a few sentences how the system is put together.",
    ),
    "architecture.no_modules": (
        BLOCKING,
        "no_modules",
        "The architecture names no module.",
    ),
    "architecture.module_no_name": (
        BLOCKING,
        "empty_name",
        "The module has no name.",
    ),
    "architecture.no_responsibility": (
        BLOCKING,
        "no_responsibility",
        "The module says nothing about what it is responsible for.",
    ),
    "architecture.no_path": (
        WARNING,
        "no_path",
        "The module has no place in the repository; name its folder or file.",
    ),
    "architecture.depends_on_unknown": (
        BLOCKING,
        "unknown_module",
        'It depends on "{module}", which is no module here.',
    ),
    "architecture.covers_unknown": (
        BLOCKING,
        "unknown_requirement",
        'It covers "{requirement}", which is not in the specification.',
    ),
    "architecture.covers_unknown_earlier": (
        BLOCKING,
        "unknown_requirement",
        'It covers "{requirement}", which is not in specification {specification}.',
    ),
    "architecture.dependency_cycle": (
        BLOCKING,
        "dependency_cycle",
        "The dependencies run in a circle: {cycle}.",
    ),
    "architecture.uncovered": (
        WARNING,
        "uncovered_requirement",
        "No module covers this requirement.",
    ),
    "architecture.uncovered_earlier": (
        WARNING,
        "uncovered_requirement",
        "No module covers this requirement of specification {specification}.",
    ),
    "architecture.interface_no_name": (
        BLOCKING,
        "empty_name",
        "The interface has no name.",
    ),
    "architecture.belongs_to_unknown": (
        BLOCKING,
        "unknown_module",
        'It belongs to "{module}", which is no module here.',
    ),
    "architecture.consumed_by_unknown": (
        BLOCKING,
        "unknown_module",
        '"{module}" consumes it, but is no module here.',
    ),
    "architecture.no_contract": (
        WARNING,
        "no_contract",
        "The interface has no contract: write the signature, the schema or the routes.",
    ),
    "architecture.no_decisions": (
        WARNING,
        "no_decisions",
        "No decision is recorded; the ones a task would otherwise take alone belong here.",
    ),
    "architecture.decision_no_title": (
        BLOCKING,
        "empty_title",
        "The decision has no title.",
    ),
    "architecture.no_decision": (
        BLOCKING,
        "no_decision",
        "The decision says what was considered but not what was decided.",
    ),
    "architecture.open_question": (BLOCKING, "open_question", "Unanswered: "),
}


def step(name: str) -> str:
    """A criterion's step (``given``, ``when``, ``then``) with its code."""
    return text_codes.say(f"specification.step_{name}", name)


def area(name: str) -> str:
    """A quality area of the standards (``QUALITY_AREAS``) with its code."""
    return text_codes.say(f"specification.area_{name}", name)


def finding(
    rule: str, where: str, *, quote: str | None = None, **params: Any
) -> dict[str, Any]:
    """The finding *rule* names, about *where* (``REQ-2.1``, ``MOD-1``, ``Q3``)."""
    severity, code, sentence = RULES[rule]
    shown = {
        name: ", ".join(value) if isinstance(value, list) else value
        for name, value in params.items()
    }
    said = text_codes.say(
        rule, sentence.format(**shown) + (quote or ""), quote=quote, **params
    )
    return {
        "severity": severity,
        "where": where,
        "code": code,
        "message": str(said),
        # Whole: every text of a document already has its limit.
        **text_codes.fields(said, None, whole=True),
    }


def summary(findings: list[dict[str, Any]]) -> dict[str, Any]:
    """What a check answers: ``ok`` when no finding blocks, and how many do."""
    blocking = sum(1 for f in findings if f["severity"] == BLOCKING)
    return {
        "ok": blocking == 0,
        "blocking": blocking,
        "warnings": len(findings) - blocking,
        "findings": findings,
    }
