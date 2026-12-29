"""Agents write to the person in the company's language (Company.doc_language).

The prompts ask for the person's prose in that language and keep in English
what a program reads (``services/contracts/language.py``); the fixed Glassroom
messages carry a key the live view translates, and every key the backend
sends has its text in both ``en.json`` and ``es.json``. So does every code of the
platform's stored texts (``services/contracts/text_codes.py``) and every code of
a refused request (``services/contracts/refusals.py``).
"""

from __future__ import annotations

import ast
import json
import re
import string
from functools import cache
from pathlib import Path
from uuid import uuid4

import pytest
import refusal_cases
import refusal_sites
from exception_handlers import register_exception_handlers
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from models import BacklogItem, Company, Sprint
from models.integration import SprintIntegration
from pydantic import BaseModel, Field, field_validator
from services.contracts import (
    language,
    refusals,
    run_window,
    text_codes,
    tool_demand,
    verdict_gaps,
)
from services.integrations import chat_connections, webhooks
from services.learning import retrospective
from services.loop import branch_overlap, sod_requesters
from services.loop.worker import delivery_comment, review_prompt
from services.models import provider_connections
from services.platform import emergency_changes
from services.release import integration_events, integration_publish
from services.tasks import task_events
from services.tools import mcp_policy

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "backend/app/services/loop"
KEY = re.compile(r'"glassroom\.events\.([a-z_]+)"|"(gate_rework|gate_blocked)"')


def _setup(session, doc_language):
    company = Company(company_name=f"Lang {uuid4().hex[:6]}", doc_language=doc_language)
    session.add(company)
    session.commit()
    sprint = Sprint(company_id=company.id, sprint_name="S", status="active")
    session.add(sprint)
    session.commit()
    item = BacklogItem(sprint_id=sprint.id, title="Add the card", status="in_review")
    session.add(item)
    session.commit()
    return sprint, item


def test_the_note_asks_for_spanish_prose_and_keeps_the_markers():
    note = language.person_note("es")
    assert "Spanish" in note
    for kept in ("APPROVED:", "NEEDS WORK:", "code", "commit messages"):
        assert kept in note
    # English is the prompts' own language; unknown values fall back to it.
    assert language.person_note("en") == language.person_note(None) == ""
    assert language.person_note("xx") == ""
    assert language.code(" ES ") == "es"


def test_qa_is_asked_in_the_company_language(sqlite_session):
    reviewer = {"name": "QA", "role": "QA"}
    sprint, item = _setup(sqlite_session, "es")
    prompt = review_prompt.build(sqlite_session, item, sprint, reviewer, "Done.", 0)
    assert prompt.endswith(language.person_note("es"))
    assert "start with 'APPROVED:'" in prompt

    sprint, item = _setup(sqlite_session, "en")
    prompt = review_prompt.build(sqlite_session, item, sprint, reviewer, "Done.", 0)
    assert "LANGUAGE:" not in prompt


def test_every_glassroom_key_the_backend_sends_has_both_texts():
    sent = set()
    for path in WORKER.rglob("*.py"):
        for named, gate in KEY.findall(path.read_text()):
            sent.add(named or gate)
    assert {"recovered", "approved", "gate_rework", "awaiting_person"} <= sent
    for locale in ("en", "es"):
        events = json.loads((ROOT / f"frontend/src/i18n/{locale}.json").read_text())[
            "glassroom"
        ]["events"]
        assert sent <= set(events), (locale, sent - set(events))


# --- The platform's stored texts (contracts/text_codes) -------------------------

APP = ROOT / "backend/app"
# Built from a name the evidence gives, never written out where they are said.
FAMILIES = (
    "problem.",
    "risk.",
    "verdict.",
    "field.",
    "note.",
    "tier.",
    "observed.finding_",
    "integration.",
    "overlap.",
    "specification.",
    "architecture.",
)


@cache
def _words(locale: str) -> dict:
    return json.loads((ROOT / f"frontend/src/i18n/{locale}.json").read_text())[
        "serverText"
    ]


def _texts(locale: str, code: str) -> dict[str, str]:
    """The texts of *code*: one, or one per plural form its number takes."""
    family, name = code.split(".")
    words = _words(locale).get(family, {})
    forms = ("_one", "_other") if "count" in text_codes.CODES[code] else ("",)
    return {form: words.get(name + form, "") for form in forms}


