"""An organisation's template for the documentation pack's export (issue #694;
``project_docs/doc_template.py``, ``project_docs/template_store.py``).

A template is data checked against a closed schema: an unknown field, a
placeholder outside the list, markup-shaped text or a colour that fails WCAG
2.1 AA contrast is refused. The backend computes its sha256 over the
normalised JSON. Versions live in the chained audit log; a row whose digest
does not match its template is not used. A template changes how the DOCX and
PDF look (page, font, colours, cover, references, order, and the DOCX header
and footer) and never a document's text; the same pack and template give the
same bytes, and no template gives the bytes exports had before.
"""

import io
import zipfile

import pytest
from models import Company
from models.audit import AuditLog
from services.planning.project_docs import doc_template, export_pdf
from services.planning.project_docs import export as exports
from services.planning.project_docs import pack_manifest as manifests
from services.planning.project_docs import template_store as store
from test_project_docs_export import _pack, needs_pdf

GOOD = {
    "organisation": "Acme Ingeniería S.A.",
    "reference_scheme": "ACME-PMO-{index}-v{version}",
    "page_size": "Letter",
    "margins_mm": {"top": 25, "right": 20, "bottom": 25, "left": 30},
    "font_family": "DejaVu Serif",
    "font_size_pt": 10.5,
    "heading_colour": "#1f3864",
    "table_header_colour": "#D9E2F3",
    "header": "{organisation} · {reference} · {document}",
    "footer": "{project} · v{version} · {date} · page {page}",
    "document_order": ["c4", "charter"],
}


def _template(raw=None, version=2):
    normalised = doc_template.normalize(raw or GOOD)
    return exports.Template(version, normalised, doc_template.digest(normalised))


def _docx_xml(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {
            n: z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml")
        }


# --- the schema ------------------------------------------------------------------


def test_a_template_is_normalised_with_its_defaults_and_hashed_by_the_backend():
    minimal = doc_template.normalize({"organisation": "  Acme  "})
    assert minimal["organisation"] == "Acme"
    assert minimal["page_size"] == "A4" and minimal["font_family"] == "DejaVu Sans"
    # The same rendering, the same digest, whatever the client spelled out.
    spelled = doc_template.normalize(
        {
            "organisation": "Acme",
            **{k: v for k, v in doc_template.DEFAULTS.items() if k != "organisation"},
        }
    )
    assert doc_template.digest(minimal) == doc_template.digest(spelled)
    full = doc_template.normalize(GOOD)
    assert full["heading_colour"] == "#1F3864"
    assert doc_template.digest(full) != doc_template.digest(minimal)
    assert doc_template.normalize(None) is None


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({}, "organisation is required"),
        ({"organisation": "A", "css": "x"}, "unknown template fields: css"),
        ({"organisation": "A", "logo_url": "https://x"}, "unknown template fields"),
        ({"organisation": "A", "header": "{secret}"}, "unknown placeholder {secret}"),
        ({"organisation": "A", "header": "{page"}, "unmatched brace"),
        (
            {"organisation": "A", "reference_scheme": "{document}"},
            "unknown placeholder",
        ),
        ({"organisation": "A\nB"}, "one line of plain text"),
        ({"organisation": "A\u202eB"}, "one line of plain text"),
        ({"organisation": "A" * 121}, "longer than 120"),
        ({"organisation": "A", "page_size": "A5"}, "page_size must be one of"),
        ({"organisation": "A", "font_family": "Comic Sans"}, "font_family"),
        ({"organisation": "A", "font_size_pt": 10.3}, "half points"),
        ({"organisation": "A", "font_size_pt": True}, "must be a number"),
        ({"organisation": "A", "margins_mm": {"top": 5}}, "top, right, bottom"),
        (
            {
                "organisation": "A",
                "margins_mm": {"top": 5, "right": 20, "bottom": 20, "left": 20},
            },
            "margins_mm.top must be from 10",
        ),
        ({"organisation": "A", "heading_colour": "red"}, "#RRGGBB"),
        ({"organisation": "A", "heading_colour": "#FFFF00"}, "contrast"),
        ({"organisation": "A", "table_header_colour": "#333333"}, "contrast"),
        ({"organisation": "A", "document_order": ["../x"]}, "document keys"),
        ({"organisation": "A", "document_order": ["a", "a"]}, "twice"),
        ([], "a template is an object"),
    ],
)
def test_a_template_outside_the_schema_is_refused_with_its_field(raw, message):
    with pytest.raises(
        doc_template.InvalidTemplate,
        match=message.replace("{", r"\{").replace("}", r"\}"),
    ):
        doc_template.normalize(raw)


