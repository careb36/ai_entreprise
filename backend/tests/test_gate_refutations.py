"""
The count of deliveries the gate before QA sent back, by problem (issue #549).

``orchestration_metrics`` is in platform and may not import the evidence, so
it parses the text the loop writes. These tests pin that parsing to what the
real loop writes for every problem ``delivery_gate`` names, keep the gate's
count apart from the reviewers' (``count_qa_rework_requests``), and read the
count back through ``GET /v1/analytics/gate_refutations``.
"""

import asyncio
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import worker_stages
from models.agent_run import AgentRun, Verification
from models.company import Company
from models.event import TaskEvent
from models.sprint import BacklogItem, Sprint
from services.contracts import sandbox_report, text_codes, tool_calls
from services.evidence import (
    delivery_gate,
    evidence_origin,
    observation_texts,
    test_counts,
    verification,
)
from services.loop import task_worker
from services.loop.worker import qa_review
from services.loop.worker import review as worker_review
from services.platform.orchestration_metrics import (
    GATE_UNCONFIRMED,
    count_gate_refutations,
    count_qa_rework_requests,
    gate_refutation_problem,
)
from services.tasks import task_events
from sqlmodel import Session, select

DELIVERABLE = "# Artifact: src/a.py\n\nprint('a')\n" + "word " * 120
INVENTED = "invented dependency or import"


class _FakeNATS:
    jetstream_enabled = False

    async def publish(self, subject, payload, msg_id=None):
        return None

    async def request(self, subject, payload, timeout=5.0):
        raise TimeoutError


@pytest.fixture()
def db(monkeypatch, sqlite_session):
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    return sqlite_session


def _company_and_sprint(session: Session) -> Sprint:
    company = Company(company_name=f"Gate count {uuid4().hex[:8]}", autonomy_level=2)
    session.add(company)
    session.commit()
    session.refresh(company)
    sprint = Sprint(company_id=company.id, sprint_name="S", scope_size="S")
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    return sprint