def test_every_code_has_its_words_in_both_languages_with_all_its_parameters():
    for locale in ("en", "es"):
        for code, params in text_codes.CODES.items():
            for form, text in _texts(locale, code).items():
                assert text, f"{locale}.json has no serverText.{code}{form}"
                said = set(re.findall(r"{{(\w+)}}", text))
                # The singular may say "this task" instead of its number.
                assert said - {"count"} == set(params) - {"count"}, (locale, code, form)


def test_the_page_words_no_code_the_server_does_not_have():
    known = {
        code + form
        for code, params in text_codes.CODES.items()
        for form in (("_one", "_other") if "count" in params else ("",))
    }
    for locale in ("en", "es"):
        worded = {
            f"{family}.{name}"
            for family, names in _words(locale).items()
            for name in names
        }
        assert worded == known, locale


def _said() -> list[tuple[str, str, ast.Call]]:
    """Every ``text_codes.say`` and ``quoting`` of the backend: where, which code, the call."""
    found = []
    for path in APP.rglob("*.py"):
        if path.name == "text_codes.py" or "text_codes" not in path.read_text():
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("say", "quoting")
                and getattr(node.func.value, "id", "") == "text_codes"
            ):
                named = node.args[0]
                options = (
                    [named.body, named.orelse]
                    if isinstance(named, ast.IfExp)
                    else [named]
                )
                for option in options:
                    if isinstance(option, ast.Constant):
                        found.append((path.name, option.value, node))
    return found


def test_every_text_is_said_with_a_known_code_and_exactly_its_parameters():
    said = _said()
    assert len(said) > 50
    for where, code, call in said:
        assert code in text_codes.CODES, (where, code)
        given = {k.arg for k in call.keywords} - {"quote"}
        if None not in given:  # ``**values``: read when it runs, below.
            assert given == set(text_codes.CODES[code]), (where, code)
    unsaid = (
        set(text_codes.CODES)
        - {code for _, code, _ in said}
        - {c for c in text_codes.CODES if c.startswith(FAMILIES)}
        # ``text_codes.paused`` and ``retries``.
        - {"sprint.paused", "worker.model_retry", "worker.tool_text_retry"}
        - {"delivery.without_git_undo", "delivery.without_git_no_undo"}
    )
    assert not unsaid


def test_what_a_text_quotes_is_kept_as_written_and_apart():
    hold = text_codes.say(
        "hold.high_risk",
        "High risk (authentication: src/auth.py)",
        reasons=[text_codes.risk_reason("authentication: src/auth.py"), "a claim"],
    )
    assert hold == "High risk (authentication: src/auth.py)"
    assert text_codes.fields(hold) == {
        "message_key": "serverText.hold.high_risk",
        "message_params": {
            "reasons": [
                {
                    "text": "authentication: src/auth.py",
                    "message_key": "serverText.risk.authentication",
                    "message_params": {},
                    "message_quote": "src/auth.py",
                },
                "a claim",
            ]
        },
    }
    # A sentence with no code, or one cut or wrapped after it was said, has none.
    assert text_codes.fields("anything") == text_codes.fields(f"{hold}.") == {}
    assert text_codes.risk_reason("something else: x") == "something else: x"


def test_a_text_said_with_values_known_when_it_runs_has_its_code_s_parameters():
    entry = {"branch": "fabrique/task-3", "source": "a" * 40, "commit": "b" * 40}
    rules = [{"method": "union"}]
    texts = [
        branch_overlap.update_text({**entry, **more})
        for more in (
            {"state": "merged"},
            {"state": "resolved", "resolved": rules},
            {"state": "resolved", "resolved": [{"method": "devops"}]},
            {"state": "conflict", "files": ["a.py"]},
            {"state": "conflict", "files": ["a.py"], "resolution": {"status": "held"}},
        )
    ]
    texts += [
        branch_overlap.text_for(4, 3, "fabrique/task-3", ["a.py"], delivered)
        for delivered in (True, False)
    ]
    evidence = {"git_workflow_skipped": "not a repository", "delivery_queued": True}
    comment = delivery_comment._delivery_comment(
        [{"path": "a.py"}], evidence, (7, "unverifiable")
    )
    texts += [comment, delivery_comment.from_queue(comment), *comment.params["notes"]]
    row = SprintIntegration(
        id=2, sprint_id=1, company_id=1, branch="fabrique/sprint-1", status="conflict"
    )
    for state in integration_events._SAID:
        task = {"state": state, "branch": "fabrique/task-3", "merge_commit": "c" * 40}
        texts.append(integration_events.text_for(row, task))
    for text in texts:
        assert set(text.params) == set(text_codes.CODES[text.code]), text.code
    said = {text.code for text in texts}
    assert {
        c for c in text_codes.CODES if c.startswith(("overlap.", "integration."))
    } <= said


