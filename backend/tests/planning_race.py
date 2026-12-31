"""People deciding requests and editing one specification at once, on a real
Postgres.

Called by ``test_replicas.py`` when ``REPLICAS_POSTGRES_URL`` is set. Each
person is the route's own code in a thread and a session of its own. Where the
order matters it is not left to luck: one person's transaction is held open
until Postgres says the other waits for it (or has finished without waiting).
"""

import secrets
import threading
import time

import idempotency_race
import pytest
from fastapi import HTTPException
from models import BacklogItem, Company, Sprint
from models.manager import ManagerDecision
from models.specification import Specification
from routers import intake as intake_routes
from routers import specifications
from services.contracts import wiki
from services.learning import wiki_store
from services.management import manager_actions_extra, manager_inbox_extra
from services.planning import intake_queue
from sqlalchemy import text
from sqlmodel import Session, col, select

PEOPLE = 4
REQUIREMENT = {
    "title": "Export",
    "statement": "The system exports a report.",
    "criteria": [{"given": "a report", "when": "asked", "then": "a file is sent"}],
}


def _company(engine) -> int:
    with Session(engine) as session:
        company = Company(company_name=f"Planning {secrets.token_hex(4)}")
        session.add(company)
        session.commit()
        return company.id


def _requests(engine, company_id, count) -> list[int]:
    with Session(engine) as session:
        items = [
            intake_queue.receive(session, company_id, "brief", f"Request {n}")
            for n in range(count)
        ]
        session.commit()
        return [item.id for item in items]


def _specification(engine, company_id, status="approved", **fields) -> int:
    with Session(engine) as session:
        spec = Specification(
            company_id=company_id, title="Reports", status=status, **fields
        )
        session.add(spec)
        session.commit()
        return spec.id


def _status(call):
    """What *call* answered: 200, or the refusal's status."""
    try:
        call()
    except HTTPException as exc:
        return exc.status_code
    return 200


def _accept(engine, item_id, **target):
    with Session(engine) as session:
        return _status(
            lambda: intake_routes.accept_intake(
                item_id, intake_routes.AcceptRequest(**target), session, None
            )
        )


def _into(engine, item_id, spec_id):
    return _accept(engine, item_id, target="specification", specification_id=spec_id)


def _drafts(engine, company_id) -> list[Specification]:
    with Session(engine) as session:
        return list(
            session.exec(
                select(Specification)
                .where(
                    Specification.company_id == company_id,
                    Specification.status == "draft",
                )
                .order_by(col(Specification.id))
            ).all()
        )


def _asked(spec) -> list[str]:
    """The requests a draft holds a question of."""
    return sorted(q["question"].split(": ", 1)[-1] for q in spec.questions or [])


def _while_open(engine, first, second):
    """Run *second* while *first*'s transaction is open; *first* ends once
    *second* waits for a lock or is over. What *second* returned."""
    out = []
    with Session(engine) as session:
        first(session)
        session.flush()
        pid = session.execute(text("SELECT pg_backend_pid()")).scalar()
        other = threading.Thread(target=lambda: out.append(second()))
        other.start()
        for _ in range(200):
            with engine.connect() as probe:
                waits = probe.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE :pid = ANY(pg_blocking_pids(pid))"
                    ),
                    {"pid": pid},
                ).scalar()
            if waits or not other.is_alive():
                break
            time.sleep(0.02)
        session.commit()
    other.join(30)
    assert out, "the second person got no answer"
    return out[0]


def one_request_is_decided_once(engine, race):
    company_id = _company(engine)
    with Session(engine) as session:
        sprint = Sprint(company_id=company_id, sprint_name="S", status="active")
        session.add(sprint)
        session.commit()
        sprint_id = sprint.id
    (item_id,) = _requests(engine, company_id, 1)
    accept = lambda: _accept(engine, item_id, target="task", sprint_id=sprint_id)
    assert sorted(race(*[accept] * PEOPLE)) == [200, 409, 409, 409]
    with Session(engine) as session:
        tasks = session.exec(
            select(BacklogItem).where(BacklogItem.sprint_id == sprint_id)
        ).all()
    assert len(tasks) == 1