def _item_refuted_by(session: Session, check: str, outcome: str = "refuted") -> int:
    """A task in review whose latest delivery has *check* at *outcome*."""
    sprint = _company_and_sprint(session)
    item = BacklogItem(
        sprint_id=sprint.id,
        title=f"Write a {uuid4().hex[:8]}",
        status="in_review",
        assignee="Developer",
        comments=[{"author": "Dev", "text": DELIVERABLE, "created_at": ""}],
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    run = AgentRun(
        company_id=sprint.company_id,
        external_ref=f"task-{item.id}",
        producer=task_worker.TASK_WORKER_PRODUCER,
        claims={"files": ["src/a.py"]},
        artifact_digest="d",
        artifact_size=1,
        status=outcome,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    session.add(
        Verification(
            company_id=sprint.company_id,
            agent_run_id=run.id,
            verdict=outcome,
            checks=[
                {"name": check, "outcome": outcome, "observation": "observed — here"}
            ],
        )
    )
    session.commit()
    return item.id


def _gate_payloads(session: Session, item_id: int) -> list[dict]:
    session.expire_all()
    events = session.exec(
        select(TaskEvent)
        .where(TaskEvent.task_id == item_id, TaskEvent.actor == task_events.GATE)
        .order_by(TaskEvent.id)
    ).all()
    return [e.payload for e in events]


def _review(session: Session, monkeypatch, item_id: int) -> list[dict]:
    monkeypatch.setattr(qa_review, "_call_llm_for_review", lambda *a, **k: None)
    asyncio.run(worker_review._review_cycle(_FakeNATS()))
    return _gate_payloads(session, item_id)


# ---------------------------------------------------------------------------
# The format, pinned to what the loop writes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("check, problem", sorted(delivery_gate._GATE_PROBLEMS.items()))
def test_every_gate_problem_the_loop_writes_is_counted_by_name(
    db, monkeypatch, check, problem
):
    item_id = _item_refuted_by(db, check)

    payloads = _review(db, monkeypatch, item_id)

    assert len(payloads) == 1
    assert payloads[0]["text"].startswith("NEEDS WORK:")
    assert gate_refutation_problem(payloads[0]) == problem
    assert count_gate_refutations(payloads) == {problem: 1}


def test_an_unconfirmed_delivery_is_counted_under_its_own_name(db, monkeypatch):
    item_id = _item_refuted_by(db, "files_written", outcome="unverifiable")

    payloads = _review(db, monkeypatch, item_id)

    assert count_gate_refutations(payloads) == {GATE_UNCONFIRMED: 1}


def test_the_block_at_the_rework_limit_is_counted_with_its_problem(db, monkeypatch):
    item_id = _item_refuted_by(db, "grounded")
    item = db.get(BacklogItem, item_id)
    history = []
    for attempt in range(qa_review.MAX_REWORKS):
        history.append(
            {
                "author": "Verifier",
                "text": f"NEEDS WORK: {INVENTED} — x",
                "created_at": "",
            }
        )
        history.append(
            {
                "author": "Dev",
                "text": f"{DELIVERABLE} retry {attempt}",
                "created_at": "",
            }
        )
    item.comments = item.comments + history
    db.commit()

    payloads = _review(db, monkeypatch, item_id)

    # The block, then the escalation to the ScrumMaster (no text: not counted).
    assert "blocked for manual triage" in payloads[0]["text"]
    assert gate_refutation_problem(payloads[0]) == INVENTED
    assert count_gate_refutations(payloads) == {INVENTED: 1}


# ---------------------------------------------------------------------------
# What is left out
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "comment",
    [
        {"author": "QA", "text": f"NEEDS WORK: {INVENTED} — the import is wrong"},
        {"author": "user", "text": f"NEEDS WORK: {INVENTED} — x"},
        {"author": "Quality gate", "text": "NEEDS WORK: deliverable too short — x"},
        {"author": "system", "text": f"NEEDS WORK: {INVENTED} — x"},
        {"author": "Verifier", "text": "NEEDS WORK: no separator here"},
        {"author": "Verifier", "text": "APPROVED: fine"},
        {"author": "Verifier", "text": ""},
        "not a comment",
    ],
)
def test_what_is_not_a_send_back_by_the_gate_is_not_counted(comment):
    assert gate_refutation_problem(comment) is None
    assert count_gate_refutations([comment]) == {}


def test_the_gate_count_and_the_reviewers_count_never_mix():
    comments = [
        {"author": "Verifier", "text": f"NEEDS WORK: {INVENTED} — x. Fix it."},
        {"author": "Verifier", "text": "NEEDS WORK: tests failed — 2 failed. Fix it."},
        {"author": "QA", "text": "NEEDS WORK: add input validation"},
    ]

    assert count_gate_refutations(comments) == {INVENTED: 1, "tests failed": 1}
    assert count_qa_rework_requests(comments) == 1


# ---------------------------------------------------------------------------
# The read route
# ---------------------------------------------------------------------------


def _gate_event(session, item, problem, created_at, author="Verifier"):
    event = task_events.record(
        session,
        item,
        "reviewed",
        task_events.GATE,
        author=author,
        status="todo",
        text=f"NEEDS WORK: {problem} — observed. Fix it.",
    )
    # Recorded now; moved to the day the test needs, as an older event is.
    event.created_at = created_at
    session.add(event)
    session.commit()


def test_the_route_counts_a_company_and_a_sprint_over_a_period(test_client, db):
    sprint = _company_and_sprint(db)
    other = Sprint(company_id=sprint.company_id, sprint_name="T", scope_size="S")
    db.add(other)
    db.commit()
    db.refresh(other)
    items = []
    for owner in (sprint, other):
        item = BacklogItem(sprint_id=owner.id, title="t", status="in_review")
        db.add(item)
        db.commit()
        db.refresh(item)
        items.append(item)
    today = datetime.now().replace(microsecond=0)
    _gate_event(db, items[0], INVENTED, today)
    _gate_event(db, items[0], GATE_UNCONFIRMED, today)
    _gate_event(db, items[1], INVENTED, today)
    _gate_event(db, items[1], "tests failed", today - timedelta(days=90))
    _gate_event(db, items[1], "too short", today, author="Quality gate")

    url = f"/v1/analytics/gate_refutations?company_id={sprint.company_id}"
    company = test_client.get(url)
    assert company.status_code == 200, company.text
    body = company.json()
    assert body["by_problem"] == {GATE_UNCONFIRMED: 1, INVENTED: 2}
    assert body["refuted"] == 2
    assert body["unconfirmed"] == 1
    assert sum(sum(w["by_problem"].values()) for w in body["weeks"]) == 3

    one_sprint = test_client.get(f"{url}&sprint_id={sprint.id}").json()
    assert one_sprint["by_problem"] == {GATE_UNCONFIRMED: 1, INVENTED: 1}

    since = (today - timedelta(days=120)).date().isoformat()
    longer = test_client.get(f"{url}&since={since}").json()
    assert longer["by_problem"]["tests failed"] == 1


def test_the_route_refuses_another_companys_sprint_and_a_reversed_period(
    test_client, db
):
    sprint = _company_and_sprint(db)
    elsewhere = _company_and_sprint(db)
    url = f"/v1/analytics/gate_refutations?company_id={sprint.company_id}"

    assert test_client.get(f"{url}&sprint_id={elsewhere.id}").status_code == 404
    reversed_period = f"{url}&since=2026-02-01&until=2026-01-01"
    assert test_client.get(reversed_period).status_code == 400


def test_every_problem_the_gate_names_has_a_code():
    names = {
        *delivery_gate._GATE_PROBLEMS.values(),
        *delivery_gate.PLATFORM_PROBLEMS,
        *delivery_gate.CODE_PROBLEMS,
        "delivery unconfirmed",
    }
    coded = {text_codes.problem(name).code for name in names}
    assert coded == {c for c in text_codes.CODES if c.startswith("problem.")}


def _verified(session: Session, origin: dict | None = None, **test_run) -> Verification:
    item_id = _item_refuted_by(session, "tests_run")
    old = session.exec(
        select(AgentRun).where(AgentRun.external_ref == f"task-{item_id}")
    ).one()
    run = AgentRun(
        company_id=old.company_id,
        external_ref=old.external_ref,
        version=2,
        producer=old.producer,
        artifact_text="",
        artifact_digest="d",
        artifact_size=0,
        claims={"files": ["src/a.py"]},
    )
    session.add(run)
    session.commit()
    evidence = {"test_run": {"command": "pytest -q", **test_run}}
    evidence["workspace_writes"] = [{"path": "src/a.py", "status": "written"}]
    return verification.verify_agent_run(
        session, run, evidence, origin or evidence_origin.PLATFORM
    )


def test_a_check_keeps_the_code_of_its_observation_beside_the_same_english(db):
    row = _verified(
        db, exit_code=1, output_tail="E" * 30, output_truncated=True, output_bytes=9
    )
    checks = {check["name"]: check for check in row.checks}
    tests = checks["tests_run"]
    assert row.verdict == "refuted" and tests["outcome"] == "refuted"
    assert tests["observation"] == (
        f"`pytest -q` exited 1: {'E' * 30} [output truncated]"
    )
    assert tests["message_key"] == "serverText.observed.tests_failed"
    assert tests["message_quote"] == "E" * 30
    assert checks["files_written"]["message_params"] == {
        "count": 1,
        "paths": ["src/a.py"],
    }


def test_evidence_a_caller_supplied_is_said_as_recorded(db):
    caller = {"kind": "user", "id": 1, "supplied": True}
    row = _verified(db, caller, exit_code=1, output_tail="boom")
    tests = next(check for check in row.checks if check["name"] == "tests_run")
    assert tests["observation"].startswith("by the evidence ")
    assert "message_key" not in tests


def test_a_gate_quotes_an_observation_with_its_code(db):
    row = _verified(db, exit_code=1, output_tail="boom")
    run = db.get(AgentRun, row.agent_run_id)
    problem, observation = delivery_gate.gate(
        db.get_bind(), row.company_id, int(run.external_ref.removeprefix("task-"))
    )
    assert (problem, observation) == ("tests failed", "`pytest -q` exited 1: boom")
    sent_back = text_codes.fields(
        text_codes.say("gate.delivery_blocked", "x", quote=observation, count=1)
    )
    assert sent_back["message_quote"] == observation
    assert sent_back["message_quote_code"] == {
        "message_key": "serverText.observed.tests_failed",
        "message_params": {"command": "`pytest -q`", "exit": 1, "cut": ""},
        "message_quote": "boom",
    }
    # A reason the platform gives inside an observation survives the record.
    unread = observation_texts.files_unreported(["a.py"], None)
    kept = text_codes.restored(
        {"said": str(unread), **text_codes.fields(unread)}, "said"
    )
    assert kept == unread and text_codes.fields(kept) == text_codes.fields(unread)
    # An older record, or one with no code, is the sentence alone.
    assert text_codes.fields(text_codes.restored({"said": "old"}, "said")) == {}


_FILES = [f"src/pkg{n}/mod{n}.py" for n in range(30)]
_LONG = "src/" + "deep/" * 90 + "end.py"
_CUTS = [
    "",
    observation_texts.output_cut(
        {"output_truncated": True, "output_limit": 901, "output_bytes": 9002}
    ),
    observation_texts.output_cut({"output_truncated": True}),
]


def _judged(output: str, **run) -> str:
    changed = [{"path": "docs/a.md", "status": "written"}] if run else None
    return test_counts.judge(
        {"exit_code": 0, "output_tail": output, **run},
        {"workspace_writes": changed},
        "`pytest`",
    )["observation"]


def _observed_sentences() -> list[str]:
    """Every ``observed.*`` sentence, as the checks say it: long lists, a long
    value, and the counts and reasons a run did not state."""
    o, claim, ci = observation_texts, "all 77 pass", ("CI", "failure", "run-55")
    host = {"command": "x", "exit_code": 0}
    calls = [{"server": "s", "tool": f"t{n}"} for n in range(30)]
    return [
        *(o.artifact_empty(), o.artifact_none(), o.artifact(4321)),
        *(o.paths_none(), o.paths_missing([*_FILES, _LONG]), o.paths_present(7)),
        *(o.tests_claim_none(), o.ci_none(claim), o.ci_unfinished(claim)),
        *(o.ci_passed(*ci), o.ci_failed(claim, *ci), o.ci_unsettled(claim, *ci)),
        *(o.files_none(), o.files_written([*_FILES, _LONG]), o.files_deleted(_FILES)),
        *(o.files_unreported(_FILES, None), o.files_unreported(_FILES, "timeout")),
        o.files_wrong(
            [o.file_not_written(path, "rejected", "E" * 500) for path in _FILES]
            + [o.file_not_written("a.py", None, "why"), o.file_unreported("b.py")]
            + [o.file_differs("c.py"), o.file_not_written("d.py", None, None)]
        ),
        *(o.tests_failed("`pytest`", 3, "E" * 6000, cut) for cut in _CUTS),
        o.tests_failed(o.tests_target(None), 3, "", ""),
        *(o.tests_timed_out("`pytest`", seconds, "") for seconds in (30.5, None)),
        o.tests_excused("`pytest`", 3, [f"REQ-{n}" for n in range(30)], ""),
        *(o.tests_not_run("`pytest`", why) for why in (None, "daemon silent")),
        o.tests_not_found("`pytest`", 5, "found no tests at tests", ""),
        *(o.tests_required(_FILES, 5), o.tests_required(_FILES[:3], 5)),
        *(_judged(text) for text in ("ok", "5 passed", "5 passed, 2 skipped")),
        o.tests_passed("`pytest`", 5, 4, 2, ""),
        *(_judged(text) for text in ("3 skipped", "no tests ran")),
        *(_judged("3 skipped", folder=folder) for folder in ("web", "")),
        *(o.criteria_not_run(_FILES, why) for why in (None, "daemon silent")),
        *(o.criteria_unnamed(_FILES, "test_x_…"), o.criteria_all_ran("REQ-1 pass")),
        *(o.criteria_failed("REQ-1 fail"), o.criteria_unmeasured("REQ-1 missing")),
        *(o.criteria_passed("REQ-1 pass"), o.acceptance_untouched()),
        *(o.acceptance_edited(_FILES, []), o.acceptance_edited(_FILES, _FILES[3:])),
        *(o.read_unchanged(6), o.read_first(6), o.read_missing(_FILES)),
        *(o.risk("low", []), o.risk("high", ["secrets: " + _LONG, "x" * 400])),
        o.standards_clean(6),
        o.standards_findings(
            [
                ("STD-SEC-1", "key at a.py:3"),
                ("STD-DEV-1", "code delivered without a test: a.py"),
                ("STD-DEV-2", "left behind at a.py:4"),
                ("STD-SEC-3", "unpinned: x"),
                ("STD-NEW-1", "z" * 400),
            ]
        ),
        *(
            sandbox_report.check_sandbox({"test_run": {**host, **applied}})[
                "observation"
            ]
            for applied in (
                {},
                {"sandbox": {"mode": "host"}},
                {"sandbox": {"mode": "host", "workdir_under_git_dir": True}},
                {"sandbox": {"mode": "bwrap", "isolated": True, "network": "none"}},
            )
        ),
        tool_calls.summarize([]),
        tool_calls.summarize(calls),
        tool_calls.summarize(
            [{**calls[0], "is_error": True}, {**calls[1], "outcome": "unknown"}]
        ),
    ]


def _shown(coded: dict, codes: set[str]) -> list[str]:
    """What the page gets of a stored text: its values, its quote and the
    nested ones', never the English kept beside a code."""
    codes.add(coded["message_key"].removeprefix(text_codes.KEY_PREFIX))
    shown: list[str] = []
    values = list(coded["message_params"].values())
    while values:
        value = values.pop(0)
        if isinstance(value, list):
            values += value
        elif isinstance(value, dict) and "message_key" in value:
            shown += _shown(value, codes)
        elif value not in (None, ""):
            shown.append(str(value))
    if inner := coded.get("message_quote_code"):
        shown += _shown(inner, codes)
    elif coded.get("message_quote"):
        shown.append(coded["message_quote"])
    return shown


def test_the_page_gets_every_value_an_observation_shows_and_no_other():
    codes: set[str] = set()
    for sentence in _observed_sentences():
        english = str(sentence)
        stored = text_codes.fields(sentence)
        before = set(codes)
        shown = _shown(stored, codes)
        # Nothing the record does not say: no zero for a count it did not state.
        assert all(value in english for value in shown), (english[:200], shown[:9])
        # A zero is not found in "exited 0", whose number the words already say.
        numbers = Counter(re.findall(r"\d+", english))
        numbers -= Counter(re.findall(r"\d+", _worded(sentence.code)[0]))
        given = Counter(value for value in shown if value.isdigit())
        assert not given - numbers, (english[:200], given - numbers)
        # Everything it says: each number, path, id and code span of the English.
        found = "\n".join(shown)
        words = json.dumps(
            {code: _worded(code) for code in codes - before | {sentence.code}}
        )
        for value in set(_VALUES.findall(english)):
            value = value.rstrip("/.")
            assert value in found or value in words, (value, english[:200])
    assert codes >= {c for c in text_codes.CODES if c.startswith("observed.")}


# A code span, a path, an id with a number, a number.
_VALUES = re.compile(
    r"`[^`]+`|\d[\d.]*(?=s\b)|[\w.-]+/[\w./-]*|\b[\w.-]*\d[\w.]*\w|\b\d+\b"
)


def _worded(code: str) -> list[str]:
    family, name = code.split(".")
    path = Path(__file__).resolve().parents[2] / "frontend/src/i18n/en.json"
    words = json.loads(path.read_text())["serverText"][family]
    return [text for key, text in words.items() if key.startswith(name)]


def test_a_run_that_states_only_what_passed_is_not_said_to_have_failed_none():
    said = text_codes.fields(_judged("5 passed"))
    assert [c["message_key"] for c in said["message_params"]["counts"]] == [
        "serverText.observed.count_passed"
    ]
    none = text_codes.fields(_judged("3 skipped", folder="web"))
    assert none["message_params"]["folder"] == "web"
    assert none["message_params"]["none"]["message_params"] == {"count": 3}