def test_contrast_follows_wcag():
    assert doc_template.contrast("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert doc_template.contrast("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.01)


def test_placeholders_and_order_are_filled_by_the_backend():
    assert (
        doc_template.reference("R-{index}-{key}-v{version}", 3, "charter", 7)
        == "R-03-charter-v7"
    )
    assert doc_template.reference("", 1, "charter", 1) == ""
    # A value that looks like a placeholder is not filled again; {page} stays.
    assert (
        doc_template.fill("{document} {page}", {"document": "{version}"})
        == "{version} {page}"
    )
    assert doc_template.ordered(["a", "b", "c"], ["c", "x", "a"]) == ["c", "a", "b"]


# --- the store: versions in the audit chain --------------------------------------


def _company(session):
    company = Company(company_name="Template Co", autonomy_level=2)
    session.add(company)
    session.commit()
    return company


def test_versions_are_chained_audit_rows_and_the_newest_is_in_force(sqlite_session):
    company = _company(sqlite_session)
    assert store.current(sqlite_session, company.id) is None
    # Turning off what was never set records nothing.
    store.set_template(
        sqlite_session, company.id, None, by="o", user_id=1, token_id=None
    )
    assert store.history(sqlite_session, company.id) == []

    first = store.set_template(
        sqlite_session, company.id, GOOD, by="Owner One", user_id=1, token_id=None
    )
    assert first.version == 1 and first.sha256 == doc_template.digest(
        doc_template.normalize(GOOD)
    )
    assert first.chain_seq is not None and first.set_by == "human:Owner One"
    # The same template again records nothing.
    again = store.set_template(
        sqlite_session, company.id, dict(GOOD), by="o", user_id=1, token_id=None
    )
    assert again.audit_id == first.audit_id
    second = store.set_template(
        sqlite_session,
        company.id,
        {**GOOD, "page_size": "A4"},
        by="o",
        user_id=1,
        token_id=7,
    )
    assert (
        second.version == 2 and store.current(sqlite_session, company.id).version == 2
    )
    off = store.set_template(
        sqlite_session, company.id, None, by="o", user_id=1, token_id=None
    )
    assert off.version == 3 and off.template is None
    assert store.current(sqlite_session, company.id) is None
    assert [v.version for v in store.history(sqlite_session, company.id)] == [3, 2, 1]
    row = sqlite_session.get(AuditLog, second.audit_id)
    assert row.action == store.AUDIT_ACTION and row.details["token_id"] == 7


def test_a_row_whose_digest_does_not_match_its_template_is_not_used(sqlite_session):
    company = _company(sqlite_session)
    found = store.set_template(
        sqlite_session, company.id, GOOD, by="o", user_id=1, token_id=None
    )
    row = sqlite_session.get(AuditLog, found.audit_id)
    row.details = {
        **row.details,
        "template": {**row.details["template"], "organisation": "Evil"},
    }
    sqlite_session.add(row)
    sqlite_session.commit()
    assert store.current(sqlite_session, company.id) is None
    with pytest.raises(doc_template.InvalidTemplate):
        store.set_template(
            sqlite_session,
            company.id,
            {"organisation": "A", "css": "x"},
            by="o",
            user_id=1,
            token_id=None,
        )


# --- the export ------------------------------------------------------------------


def test_without_a_template_the_export_is_the_bytes_it_was():
    pack = _pack()
    assert (
        exports.export(pack, "docx").data
        == exports.export(pack, "docx", None, "P").data
    )
    assert exports.source_of(pack).template is None


