"""The documentation template routes (issue #694; ``routers/documentation_template.py``).

Any member reads the template in force and its versions; only an Owner sets
it, and a template outside the schema is a 422 that names the field. Once
set, a Viewer's DOCX export is drawn with it, and the export's manifest names
the template's version and the sha256 the backend computed.
"""

import io

import pytest
from docx import Document
from factories import enforcement  # noqa: F401 - the fixture, by name
from factories import member_headers as _member
from services.planning.project_docs import doc_template
from test_documentation_export_router import _stored
from test_documentation_router import _company
from test_project_docs_template import GOOD


@pytest.mark.usefixtures("enforcement")
def test_an_owner_sets_the_template_and_a_viewer_reads_it(sqlite_session, test_client):
    company, other = _company(sqlite_session), _company(sqlite_session)
    owner = _member(sqlite_session, company.id, "Owner")
    manager = _member(sqlite_session, company.id, "Manager")
    viewer = _member(sqlite_session, company.id, "Viewer")
    outsider = _member(sqlite_session, other.id, "Owner")
    url = f"/v1/companies/{company.id}/documentation/template"

    empty = test_client.get(url, headers=viewer)
    assert empty.status_code == 200, empty.text
    assert empty.json()["current"] is None
    assert empty.json()["schema"]["fonts"] == list(doc_template.FONTS)

    assert (
        test_client.put(url, json={"template": GOOD}, headers=manager).status_code
        == 403
    )
    assert test_client.put(
        url, json={"template": GOOD}, headers=outsider
    ).status_code in (403, 404)
    refused = test_client.put(
        url, json={"template": {**GOOD, "heading_colour": "#FFFF00"}}, headers=owner
    )
    assert refused.status_code == 422 and "heading_colour" in refused.json()["detail"]
    # A list where a name is expected is a 422 that names the field, not a 500.
    listed = test_client.put(
        url, json={"template": {**GOOD, "page_size": []}}, headers=owner
    )
    assert listed.status_code == 422 and "page_size" in listed.json()["detail"]

    got = test_client.put(url, json={"template": GOOD}, headers=owner)
    assert got.status_code == 200, got.text
    current = got.json()["current"]
    assert current["version"] == 1
    assert current["sha256"] == doc_template.digest(doc_template.normalize(GOOD))
    assert test_client.get(url, headers=viewer).json()["current"]["version"] == 1

    off = test_client.put(url, json={"template": None}, headers=owner)
    assert off.json()["current"] is None
    assert [v["version"] for v in off.json()["history"]] == [2, 1]


@pytest.mark.usefixtures("enforcement")
def test_an_empty_body_or_a_misspelt_key_never_turns_the_template_off(
    sqlite_session, test_client
):
    company = _company(sqlite_session)
    owner = _member(sqlite_session, company.id, "Owner")
    url = f"/v1/companies/{company.id}/documentation/template"
    assert (
        test_client.put(url, json={"template": GOOD}, headers=owner).status_code == 200
    )
    assert test_client.put(url, json={}, headers=owner).status_code == 422
    typo = test_client.put(url, json={"templat": None}, headers=owner)
    assert typo.status_code == 422
    state = test_client.get(url, headers=owner).json()
    assert state["current"]["version"] == 1 and len(state["history"]) == 1


@pytest.mark.usefixtures("enforcement")
def test_the_export_is_drawn_with_the_template_and_its_manifest_names_it(
    sqlite_session, test_client
):
    company = _company(sqlite_session)
    pack = _stored(sqlite_session, company)
    owner = _member(sqlite_session, company.id, "Owner")
    viewer = _member(sqlite_session, company.id, "Viewer")
    export_url = f"/v1/documentation/{pack.id}/export/docx"
    before = test_client.get(export_url, headers=viewer)
    assert before.status_code == 200, before.text

    put = test_client.put(
        f"/v1/companies/{company.id}/documentation/template",
        json={"template": GOOD},
        headers=owner,
    )
    sha256 = put.json()["current"]["sha256"]
    after = test_client.get(export_url, headers=viewer)
    assert after.status_code == 200
    assert after.headers["x-content-sha256"] != before.headers["x-content-sha256"]
    document = Document(io.BytesIO(after.content))
    assert document.paragraphs[0].text == "Acme Ingeniería S.A."
    footer = document.sections[-1].footer.paragraphs[0].text
    assert footer.startswith(company.company_name + " · v1 · 2026-11-19 · page ")

    assert after.headers["x-template-version"] == "1"
    assert before.headers["x-template-version"] == "0"

    # A new version and a company rename after the download: the manifest
    # pinned to the download's version still signs the downloaded bytes.
    test_client.put(
        f"/v1/companies/{company.id}/documentation/template",
        json={"template": {**GOOD, "page_size": "A4"}},
        headers=owner,
    )
    company.company_name = "Renamed {page}"
    sqlite_session.add(company)
    sqlite_session.commit()
    pinned = test_client.get(
        f"{export_url}/manifest?template_version=1", headers=viewer
    ).json()
    assert pinned["manifest"]["export"]["template"] == {
        "version": 1,
        "sha256": sha256,
        "project": put.json()["current"]["project"],
        "not_applied": [],
    }
    entry = next(
        f for f in pinned["manifest"]["files"] if f["path"].startswith("export/")
    )
    assert entry["sha256"] == after.headers["x-content-sha256"]
    assert entry["path"].endswith("-v1-t1.docx")
    again = test_client.get(f"{export_url}?template_version=1", headers=viewer)
    assert again.content == after.content
    # Version 0 is the export without a template; an unknown version a 404.
    none = test_client.get(f"{export_url}?template_version=0", headers=viewer)
    assert none.content == before.content
    missing = test_client.get(f"{export_url}?template_version=9", headers=viewer)
    assert missing.status_code == 404
    # Unpinned, the version in force draws it.
    latest = test_client.get(export_url, headers=viewer)
    assert latest.headers["x-template-version"] == "2"