def test_the_retrospective_says_each_line_with_its_code():
    comments = [
        {"author": "QA", "text": "NEEDS WORK: no tests"},
        {
            "author": "Verifier",
            "text": "Tests failed after 2 rework(s): " + "E" * 300,
            "message_key": "serverText.gate.delivery_blocked",
            "message_params": {"count": 2, "problem": "tests failed"},
            "message_quote": "E" * 300,
        },
    ]
    item = BacklogItem(title="Login", sprint_id=1)
    metrics = {
        "sprint_id": 4,
        "done_tasks": 1,
        "total_tasks": 2,
        "completion_rate": 50,
        "blocked_tasks": 1,
        "blocked_reasons": [
            retrospective._blocked_task(item, comments, comments[1]["text"]),
            "an older one, with no code",
        ],
        "standard_findings": {"deliveries": 2, "findings": 1, "per_delivery": 0.5},
        "tool_demand": tool_demand.count([]),
        "board_notes": {"total": 3, "marked_wrong": 1},
        "promotable_notes": [
            {"id": 7, "kind": kind, "text": "t" * 300, "author_role": "Developer"}
            for kind in retrospective.PROMOTABLE_KINDS
        ],
    }
    said = retrospective.said(metrics)
    lines = said.params["lines"]
    # The code never changes the text: it is the sentence and its lines.
    assert said == "\n".join(["Sprint 4 retrospective:", *lines])
    assert retrospective.summary(metrics) == said
    assert type(retrospective.summary(metrics)) is str
    for line in lines:
        if isinstance(line, text_codes.CodedText):
            assert set(line.params) == set(text_codes.CODES[line.code]), line.code
    reasons = [text for text in lines if text.startswith("  • ")][:2]
    assert reasons[0] == f"  • Login: {comments[1]['text'][:120]}"
    why = reasons[0].params["reason"]
    assert why["message_key"] == comments[1]["message_key"]
    assert why["message_quote"] == "E" * 119 + "…"
    assert not isinstance(reasons[1], text_codes.CodedText)
    kinds = {
        text.params["kind"].code
        for text in lines
        if getattr(text, "code", "") == "retro.note"
    }
    assert kinds == {c for c in text_codes.CODES if c.startswith("note.")}
    # Every line is stored, however many there are.
    metrics["blocked_reasons"] = [f"Task {n}: blocked" for n in range(40)]
    said = retrospective.said(metrics)
    stored = text_codes.fields(said)["message_params"]["lines"]
    assert len(stored) == len(said.params["lines"]) > 40 and "…" not in stored


def test_a_cut_quote_list_or_value_says_it_was_cut():
    long = text_codes.say(
        "person.edited",
        "x",
        quote="q" * 5000,
        fields=["f" * 400] + ["title"] * 30,
    )
    stored = text_codes.fields(long)
    assert text_codes.QUOTE_LIMIT == task_events.TEXT_LIMIT
    assert len(stored["message_quote"]) == task_events.TEXT_LIMIT
    assert stored["message_quote"].endswith("q…")
    fields = stored["message_params"]["fields"]
    assert fields[0].endswith("f…") and fields[-1] == "…" and len(fields) == 21
    # What fits has no mark, and a person's words are kept whole.
    short = text_codes.say("person.edited", "x", quote="q" * 4000, fields=["title"])
    assert text_codes.fields(short)["message_quote"] == "q" * 4000
    assert text_codes.fields(long, None)["message_quote"] == "q" * 5000


def test_a_person_s_quoted_reason_is_stored_whole(sqlite_session):
    _, item = _setup(sqlite_session, "es")
    text = text_codes.say("person.sent_back", "x" * 5000, quote="r" * 5000)
    for actor, kept in (("person", 5000), ("system", task_events.TEXT_LIMIT)):
        event = task_events.record(sqlite_session, item, "note", actor, text=text)
        assert len(event.payload["text"]) == len(event.payload["message_quote"]) == kept


def test_every_gap_of_a_verdict_has_words_in_both_languages():
    for locale in ("en", "es"):
        evidence = json.loads((ROOT / f"frontend/src/i18n/{locale}.json").read_text())[
            "evidence"
        ]
        assert set(verdict_gaps.CODES) == set(evidence["gap"]), locale


# --- Why the API refused a request (contracts/refusals) -------------------------

BASELINE = ROOT / "backend/tests/uncoded_refusals.json"