def requests_accepted_at_once_share_a_revision(engine, race):
    company_id = _company(engine)
    spec_id = _specification(engine, company_id)
    items = _requests(engine, company_id, PEOPLE)
    assert race(*[lambda i=i: _into(engine, i, spec_id) for i in items]) == [200] * 4
    (draft,) = _drafts(engine, company_id)
    assert _asked(draft) == [f"Request {n}" for n in range(PEOPLE)]
    # Half name the approved version and half its open revision.
    more = _requests(engine, company_id, PEOPLE)
    named = [spec_id, draft.id] * 2
    calls = [
        lambda i=i, s=s: _into(engine, i, s) for i, s in zip(more, named, strict=True)
    ]
    assert race(*calls) == [200] * 4
    (draft,) = _drafts(engine, company_id)
    assert _asked(draft) == sorted([f"Request {n}" for n in range(PEOPLE)] * 2)


def an_answer_is_not_lost_to_a_request(engine, race):
    company_id = _company(engine)
    spec_id = _specification(engine, company_id)
    draft_id = _specification(
        engine,
        company_id,
        "draft",
        version=2,
        supersedes_id=spec_id,
        questions=[{"question": "Which format?", "answer": None}],
    )
    (item_id,) = _requests(engine, company_id, 1)

    def answers(session):
        draft = specifications._load(session, None, draft_id, "Manager")
        draft.questions = [{**draft.questions[0], "answer": "PDF"}]

    assert _while_open(engine, answers, lambda: _into(engine, item_id, spec_id)) == 200
    (draft,) = _drafts(engine, company_id)
    assert draft.questions[0]["answer"] == "PDF"
    assert _asked(draft) == ["Request 0", "Which format?"]


def a_request_never_lands_in_what_was_just_approved(engine, race):
    company_id = _company(engine)
    spec_id = _specification(engine, company_id)
    draft_id = _specification(
        engine,
        company_id,
        "draft",
        version=2,
        supersedes_id=spec_id,
        requirements=[REQUIREMENT],
    )
    (item_id,) = _requests(engine, company_id, 1)

    def approves(session):
        draft = specifications._load(session, None, draft_id, "Manager")
        specifications.document_approval.approve_specification(session, draft, "p")

    answered = _while_open(engine, approves, lambda: _into(engine, item_id, spec_id))
    with Session(engine) as session:
        approved = session.get(Specification, draft_id)
        assert approved.status == "approved" and not approved.questions
        item = session.get(intake_queue.IntakeItem, item_id)
        assert (answered, item.status) == (409, "pending")
    assert _drafts(engine, company_id) == []


def a_request_and_an_approval_do_not_wait_for_each_other(engine, race):
    """A request reads that no revision is open; one is opened, and is being
    approved, before the request locks the version it revises. Each then wants
    what the other holds, unless the request lets go and starts again."""
    company_id = _company(engine)
    spec_id = _specification(engine, company_id)
    (item_id,) = _requests(engine, company_id, 1)
    read_none, being_approved = threading.Event(), threading.Event()

    class Paused(Session):
        """Waits between looking for the revision and locking the version."""

        def get(self, model, ident, **options):
            if options.get("with_for_update") and not read_none.is_set():
                read_none.set()
                assert being_approved.wait(10)
            return super().get(model, ident, **options)

    def request():
        accepted = intake_routes.AcceptRequest(
            target="specification", specification_id=spec_id
        )
        with Paused(engine) as session:
            return _status(
                lambda: intake_routes.accept_intake(item_id, accepted, session, None)
            )

    def approval():
        assert read_none.wait(10)
        with Session(engine) as session:
            draft = specifications.revise_specification(spec_id, session, None)
        with Session(engine) as session:
            specifications._load(session, None, draft["id"], "Manager")
            being_approved.set()
            time.sleep(0.5)  # The request has taken what it can by now.
            assert session.get(Specification, spec_id, with_for_update=True)
            session.commit()
            return 200

    assert race(request, approval) == [200, 200]
    (draft,) = _drafts(engine, company_id)
    assert _asked(draft) == ["Request 0"]


