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

    manifest = test_client.get(f"{export_url}/manifest", headers=viewer).json()
    assert manifest["manifest"]["export"]["template"] == {
        "version": 1,
        "sha256": sha256,
        "not_applied": [],
    }
    entry = next(
        f for f in manifest["manifest"]["files"] if f["path"].startswith("export/")
    )
    assert entry["sha256"] == after.headers["x-content-sha256"]