def test_a_new_refusal_is_said_with_a_code():
    """The refusals said with a bare text may only shrink, file by file. Say a
    new one with ``refusals.say``; when a count falls, lower it in the baseline."""
    assert refusal_sites.uncoded() == json.loads(BASELINE.read_text())["files"]


def _refusal_words(locale: str) -> dict[str, str]:
    return json.loads((ROOT / f"frontend/src/i18n/{locale}.json").read_text())[
        "apiErrors"
    ]["refusal"]


def test_every_refusal_has_its_words_in_both_languages_with_its_parameters():
    params = {code: refusals.placeholders(code) for code in refusals.REFUSALS}
    assert not set(params) & set(refusals.STRUCTURED)
    params |= {code: set(names) for code, names in refusals.STRUCTURED.items()}
    for locale in ("en", "es"):
        words = _refusal_words(locale)
        assert set(words) == set(params), locale
        for code, text in words.items():
            assert set(re.findall(r"{{(\w+)}}", text)) == params[code], (locale, code)


# Said with a code known only when it runs.
PARTS = ("why_", "kind_", "held_", "binding_kind_", "binding_qa_kind_")


def test_a_refusal_s_code_says_no_more_than_its_sentence():
    # One code, one sentence: two cases that read alike cannot be told apart.
    assert len(set(refusals.REFUSALS.values())) == len(refusals.REFUSALS)
    said: dict[str, int] = {}
    for where, tree in refusal_sites.trees().items():
        for call in ast.walk(tree):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "say"
                and getattr(call.func.value, "id", "") in ("refusals", "refusals_table")
                and isinstance(call.args[0], ast.Constant)
            ):
                code = call.args[0].value
                assert code in refusals.REFUSALS, (where, code)
                given = {k.arg for k in call.keywords}
                assert given == refusals.placeholders(code), (where, code)
                said[code] = said.get(code, 0) + 1
    by_name = set(integration_publish.REFUSALS.values()) | {"integration_unpublishable"}
    # Found from the words a record stores (``refusals.known``).
    by_name |= {
        "did_" + why.replace(" ", "_")
        for why in (
            sod_requesters.STARTED,
            sod_requesters.SENT_INTAKE,
            sod_requesters.DRAFTED_SPEC,
            sod_requesters.DRAFTED_ARCH,
            emergency_changes.DECLARER,
        )
    } | {c for c in refusals.REFUSALS if c.startswith(PARTS)}
    assert set(refusals.REFUSALS) == set(said) | by_name


class _Body(BaseModel):
    name: str = Field(max_length=5)
    text: str = ""

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if value == " ":
            raise ValueError(refusals.say("body_blank"))
        return value


def _answer(raises: Exception) -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/")
    def refuse():
        raise raises

    @app.post("/")
    def take(body: _Body):
        return body

    return TestClient(app)


def test_a_coded_refusal_keeps_its_text_and_adds_its_code():
    detail = refusals.say("role_required", role="Manager")
    answer = _answer(HTTPException(403, detail, headers={"X-Why": "role"})).get("/")
    assert answer.status_code == 403
    assert answer.headers["x-why"] == "role"
    assert answer.json() == {
        "detail": "Requires Manager role",
        "code": "role_required",
        "params": {"role": "Manager"},
    }
    # A text with no code, and an object, are answered as they always were.
    for plain in ("boom", {"code": "x", "message": "y"}):
        assert _answer(HTTPException(409, plain)).get("/").json() == {"detail": plain}


def test_a_refusal_inside_another_keeps_its_own_code():
    """A sentence built from others is worded whole, and its text is unchanged."""
    url = refusals.say("url_scheme", field="url", schemes=("https", "http"))
    assert url == "url: must be an https or http URL"
    whole = refusals.say("mcp_server_problem", server="docs", problem=url)
    assert whole == "docs: url: must be an https or http URL"
    problem = {
        "detail": str(url),
        "code": "url_scheme",
        "params": {"field": "url", "schemes": ["https", "http"]},
    }
    assert refusals.beside(whole)["params"] == {"server": "docs", "problem": problem}
    # A stored text finds its code; one the table does not have stays a text.
    assert refusals.known("did", "started the sprint").code == "did_started_the_sprint"
    assert refusals.known("did", "did something else") == "did something else"


def test_an_object_detail_says_its_code_and_keeps_the_fields_the_page_reads():
    said = refusals.say("revision_in_draft")
    assert refusals.body(said, architecture_id=4) == {
        "code": "revision_in_draft",
        "message": "A revision is already in draft.",
        "architecture_id": 4,
    }
    assert refusals.body("no code", rows=[1]) == {"message": "no code", "rows": [1]}