def the_managers_answer_does_not_undo_a_persons(engine, race):
    company_id = _company(engine)
    asked = [{"question": q, "answer": None} for q in ("Which format?", "Who reads?")]
    draft_id = _specification(engine, company_id, "draft", questions=asked)

    def answers(session):
        draft = specifications._load(session, None, draft_id, "Manager")
        draft.questions = [{**asked[0], "answer": "PDF"}, asked[1]]

    def agent():
        row = ManagerDecision(
            company_id=company_id, item_id=draft_id, item_kind="specification_question"
        )
        known = {"who reads?": {"answer": "The board", "source": "s"}}
        with Session(engine) as session, pytest.MonkeyPatch.context() as patch:
            patch.setattr(manager_inbox_extra, "known_answers", lambda *_: known)
            patch.setattr(manager_inbox_extra, "norm", lambda q: q.lower())
            # The agent read the draft before the person's answer.
            assert session.get(Specification, draft_id).questions == asked
            manager_actions_extra._answer(session, row)
            session.commit()
            return True

    assert _while_open(engine, answers, agent)
    (draft,) = _drafts(engine, company_id)
    assert [q["answer"] for q in draft.questions] == ["PDF", "The board"]


def a_wiki_save_does_not_undo_one_it_did_not_see(engine, race):
    """The second began before the first was committed: a person's save made from
    the same text is refused, and an agent's is only proposed."""
    company_id = _company(engine)

    def save(session, slug, body, author_kind=wiki.PERSON, made_from=None):
        page, _ = wiki_store.save(
            session,
            company_id,
            slug=slug,
            kind="concept",
            title="Store",
            body=body,
            author_kind=author_kind,
            author="someone",
            made_from=made_from,
        )
        return wiki_store.edit_tag(page)

    def second(slug, **how):
        with Session(engine) as session:
            # Read before the other's save, as the route or the compile did.
            seen = wiki_store.page_of(session, company_id, slug)
            assert not seen.person_locked
            try:
                save(session, slug, "# Second", **how)
            except wiki_store.WikiError as exc:
                return exc.status
            session.commit()
            assert seen.person_locked
            return 200

    for rival, answer, numbers in (
        (wiki.PERSON, 409, [2, 1]),
        (wiki.AGENT, 200, [3, 2, 1]),
    ):
        slug = f"by-{rival}"
        with Session(engine) as session:
            opened = save(session, slug, "# Opened", wiki.AGENT)
            session.commit()
        how = {"author_kind": rival}
        if rival == wiki.PERSON:
            how["made_from"] = opened
        first = lambda session, slug=slug: save(session, slug, "# First")
        assert (
            _while_open(engine, first, lambda s=slug, h=how: second(s, **h)) == answer
        )
        with Session(engine) as session:
            page = wiki_store.page_of(session, company_id, slug)
            versions = wiki_store.versions_of(session, page.id)
            assert page.body == "# First" and page.person_locked
            assert [v.number for v in versions] == numbers


CASES = (
    a_wiki_save_does_not_undo_one_it_did_not_see,
    idempotency_race.check_versions,
    one_request_is_decided_once,
    requests_accepted_at_once_share_a_revision,
    an_answer_is_not_lost_to_a_request,
    a_request_never_lands_in_what_was_just_approved,
    a_request_and_an_approval_do_not_wait_for_each_other,
    the_managers_answer_does_not_undo_a_persons,
)
