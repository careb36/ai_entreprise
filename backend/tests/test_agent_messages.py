"""The conversation between roles: recorded at each hand-over, listed per company."""

import asyncio
import secrets

import auth_tokens
import pytest
import worker_stages
from config import settings
from models import AgentMessage, BacklogItem, Company, CompanyMember, Sprint, User
from services.contracts import text_codes
from services.loop.worker import close as worker_close
from services.loop.worker import messages as worker_messages
from services.loop.worker import qa_review
from services.tasks import task_events
from sqlalchemy import event
from sqlmodel import select
from test_review_gate import _FakeNATS, _item_in_review, _run_cycle


@pytest.fixture()
def db(monkeypatch, sqlite_session):
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    return sqlite_session


def _messages(session, item_id):
    session.expire_all()
    return session.exec(
        select(AgentMessage)
        .where(AgentMessage.backlog_item_id == item_id)
        .order_by(AgentMessage.id)
    ).all()


def _summary(messages):
    return [(m.from_role, m.to_role, m.kind) for m in messages]


def test_qa_approval_is_a_decision_to_the_developer(db, monkeypatch):
    item_id = _item_in_review(db, "verified")
    _run_cycle(monkeypatch, "APPROVED: clean and complete", db, item_id)

    messages = _messages(db, item_id)
    assert _summary(messages) == [("QA", "Developer", "decision")]
    assert messages[0].body == "APPROVED: clean and complete"
    sprint = db.get(Sprint, db.get(BacklogItem, item_id).sprint_id)
    assert messages[0].company_id == sprint.company_id
    assert messages[0].sprint_id == sprint.id


def test_qa_rework_is_a_request_and_the_last_one_escalates(db, monkeypatch):
    item_id = _item_in_review(db, "verified")
    _run_cycle(monkeypatch, "NEEDS WORK: validate the email", db, item_id)
    assert _summary(_messages(db, item_id)) == [("QA", "Developer", "request")]

    item = db.get(BacklogItem, item_id)
    item.comments = (
        item.comments
        + [
            {"author": "QA", "text": "NEEDS WORK: earlier", "created_at": ""}
            for _ in range(qa_review.MAX_REWORKS)
        ]
        + [{"author": "Dev", "text": "another deliverable " * 30, "created_at": ""}]
    )
    item.status = "in_review"
    db.add(item)
    db.commit()
    _run_cycle(monkeypatch, "NEEDS WORK: still no validation", db, item_id)

    messages = _messages(db, item_id)
    assert _summary(messages)[-2:] == [
        ("QA", "Developer", "request"),
        ("QA", "ScrumMaster", "escalation"),
    ]
    assert "is blocked" in messages[-1].body
    assert "still no validation" in messages[-1].body
    # The platform's sentence has its code and quotes QA; QA's own words have none.
    code = messages[-1].body_code
    assert code["message_key"] == "serverText.escalation.not_accepted"
    assert f"after {code['message_params']['count']} rework" in messages[-1].body
    assert code["message_quote"] == messages[-2].body
    assert messages[-2].body_code is None


def test_the_verifier_requests_rework_from_the_assignee(db, monkeypatch):
    item_id = _item_in_review(db, "refuted")
    _run_cycle(monkeypatch, "APPROVED: never asked", db, item_id)

    messages = _messages(db, item_id)
    assert _summary(messages) == [("Verifier", "Developer", "request")]
    assert messages[0].body.startswith("NEEDS WORK: delivery")


def test_handoff_lists_the_declared_files():
    body = worker_messages._handoff_body(
        "Login form",
        "```python path=src/login.py\nx\n```\n```python path=tests/test_login.py\ny\n```",
    )
    assert (
        body
        == 'Delivered "Login form" for review: 2 file(s) declared — src/login.py, tests/test_login.py.'
    )
    assert (
        worker_messages._handoff_body("Notes", "just text")
        == 'Delivered "Notes" for review (no files declared).'
    )
    many = "\n".join(f"```python path=src/m{n}.py\nx\n```" for n in range(12))
    body = worker_messages._handoff_body("Many", many)
    assert body.endswith("src/m9.py and 2 more.")
    assert (body.params["count"], body.params["more"]) == (12, 2)


