"""Two people with one form open, on a wiki page, a person's section of the
documentation and the document template: the second save does not replace the
first in silence (issue #1045)."""

import pytest
from factories import company as _company
from factories import enforcement  # noqa: F401 - the fixture, by name
from factories import member_headers as _member
from services.contracts import edit_tags, wiki
from services.learning import wiki_store
from sqlmodel import Session

pytestmark = pytest.mark.usefixtures("enforcement")


@pytest.fixture
def people(sqlite_session: Session):
    company = _company(sqlite_session)
    ana, leo = (_member(sqlite_session, company.id, "Owner") for _ in range(2))
    return company.id, ana, leo


def _wiki(company_id):
    url = f"/v1/companies/{company_id}/wiki/store"
    return (
        url,
        url,
        lambda text: {"kind": "concept", "title": "Store", "body": text},
        lambda page: (page["edit_tag"], page["body"]),
    )


def _section(company_id):
    base = f"/v1/companies/{company_id}/documentation/person-sections"

    def read(answer):
        (own,) = (s for s in answer["sections"] if s["key"] == "charter.budget")
        return own["edit_tag"], (own["statement"] or {}).get("text")

    return f"{base}/charter.budget", base, lambda text: {"text": text}, read


def _template(company_id):
    url = f"/v1/companies/{company_id}/documentation/template"
    return (
        url,
        url,
        lambda text: {"template": {"organisation": text}},
        lambda state: (
            state["edit_tag"],
            (state["current"] or {"template": {}})["template"].get("organisation"),
        ),
    )


FORMS = pytest.mark.parametrize("form", [_wiki, _section, _template])


@FORMS
def test_a_save_made_from_a_replaced_text_is_refused_and_changes_nothing(
    test_client, people, form
):
    company_id, ana, leo = people
    url, where, body, read = form(company_id)

    def save(text, headers, **made_from):
        return test_client.put(url, json={**body(text), **made_from}, headers=headers)

    def now():
        return read(test_client.get(where, headers=leo).json())

    assert save("First", ana, made_from=edit_tags.NOTHING).status_code == 200
    opened, text = now()
    assert text == "First" and opened != edit_tags.NOTHING

    assert save("Ana's", ana, made_from=opened).status_code == 200
    late = save("Leo's", leo, made_from=opened)
    detail = late.json()["detail"]
    assert (late.status_code, detail["code"]) == (409, "edited_meanwhile")
    assert detail["by"] not in ("", "?") and "human:" not in detail["by"]
    assert now()[1] == "Ana's"

    # Read again, the same edit is taken; so is a client's that names no text.
    assert save("Leo's", leo, made_from=now()[0]).status_code == 200
    assert save("Token", ana).status_code == 200
    assert now()[1] == "Token"


@FORMS
def test_a_form_over_nothing_does_not_replace_what_was_written_since(
    test_client, people, form
):
    company_id, ana, leo = people
    url, where, body, read = form(company_id)
    nothing = {"made_from": edit_tags.NOTHING}
    test_client.put(url, json={**body("Ana's"), **nothing}, headers=ana)
    late = test_client.put(url, json={**body("Leo's"), **nothing}, headers=leo)
    code = "wiki_page_exists" if form is _wiki else "edited_meanwhile"
    assert (late.status_code, late.json()["detail"]["code"]) == (409, code)
    assert read(test_client.get(where, headers=leo).json())[1] == "Ana's"


def test_a_statement_is_withdrawn_only_as_it_was_read(test_client, people):
    company_id, ana, leo = people
    url, where, body, read = _section(company_id)
    test_client.put(url, json=body("First"), headers=ana)
    opened, _ = read(test_client.get(where, headers=leo).json())
    test_client.put(url, json=body("Second"), headers=ana)

    late = test_client.delete(url, params={"made_from": opened}, headers=leo)
    assert (late.status_code, late.json()["detail"]["code"]) == (
        409,
        "edited_meanwhile",
    )
    tag, text = read(test_client.get(where, headers=leo).json())
    assert text == "Second"
    done = test_client.delete(url, params={"made_from": tag}, headers=leo)
    assert done.status_code == 200
    # Withdrawn while Ana's form was open: hers does not bring it back unseen.
    back = test_client.put(url, json={**body("Third"), "made_from": tag}, headers=ana)
    assert back.status_code == 409


def test_turning_the_template_off_does_not_drop_an_unread_version(test_client, people):
    company_id, ana, leo = people
    url, _, body, read = _template(company_id)
    opened, _ = read(test_client.put(url, json=body("First"), headers=ana).json())
    test_client.put(url, json=body("Second"), headers=ana)
    off = {"template": None, "made_from": opened}
    assert test_client.put(url, json=off, headers=leo).status_code == 409
    # What is in force already is no change, whatever it was made from.
    same = {**body("Second"), "made_from": opened}
    assert test_client.put(url, json=same, headers=leo).status_code == 200


def test_a_proposal_does_not_replace_an_edit_the_person_has_not_read(
    test_client, sqlite_session, people
):
    company_id, ana, leo = people
    url, _, body, read = _wiki(company_id)
    opened, _ = read(test_client.put(url, json=body("First"), headers=ana).json())
    _, proposal = wiki_store.save(
        sqlite_session,
        company_id,
        slug="store",
        kind="concept",
        title="Store",
        body="Proposed",
        author_kind=wiki.AGENT,
        author="TechWriter",
    )
    sqlite_session.commit()
    accept = f"/v1/wiki_versions/{proposal.id}/accept"
    test_client.put(url, json=body("Second"), headers=ana)

    late = test_client.post(accept, json={"made_from": opened}, headers=leo)
    assert (late.status_code, late.json()["detail"]["code"]) == (
        409,
        "edited_meanwhile",
    )
    tag, text = read(test_client.get(url, headers=leo).json())
    assert text == "Second"
    taken = test_client.post(accept, json={"made_from": tag}, headers=leo)
    assert (taken.status_code, taken.json()["body"]) == (200, "Proposed")