def test_a_refusal_about_an_address_or_a_credential_never_carries_it():
    """The value goes in no parameter: the field and the rule are enough."""
    marker = "kept-out-of-the-answer"
    url = f"https://someone:{marker}@example.com/{marker}"
    refused = []
    for check, error in (
        (lambda: webhooks.check_url(url), webhooks.InvalidWebhook),
        (lambda: webhooks.check_url(f"ftp://{marker}"), webhooks.InvalidWebhook),
        (lambda: mcp_policy.check_url(url), mcp_policy.McpPolicyError),
        (
            lambda: provider_connections.normalize_base_url("x", url),
            provider_connections.ProviderConfigError,
        ),
        (
            lambda: provider_connections.normalize_headers({"X-Key": f"{marker}\n"}),
            provider_connections.ProviderConfigError,
        ),
        (
            lambda: chat_connections.check_teams_url(f"https://x.test/{marker}"),
            chat_connections.InvalidConnection,
        ),
    ):
        with pytest.raises(error) as caught:
            check()
        refused.append(refusals.beside(refusals.of(caught.value)))
    assert all(answer["code"] for answer in refused)
    assert marker not in json.dumps(refused)


@pytest.mark.parametrize(
    ("sent", "quoted"),
    [
        ({"a": 1}, "{'a': 1}"),
        ([1, 2], "[1, 2]"),
        (["x"], "['x']"),
        ("soon", "'soon'"),
        (None, "None"),
        (True, "True"),
        (7, "7"),
        (float("nan"), "nan"),
        (float("inf"), "inf"),
        ("\ud800", "'\\ud800'"),
    ],
)
def test_a_value_a_caller_sent_is_quoted_as_it_came_and_the_answer_goes_out(
    sent, quoted
):
    window = {"timezone": "UTC", "preset": "provider_off_peak:deepseek"}
    with pytest.raises(run_window.InvalidWindow) as caught:
        run_window.validate({**window, "holidays": {"dates": [sent]}})
    detail = refusals.of(caught.value)
    answer = _answer(HTTPException(422, detail)).get("/")
    assert answer.status_code == 422
    assert answer.json()["detail"] == f"not an ISO 8601 date: {quoted}"
    assert answer.json()["code"] == "window_date"


def test_a_refusal_says_what_it_said_before_it_had_a_code_and_can_be_served():
    """The texts are main's, from before the codes; each answer fits in JSON."""
    recorded = json.loads((ROOT / "backend/tests/refusal_texts.json").read_text())
    assert refusal_cases.texts() == recorded["texts"]
    for name, _, found in refusal_cases.answers():
        for one in found:
            said = one
            if isinstance(one, Exception):
                said = refusals.body(refusals.of(one))
            else:
                assert one["code"] in refusals.REFUSALS, (name, one)
            json.dumps(said.get("params", said), allow_nan=False)


def test_only_the_platform_s_own_lists_are_joined():
    """``JOINED_BY`` names a sentence's list; the same name is no caller's value."""
    quoted = {
        name
        for text in refusals.REFUSALS.values()
        for _, name, _, conversion in string.Formatter().parse(text)
        if conversion
    }
    assert not quoted & set(refusals.JOINED_BY)
    path = refusals.say("stack_folder_invalid", folder=["a", "b"])
    assert path == "not a folder of the repository: ['a', 'b']"
    assert refusals.beside(path)["params"] == {"folder": "['a', 'b']"}


def test_a_refusal_raised_in_a_service_keeps_its_code():
    said = refusals.say("relation_self")
    assert refusals.of(ValueError(said)) is said
    assert refusals.beside(refusals.of(ValueError("other"))) == {}
    # A value of another type is served as text, never as an object.
    detail = refusals.say("daemon_no_answer", reason=TimeoutError("30 s"))
    assert refusals.beside(detail)["params"] == {"reason": "30 s"}
    # What a refusal quotes is served as whole as its sentence shows it.
    long = refusals.say("daemon_no_answer", reason="r" * 5000)
    assert refusals.beside(long)["params"] == {"reason": "r" * 5000}
    assert long.endswith("r" * 5000)


def test_a_422_says_the_limit_and_the_code_but_never_the_value():
    client = _answer(HTTPException(400))
    sent = "a value that is too long"
    long, blank = client.post("/", json={"name": sent, "text": " "}).json()["detail"]
    assert long["params"] == {"max_length": 5}
    assert (blank["code"], blank["params"]) == ("body_blank", {})
    assert blank["msg"] == f"Value error, {refusals.say('body_blank')}"
    assert sent not in json.dumps([long, blank])