def test_the_source_orders_documents_and_gives_each_its_reference_and_page_text():
    source = exports.source_of(_pack(), _template(), project="Tablero")
    assert [d.key for d in source.documents] == ["c4", "charter"]
    c4, charter = source.documents
    assert c4.reference == "ACME-PMO-01-v3" and charter.reference == "ACME-PMO-02-v3"
    assert (
        charter.header == "Acme Ingeniería S.A. · ACME-PMO-02-v3 · Acta de constitución"
    )
    assert charter.footer == "Tablero · v3 · 2026-11-19 · page {page}"
    assert source.contents[0] == "ACME-PMO-01-v3 · Diagramas de arquitectura (C4)"
    assert (
        "Plantilla de la organización (versión, sha256)",
        f"2 · {_template().sha256}",
    ) in source.cover
    # The documents' blocks are the stored Markdown's, untouched.
    plain = exports.source_of(_pack())
    assert {d.key: d.blocks for d in plain.documents} == {
        d.key: d.blocks for d in source.documents
    }


def test_the_docx_follows_the_template_and_keeps_every_document_text():
    template = _template()
    pack = _pack()
    rendered = exports.export(pack, "docx", template, "Tablero")
    assert rendered.data == exports.export(pack, "docx", template, "Tablero").data
    assert rendered.not_applied == [] and rendered.template == template
    xml = _docx_xml(rendered.data)
    body, styles = xml["word/document.xml"], xml["word/styles.xml"]
    assert "Acme Ingeniería S.A." in body
    # Letter in twentieths of a point, and the left margin of 30 mm.
    assert 'w:w="12240"' in body and 'w:h="15840"' in body and 'w:left="1701"' in body
    assert "DejaVu Serif" in styles and "1F3864" in styles
    assert 'w:fill="D9E2F3"' in body
    headers = " ".join(v for k, v in xml.items() if "/header" in k)
    footers = " ".join(v for k, v in xml.items() if "/footer" in k)
    assert "ACME-PMO-02-v3 · Acta de constitución" in headers
    assert (
        'w:instr="PAGE"' in footers and "Tablero · v3 · 2026-11-19 · page " in footers
    )
    plain = _docx_xml(exports.export(pack, "docx").data)["word/document.xml"]
    for text in (
        "REQ-1: Listar las tareas",
        "Para que la complete una persona.",
        "650dd345323fe236",
    ):
        assert text in plain and text in body
    assert rendered.sha256 != exports.export(pack, "docx").sha256


def test_the_pdf_css_takes_only_checked_values():
    css = export_pdf.template_css(doc_template.normalize(GOOD))
    assert "size: 215.9mm 279.4mm" in css and "margin: 25mm 20mm 25mm 30mm" in css
    assert '"DejaVu Serif", serif' in css and "#1F3864" in css and "#D9E2F3" in css
    source = exports.source_of(_pack(), _template(), "Tablero")
    html = export_pdf.html_of(source)
    assert '<p class="organisation">Acme Ingeniería S.A.</p>' in html
    assert "ACME-PMO-01-v3 · Diagramas de arquitectura (C4)" in html
    # The header and footer are not drawn in the PDF (PDF/UA-1), and say so.
    assert "page {page}" not in html and export_pdf.TEMPLATE_NOT_APPLIED == (
        "header",
        "footer",
    )


@needs_pdf
def test_the_pdf_with_a_template_is_reproducible_and_names_what_it_left_out():
    template, pack = _template(), _pack()
    first = exports.export(pack, "pdf", template, "Tablero")
    assert first.data == exports.export(pack, "pdf", template, "Tablero").data
    assert first.not_applied == ["header", "footer"]
    assert first.conformance == ["PDF/A-3b", "PDF/UA-1"]
    assert first.data != exports.export(pack, "pdf").data


def test_the_export_manifest_names_the_template_version_digest_and_what_was_left_out():
    template, pack = _template(), _pack()
    rendered = exports.export(pack, "docx", template, "Tablero")
    built = manifests.build_export(
        pack,
        fmt="docx",
        file_name=rendered.file_name,
        data=rendered.data,
        renderer=rendered.renderer,
        conformance=rendered.conformance,
        template={
            "version": 2,
            "sha256": template.sha256,
            "not_applied": ["footer", "header"],
        },
    )
    assert built["export"]["template"] == {
        "version": 2,
        "sha256": template.sha256,
        "not_applied": ["footer", "header"],
    }
    without = manifests.build_export(
        pack, fmt="docx", file_name="f", data=b"x", renderer="r", conformance=[]
    )
    assert "template" not in without["export"]
