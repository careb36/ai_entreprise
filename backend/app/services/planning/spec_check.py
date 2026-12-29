"""The deterministic check of a specification, and its numbering.

No model decides whether a specification is ready: this module does, the
same way every time. ``normalize`` gives the requirements, criteria and
quality attributes their ids in order (``REQ-1``, ``REQ-1.2``, ``NFR-1``)
and trims every text to its limit, so an id is never trusted from a draft.
``check`` lists what stops an approval (``blocking``) and what a person
should look at (``warning``): a requirement without a testable criterion,
a criterion with an empty step, a quality attribute without a number, a
question nobody answered, a word that promises without measuring.
"""

from __future__ import annotations

import re
from typing import Any

from services.planning import check_findings
from services.planning.check_findings import finding

MAX_REQUIREMENTS = 60
MAX_CRITERIA = 10
MAX_QUALITY = 20
MAX_CONSTRAINTS = 20
MAX_QUESTIONS = 20
TEXT_LIMIT = 1000
TITLE_LIMIT = 200
MIN_DESCRIPTION_CHARS = 20

# Words that promise a property without saying how it is measured. A text
# that also carries a number is left alone: "under 200 ms" is not vague.
VAGUE_WORDS = (
    "fast",
    "quick",
    "quickly",
    "easy",
    "easily",
    "simple",
    "intuitive",
    "user-friendly",
    "user friendly",
    "robust",
    "scalable",
    "efficient",
    "performant",
    "responsive",
    "seamless",
    "flexible",
    "reliable",
    "etc",
    "and so on",
    "tbd",
    "rápido",
    "rápida",
    "fácil",
    "simple",
    "intuitivo",
    "intuitiva",
    "amigable",
    "robusto",
    "robusta",
    "escalable",
    "eficiente",
    "flexible",
    "confiable",
    "etcétera",
)
_VAGUE = re.compile(
    r"(?<![\w-])("
    + "|".join(re.escape(w) for w in dict.fromkeys(VAGUE_WORDS))
    + r")(?![\w-])",
    re.IGNORECASE,
)
_DIGIT = re.compile(r"\d")


def _text(value: Any, limit: int = TEXT_LIMIT) -> str:
    return " ".join(str(value if value is not None else "").split())[:limit]


def _items(value: Any, limit: int) -> list[Any]:
    return list(value)[:limit] if isinstance(value, list | tuple) else []


def normalize(spec: dict[str, Any]) -> dict[str, Any]:
    """The specification's content with ids assigned in order and texts trimmed.

    Takes and returns plain dicts (``title``, ``summary``, ``requirements``,
    ``quality``, ``constraints``, ``questions``); what a draft or a form
    carried as ids is discarded. An answered question keeps its answer.
    """
    requirements = []
    for number, raw in enumerate(_items(spec.get("requirements"), MAX_REQUIREMENTS), 1):
        if not isinstance(raw, dict):
            continue
        rid = f"REQ-{number}"
        criteria = []
        for sub, c in enumerate(_items(raw.get("criteria"), MAX_CRITERIA), 1):
            if not isinstance(c, dict):
                continue
            criteria.append(
                {
                    "id": f"{rid}.{sub}",
                    "given": _text(c.get("given")),
                    "when": _text(c.get("when")),
                    "then": _text(c.get("then")),
                }
            )
        requirements.append(
            {
                "id": rid,
                "title": _text(raw.get("title"), TITLE_LIMIT),
                "description": _text(raw.get("description")),
                "criteria": criteria,
            }
        )
    quality = [
        {
            "id": f"NFR-{number}",
            "attribute": _text(q.get("attribute"), TITLE_LIMIT),
            "target": _text(q.get("target")),
        }
        for number, q in enumerate(_items(spec.get("quality"), MAX_QUALITY), 1)
        if isinstance(q, dict)
    ]
    constraints = [
        _text(c) for c in _items(spec.get("constraints"), MAX_CONSTRAINTS) if _text(c)
    ]
    questions = []
    for q in _items(spec.get("questions"), MAX_QUESTIONS):
        if isinstance(q, dict):
            question, answer = _text(q.get("question")), _text(q.get("answer"))
        else:
            question, answer = _text(q), ""
        if question:
            questions.append({"question": question, "answer": answer or None})
    return {
        "title": _text(spec.get("title"), TITLE_LIMIT),
        "summary": _text(spec.get("summary"), 4000),
        "requirements": requirements,
        "quality": quality,
        "constraints": constraints,
        "questions": questions,
    }


