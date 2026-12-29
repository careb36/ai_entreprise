"""Two people with one draft's form open: the second save does not replace the
first in silence (issue #1038), for a specification and an architecture."""

import pytest
from architecture_helpers import GOOD_ARCH, _approved_spec
from factories import enforcement  # noqa: F401 - the fixture, by name
from factories import member_headers as _member
from specification_helpers import GOOD, _company

pytestmark = pytest.mark.usefixtures("enforcement")


@pytest.fixture(params=["specifications", "architectures"])
def draft(request, sqlite_session, test_client):
    """The kind's address, its body, the draft as one person made it, the
    headers of that person and of another."""
    company = _company(sqlite_session)
    ana = _member(sqlite_session, company.id, "Manager")
    leo = _member(sqlite_session, company.id, "Manager")
    if request.param == "specifications":
        body, owner = GOOD, {"company_id": company.id}
    else:
        spec = _approved_spec(sqlite_session, company)
        body, owner = GOOD_ARCH, {"specification_id": spec.id}
    made = test_client.post(f"/v1/{request.param}", json={**owner, **body}, headers=ana)
    assert made.status_code == 201, made.text
    return f"/v1/{request.param}/{made.json()['id']}", body, made.json(), ana, leo


def _save(client, url, body, headers, made_from=None, **changes):
    sent = {**body, **changes, **({"made_from": made_from} if made_from else {})}
    return client.put(url, json=sent, headers=headers)


def test_a_save_made_from_a_replaced_text_is_refused_and_changes_nothing(
    test_client, draft
):
    url, body, opened, ana, leo = draft
    first = _save(test_client, url, body, ana, opened["edit_tag"], title="Ana's")
    assert first.status_code == 200
    assert first.json()["edit_tag"] != opened["edit_tag"]

    late = _save(test_client, url, body, leo, opened["edit_tag"], title="Leo's")
    detail = late.json()["detail"]
    assert late.status_code == 409 and detail["code"] == "draft_edited_meanwhile"
    assert detail["by"] == first.json()["drafted_by"]
    now = test_client.get(url, headers=leo).json()
    assert now["title"] == "Ana's"

    # Read again, the same edit is taken; so is a client's that names no text.
    again = _save(test_client, url, body, leo, now["edit_tag"], title="Leo's")
    assert (again.status_code, again.json()["title"]) == (200, "Leo's")
    assert _save(test_client, url, body, ana, title="Token").status_code == 200


def test_an_answered_question_does_not_refuse_an_edit(
    test_client, sqlite_session, draft
):
    from models.architecture import Architecture
    from models.specification import Specification

    url, body, opened, ana, leo = draft
    model = Specification if "specifications" in url else Architecture
    row = sqlite_session.get(model, opened["id"])
    row.questions = [{"question": "Which format?", "answer": None}]
    sqlite_session.add(row)
    sqlite_session.commit()
    answer = {"answer": "PDF"}
    assert test_client.post(f"{url}/questions/0", json=answer, headers=leo).is_success
    saved = _save(test_client, url, body, ana, opened["edit_tag"], title="Ana's")
    assert saved.status_code == 200
    assert saved.json()["questions"][0]["answer"] == "PDF"


def test_an_approval_holds_for_the_text_the_person_read(
    test_client, sqlite_session, draft
):
    """An edit, or an answer, after the person read the draft: not approved."""
    url, body, opened, ana, leo = draft
    edited = _save(test_client, url, body, ana, opened["edit_tag"], title="Ana's")

    def approve(**read):
        return test_client.post(f"{url}/approve", json=read, headers=leo)

    late = approve(read=opened["read_tag"])
    assert late.status_code == 409
    assert late.json()["detail"]["code"] == "draft_changed_since_read"
    assert test_client.get(url, headers=leo).json()["status"] == "draft"
    done = approve(read=edited.json()["read_tag"])
    assert (done.status_code, done.json()["status"]) == (200, "approved")


def test_an_answer_changes_what_an_approval_reads_and_not_what_an_edit_does(
    test_client, sqlite_session, draft
):
    from models.architecture import Architecture
    from models.specification import Specification

    url, _, opened, _, leo = draft
    model = Specification if "specifications" in url else Architecture
    row = sqlite_session.get(model, opened["id"])
    row.questions = [{"question": "Which format?", "answer": "PDF"}]
    sqlite_session.add(row)
    sqlite_session.commit()
    before = test_client.get(url, headers=leo).json()
    now = test_client.post(
        f"{url}/questions/0", json={"answer": "HTML"}, headers=leo
    ).json()
    assert now["edit_tag"] == before["edit_tag"]
    read = {"read": before["read_tag"]}
    assert test_client.post(f"{url}/approve", json=read, headers=leo).status_code == 409


def test_the_manager_agent_does_not_approve_a_text_it_was_not_asked_about(
    test_client, sqlite_session, draft
):
    """A person saves between the agent's last look and its approval."""
    from models.architecture import Architecture
    from models.manager import ManagerDecision
    from models.specification import Specification
    from services.management import manager_actions_extra, manager_inbox_extra

    url, body, opened, ana, _ = draft
    kind = "specification" if "specifications" in url else "architecture"
    model = Specification if kind == "specification" else Architecture
    doc = sqlite_session.get(model, opened["id"])
    asked = ManagerDecision(
        company_id=doc.company_id,
        item_id=doc.id,
        item_kind=kind,
        item_state=manager_inbox_extra.draft_state(doc),
    )
    assert _save(test_client, url, body, ana, title="Ana's").status_code == 200
    with pytest.raises(manager_actions_extra.Stale):
        manager_actions_extra._approve(sqlite_session, asked)
    asked.item_state = manager_inbox_extra.draft_state(doc)
    assert manager_actions_extra._approve(sqlite_session, asked)[0] == "approved"