def test_a_message_keeps_the_code_of_the_platform_s_text_only():
    asked = worker_messages.design_question("Login", ["a" * 400, "b"])
    assert asked == (
        'Before I implement "Login", what design should I follow? '
        f"The last review sent it back: {'a' * 300} / b"
    )
    assert asked.quote == f"{'a' * 300} / b"

    def kept(body):
        return worker_messages._message(
            1, 1, 1, "Dev", "Developer", None, "question", body
        ).body_code

    assert kept(asked)["message_key"] == "serverText.question.design_after_review"
    assert kept(str(asked)) is None


def test_a_failed_write_never_stops_the_task(monkeypatch):
    class _Broken:
        def __enter__(self):
            raise RuntimeError("database down")

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(worker_messages, "Session", lambda engine: _Broken())
    worker_messages._post_message(
        company_id=1,
        sprint_id=None,
        item_id=None,
        from_name="QA",
        from_role="QA",
        to_role=None,
        kind="decision",
        body="x",
    )


# ── GET /v1/messages ─────────────────────────────────────────────────────────


@pytest.fixture()
def member(sqlite_session, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    key = secrets.token_urlsafe(48)
    monkeypatch.setattr(auth_tokens, "_configured_key", lambda: key)
    user = User(
        email=f"m-{secrets.token_hex(6)}@example.com", full_name="M", password_hash="x"
    )
    company = Company(company_name=f"Talk {secrets.token_hex(3)}")
    other = Company(company_name=f"Other {secrets.token_hex(3)}")
    sqlite_session.add_all([user, company, other])
    sqlite_session.commit()
    sqlite_session.add(
        CompanyMember(company_id=company.id, user_id=user.id, human_role="Viewer")
    )
    sprint = Sprint(company_id=company.id, sprint_name="S")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    item = BacklogItem(sprint_id=sprint.id, title="Login form")
    sqlite_session.add(item)
    sqlite_session.commit()
    for message in (
        worker_messages._message(
            company.id,
            sprint.id,
            item.id,
            "Dev",
            "Developer",
            "QA",
            "handoff",
            "Delivered",
        ),
        worker_messages._message(
            company.id,
            sprint.id,
            item.id,
            "QA",
            "QA",
            "Developer",
            "request",
            "NEEDS WORK: x",
        ),
        worker_messages._message(
            company.id,
            sprint.id,
            None,
            "ScrumMaster",
            "ScrumMaster",
            None,
            "retrospective",
            "Sprint done",
        ),
        worker_messages._message(
            other.id, None, None, "QA", "QA", None, "decision", "elsewhere"
        ),
    ):
        sqlite_session.add(message)
    sqlite_session.commit()
    headers = {
        "Authorization": "Bearer "
        + auth_tokens.create_access_token(user_id=user.id, email=user.email)
    }
    return {
        "headers": headers,
        "company": company.id,
        "other": other.id,
        "sprint": sprint.id,
        "item": item.id,
    }


def test_lists_the_companys_conversation_oldest_first(test_client, member):
    response = test_client.get(
        "/v1/messages",
        params={"company_id": member["company"]},
        headers=member["headers"],
    )
    assert response.status_code == 200
    messages = response.json()["messages"]
    assert [m["kind"] for m in messages] == ["handoff", "request", "retrospective"]
    assert messages[0]["task_title"] == "Login form"
    assert messages[0]["from_role"] == "Developer" and messages[0]["to_role"] == "QA"
    assert messages[2]["task_title"] is None and messages[2]["to_role"] is None


def test_filters_by_task_and_kind(test_client, member):
    by_task = test_client.get(
        "/v1/messages",
        params={"company_id": member["company"], "backlog_item_id": member["item"]},
        headers=member["headers"],
    ).json()["messages"]
    assert [m["kind"] for m in by_task] == ["handoff", "request"]
    by_kind = test_client.get(
        "/v1/messages",
        params={"company_id": member["company"], "kind": "retrospective"},
        headers=member["headers"],
    ).json()["messages"]
    assert [m["body"] for m in by_kind] == ["Sprint done"]
    limited = test_client.get(
        "/v1/messages",
        params={"company_id": member["company"], "limit": 1},
        headers=member["headers"],
    ).json()["messages"]
    assert [m["kind"] for m in limited] == ["retrospective"]


def test_the_threads_are_read_once_and_only_for_tasks_a_gate_wrote_on(
    test_client, member, sqlite_session
):
    read = []

    def watch(conn, cursor, statement, params, context, many):
        if "backlog_items.comments" in statement:
            read.append(statement)

    def page():
        read.clear()
        answer = test_client.get(
            "/v1/messages",
            params={"company_id": member["company"]},
            headers=member["headers"],
        )
        return len(answer.json()["messages"])

    bind = sqlite_session.get_bind()
    event.listen(bind, "before_cursor_execute", watch)
    try:
        assert page() == 3 and read == []
        for _ in range(2):
            sqlite_session.add(
                worker_messages._message(
                    member["company"],
                    member["sprint"],
                    member["item"],
                    "Verifier",
                    "Verifier",
                    None,
                    "request",
                    "NEEDS WORK: x",
                )
            )
        sqlite_session.commit()
        assert page() == 5 and len(read) == 1
    finally:
        event.remove(bind, "before_cursor_execute", watch)


def test_an_older_gate_message_reads_its_code_from_the_board_a_role_s_words_have_none(
    test_client, member, sqlite_session
):
    """A gate's message from before it kept its own code (migration 0086)."""
    item = sqlite_session.get(BacklogItem, member["item"])
    text = text_codes.say("review.retried", "Automatic retry")
    task_events.record(sqlite_session, item, "retried", "system", text=text)
    for name in ("Quality gate", "Developer"):
        sqlite_session.add(
            worker_messages._message(
                member["company"],
                member["sprint"],
                item.id,
                name,
                name,
                None,
                "request",
                str(text),
            )
        )
    sqlite_session.commit()
    messages = test_client.get(
        "/v1/messages",
        params={"company_id": member["company"], "backlog_item_id": item.id},
        headers=member["headers"],
    ).json()["messages"]
    gate, role = messages[-2:]
    assert gate["body"] == role["body"] == "Automatic retry"
    assert gate["message_key"] == "serverText.review.retried"
    # A role's words are its own, whatever they say.
    assert "message_key" not in role


def test_a_message_is_served_with_the_code_it_keeps(
    test_client, member, sqlite_session
):
    body = worker_messages._handoff_body("Login", "```python path=a.py\nx\n```")
    sqlite_session.add(
        worker_messages._message(
            member["company"],
            member["sprint"],
            member["item"],
            "Dev",
            "Developer",
            "QA",
            "handoff",
            body,
        )
    )
    sqlite_session.commit()
    last = test_client.get(
        "/v1/messages",
        params={"company_id": member["company"], "backlog_item_id": member["item"]},
        headers=member["headers"],
    ).json()["messages"][-1]
    assert last["body"] == str(body)
    assert last["message_key"] == "serverText.handoff.files"
    assert last["message_params"] == {"count": 1, "title": "Login", "files": ["a.py"]}


def test_rejects_unknown_kinds_and_other_companies(test_client, member):
    bad = test_client.get(
        "/v1/messages",
        params={"company_id": member["company"], "kind": "gossip"},
        headers=member["headers"],
    )
    assert bad.status_code == 400
    other = test_client.get(
        "/v1/messages",
        params={"company_id": member["other"]},
        headers=member["headers"],
    )
    assert other.status_code == 403
    assert (
        test_client.get(
            "/v1/messages", params={"company_id": member["company"]}
        ).status_code
        == 401
    )


def test_a_finished_sprint_posts_its_retrospective_to_the_team(db, monkeypatch):
    from services.platform import engram_processor

    def _no_graph():
        raise RuntimeError("no Neo4j in tests")

    monkeypatch.setattr(engram_processor, "get_engram_processor", _no_graph)
    monkeypatch.setattr(
        worker_close, "AUTO_SELF_IMPROVEMENT_ENABLED", False, raising=False
    )
    company = Company(company_name=f"Retro {secrets.token_hex(3)}", autonomy_level=2)
    db.add(company)
    db.commit()
    sprint = Sprint(company_id=company.id, sprint_name="S", status="active")
    db.add(sprint)
    db.commit()
    db.add(BacklogItem(sprint_id=sprint.id, title="Done one", status="done"))
    db.commit()

    asyncio.run(worker_close._finalize_sprint_if_ready(_FakeNATS(), sprint.id))

    db.expire_all()
    messages = db.exec(
        select(AgentMessage).where(AgentMessage.sprint_id == sprint.id)
    ).all()
    assert [(m.from_role, m.to_role, m.kind) for m in messages] == [
        ("ScrumMaster", None, "retrospective")
    ]
    assert f"Sprint {sprint.id} retrospective" in messages[0].body
    assert "Completed 1/1 tasks" in messages[0].body
    assert messages[0].body_code["message_key"] == "serverText.retro.summary"