def criterion_ids(spec: dict[str, Any]) -> list[str]:
    """Every criterion id of *spec*, in order."""
    return [
        c["id"]
        for r in spec.get("requirements") or []
        for c in r.get("criteria") or []
        if isinstance(c, dict) and c.get("id")
    ]


def _vague(text: str) -> str | None:
    if _DIGIT.search(text):
        return None
    match = _VAGUE.search(text)
    return match.group(1) if match else None


def check(spec: dict[str, Any]) -> dict[str, Any]:
    """What keeps a normalized specification from approval, and what to look at.

    Returns ``{ok, blocking, warnings, findings}``; ``ok`` is true when
    nothing blocks. Each finding names where it is (``REQ-2.1``, ``NFR-1``,
    ``Q3``, or ``spec``), a stable ``code`` and a message, with the code the
    page words it by (``check_findings``).
    """
    findings: list[dict[str, Any]] = []
    requirements = spec.get("requirements") or []
    if not spec.get("title"):
        findings.append(finding("specification.no_title", "spec"))
    if not requirements:
        findings.append(finding("specification.no_requirements", "spec"))
    for r in requirements:
        rid = r.get("id", "REQ-?")
        if not r.get("title"):
            findings.append(finding("specification.empty_title", rid))
        description = r.get("description") or ""
        if len(description) < MIN_DESCRIPTION_CHARS:
            findings.append(
                finding(
                    "specification.short_description",
                    rid,
                    minimum=MIN_DESCRIPTION_CHARS,
                )
            )
        if word := _vague(f"{r.get('title', '')} {description}"):
            findings.append(finding("specification.vague_requirement", rid, word=word))
        criteria = r.get("criteria") or []
        if not criteria:
            findings.append(finding("specification.no_criteria", rid))
        for c in criteria:
            cid = c.get("id", f"{rid}.?")
            empty = [step for step in ("given", "when", "then") if not c.get(step)]
            if empty:
                steps = [check_findings.step(name) for name in empty]
                findings.append(finding("specification.empty_step", cid, steps=steps))
            elif word := _vague(
                " ".join(c.get(step, "") for step in ("given", "when", "then"))
            ):
                findings.append(
                    finding("specification.vague_criterion", cid, word=word)
                )
    quality = spec.get("quality") or []
    if not quality:
        findings.append(finding("specification.no_quality", "spec"))
    for q in quality:
        qid = q.get("id", "NFR-?")
        if not q.get("attribute"):
            findings.append(finding("specification.empty_attribute", qid))
        if not _DIGIT.search(q.get("target") or ""):
            findings.append(finding("specification.no_number", qid))
    for index, q in enumerate(spec.get("questions") or [], 1):
        if not q.get("answer"):
            findings.append(
                finding(
                    "specification.open_question",
                    f"Q{index}",
                    quote=q.get("question", ""),
                )
            )
    # The factory's standards expect a word on security, performance,
    # reliability and accessibility (STD-PO-1); a warning, never a block.
    from services.evidence import standards

    findings += [
        finding(
            "specification.quality_area_missing",
            "spec",
            area=check_findings.area(area),
        )
        for area in standards.missing_quality_areas(spec)
    ]
    return check_findings.summary(findings)


def as_prompt(spec: dict[str, Any], criteria_ids: set[str] | None = None) -> str:
    """The specification as a prompt section; with *criteria_ids*, only those criteria.

    A requirement is included when at least one of its criteria is; the
    quality attributes and constraints hold for every task and are always
    included.
    """
    lines: list[str] = []
    for r in spec.get("requirements") or []:
        criteria = [
            c
            for c in r.get("criteria") or []
            if criteria_ids is None or c.get("id") in criteria_ids
        ]
        if not criteria:
            continue
        lines.append(f"### {r.get('id')}: {r.get('title')}")
        if r.get("description"):
            lines.append(r["description"])
        lines += [
            f"- {c['id']}: given {c.get('given')}, when {c.get('when')}, then {c.get('then')}"
            for c in criteria
        ]
        lines.append("")
    quality = spec.get("quality") or []
    if quality:
        lines.append("### Quality attributes (every task)")
        lines += [
            f"- {q['id']}: {q.get('attribute')} — {q.get('target')}" for q in quality
        ]
        lines.append("")
    constraints = spec.get("constraints") or []
    if constraints:
        lines.append("### Constraints (every task)")
        lines += [f"- {c}" for c in constraints]
    return "\n".join(lines).strip()
