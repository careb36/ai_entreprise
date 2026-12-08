"""An organisation's logo on the documentation export's cover (issue #694;
``project_docs/doc_logo.py``, ``project_docs/logo_store.py``).

The backend never keeps or draws the uploaded bytes: it decodes a PNG or a
JPEG, bounded before decoding, and writes a new RGB PNG with no metadata,
whose sha256 it computes itself. A template names the logo by that digest;
an export draws it only after hashing the stored bytes again, with the
organisation's name as its text alternative, and the export's manifest
lists the logo's digest. A template without a logo keeps the digest it had
before logos existed.
"""

import base64
import hashlib
import io
import os
import re
import shutil
import subprocess
import zipfile

import pytest
from docx import Document
from factories import enforcement  # noqa: F401 - the fixture, by name
from factories import member_headers as _member
from models import DocumentationLogo
from models.audit import AuditLog
from PIL import Image, PngImagePlugin
from services.planning.project_docs import (
    doc_logo,
    doc_template,
    export_pdf,
    logo_store,
)
from services.planning.project_docs import export as exports
from services.planning.project_docs import template_store as store
from sqlmodel import select
from test_documentation_export_router import _stored
from test_documentation_router import _company
from test_project_docs_export import _pack, _pdf_text, needs_pdf
from test_project_docs_template import GOOD


def _image(fmt="PNG", size=(320, 120), mode="RGBA", **save) -> bytes:
    image = Image.new(mode, size, (200, 30, 30, 255) if mode == "RGBA" else None)
    out = io.BytesIO()
    image.save(out, format=fmt, **save)
    return out.getvalue()


def _logo() -> doc_logo.Logo:
    return doc_logo.reencode(_image())


def _with_logo(logo: doc_logo.Logo, version=3):
    template = doc_template.normalize({**GOOD, "logo": logo.sha256})
    return exports.Template(
        version,
        template,
        doc_template.digest(template),
        project="Tablero",
        logo=logo.png,
    )


# --- re-encoding -----------------------------------------------------------------


def test_a_png_is_re_encoded_without_its_metadata_and_hashed_by_the_backend():
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "<script>alert(1)</script>")
    raw = _image(pnginfo=info)
    logo = doc_logo.reencode(raw)
    assert logo.png != raw
    assert logo.sha256 == hashlib.sha256(logo.png).hexdigest()
    assert b"script" not in logo.png and b"tEXt" not in logo.png
    with Image.open(io.BytesIO(logo.png)) as decoded:
        assert decoded.format == "PNG" and decoded.mode == "RGB"
        assert decoded.size == (logo.width, logo.height) == (320, 120)
    # The same upload gives the same bytes and digest.
    assert doc_logo.reencode(raw) == logo


def test_a_jpeg_is_accepted_and_a_large_image_is_scaled_to_fit():
    logo = doc_logo.reencode(_image("JPEG", size=(1600, 400), mode="RGB"))
    assert (logo.width, logo.height) == (800, 200)
    assert doc_logo.png_size(logo.png) == (800, 200)
    assert doc_logo.display_mm(logo.png) == (60.0, 15.0)


def test_transparency_is_flattened_onto_white():
    clear = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    out = io.BytesIO()
    clear.save(out, format="PNG")
    logo = doc_logo.reencode(out.getvalue())
    with Image.open(io.BytesIO(logo.png)) as decoded:
        assert decoded.getpixel((10, 10)) == (255, 255, 255)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"", "empty"),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "PNG or a JPEG"),
        (b"GIF89a" + b"\0" * 64, "PNG or a JPEG"),
        (b"\x89PNG\r\n\x1a\n" + b"\0" * 64, "PNG or a JPEG"),
        (b"x" * (doc_logo.MAX_UPLOAD_BYTES + 1), "larger than"),
    ],
)
def test_anything_but_a_bounded_png_or_jpeg_is_refused(raw, message):
    with pytest.raises(doc_logo.InvalidLogo, match=message):
        doc_logo.reencode(raw)


def test_dimensions_are_refused_before_any_pixel_is_decoded():
    with pytest.raises(doc_logo.InvalidLogo, match="at most 4096"):
        doc_logo.reencode(_image(size=(5000, 20), mode="RGB"))
    with pytest.raises(doc_logo.InvalidLogo, match="at least 16"):
        doc_logo.reencode(_image(size=(8, 8), mode="RGB"))


def test_only_a_png_header_is_read_as_a_stored_logo():
    with pytest.raises(doc_logo.InvalidLogo):
        doc_logo.png_size(b"GIF89a" + b"\0" * 30)


# --- the template field ----------------------------------------------------------


def test_a_template_names_its_logo_by_digest_and_without_one_keeps_its_digest():
    before = doc_template.normalize(GOOD)
    assert "logo" not in before
    assert doc_template.digest(doc_template.normalize({**GOOD, "logo": ""})) == (
        doc_template.digest(before)
    )
    named = doc_template.normalize({**GOOD, "logo": "ab" * 32})
    assert named["logo"] == "ab" * 32
    assert doc_template.digest(named) != doc_template.digest(before)
    for bad in ("AB" * 32, "ab" * 31, "../logo.png", 7):
        with pytest.raises(doc_template.InvalidTemplate, match="logo"):
            doc_template.normalize({**GOOD, "logo": bad})


def test_a_template_may_name_only_a_logo_uploaded_for_its_company(sqlite_session):
    company, other = _company(sqlite_session), _company(sqlite_session)
    logo = _logo()
    row = logo_store.save(
        sqlite_session, other.id, logo, by="owner", user_id=None, token_id=None
    )
    raw = {**GOOD, "logo": logo.sha256}
    with pytest.raises(doc_template.InvalidTemplate, match="uploaded for this company"):
        store.set_template(
            sqlite_session, company.id, raw, by="o", user_id=None, token_id=None
        )
    assert row.company_id == other.id
    logo_store.save(
        sqlite_session, company.id, logo, by="owner", user_id=None, token_id=None
    )
    saved = store.set_template(
        sqlite_session, company.id, raw, by="o", user_id=None, token_id=None
    )
    assert saved.template["logo"] == logo.sha256


def test_the_same_logo_twice_is_one_row_and_one_audit_record(sqlite_session):
    company = _company(sqlite_session)
    logo = _logo()
    first = logo_store.save(
        sqlite_session, company.id, logo, by="owner", user_id=None, token_id=7
    )
    again = logo_store.save(
        sqlite_session, company.id, logo, by="owner", user_id=None, token_id=7
    )
    assert first.id == again.id
    rows = sqlite_session.exec(
        select(AuditLog).where(AuditLog.action == logo_store.AUDIT_ACTION)
    ).all()
    assert len(rows) == 1
    assert rows[0].details["sha256"] == logo.sha256
    assert rows[0].details["token_id"] == 7


def test_stored_bytes_that_no_longer_match_their_digest_are_not_returned(
    sqlite_session,
):
    company = _company(sqlite_session)
    logo = _logo()
    row = logo_store.save(
        sqlite_session, company.id, logo, by="owner", user_id=None, token_id=None
    )
    assert logo_store.verified_png(sqlite_session, company.id, logo.sha256) == (
        logo.png
    )
    row.data = logo.png + b"tampered"
    sqlite_session.add(row)
    sqlite_session.commit()
    assert logo_store.verified_png(sqlite_session, company.id, logo.sha256) is None
    assert logo_store.verified_png(sqlite_session, company.id, "not-hex") is None


# --- rendering -------------------------------------------------------------------


def test_the_docx_cover_opens_with_the_logo_and_its_alternative_text():
    logo = _logo()
    data = exports.export(_pack(), "docx", _with_logo(logo)).data
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        media = [n for n in z.namelist() if n.startswith("word/media/")]
        assert [z.read(n) for n in media] == [logo.png]
        body = z.read("word/document.xml").decode()
    assert re.search(r'<wp:docPr [^>]*descr="Acme Ingeniería S.A."', body)
    document = Document(io.BytesIO(data))
    assert document.paragraphs[1].text == "Acme Ingeniería S.A."
    # Reproducible, and different from the same template without a logo.
    assert exports.export(_pack(), "docx", _with_logo(logo)).data == data
    template = doc_template.normalize(GOOD)
    plain = exports.Template(3, template, doc_template.digest(template), "Tablero")
    assert exports.export(_pack(), "docx", plain).data != data


def test_a_template_naming_a_logo_never_draws_other_bytes():
    logo = _logo()
    swapped = _with_logo(logo)
    swapped = exports.Template(
        swapped.version,
        swapped.template,
        swapped.sha256,
        project=swapped.project,
        logo=_image(),
    )
    with pytest.raises(ValueError, match="logo"):
        exports.source_of(_pack(), swapped)


def test_the_pdf_html_names_only_the_logo_s_own_data_url():
    logo = _logo()
    html = export_pdf.html_of(exports.source_of(_pack(), _with_logo(logo)))
    assert f'src="{export_pdf.logo_url(logo.png)}"' in html
    assert 'alt="Acme Ingeniería S.A."' in html
    assert 'style="width: 53.33mm; height: 20mm"' in html


@needs_pdf
def test_the_pdf_draws_the_logo_as_a_tagged_figure_and_stays_reproducible():
    logo = _logo()
    template = _with_logo(logo)
    first = exports.export(_pack(), "pdf", template)
    assert first.data == exports.export(_pack(), "pdf", template).data
    text = _pdf_text(first.data)
    assert re.search(rb"/S\s*/Figure\b", text)
    assert re.search(rb"/Alt\s*[(<]", text)
    assert re.search(rb"/Subtype\s*/Image", text)
    assert b"/SMask" not in text
    # PDF/A allows no interpolated image (ISO 19005-3, 6.2.8).
    assert b"/Interpolate true" not in text and b"/Interpolate false" in text
    assert first.conformance == ["PDF/A-3b", "PDF/UA-1"]


@needs_pdf
def test_verapdf_passes_the_pdf_with_a_logo(tmp_path):
    command = os.environ.get("VERAPDF") or shutil.which("verapdf")
    if not command:
        pytest.skip("veraPDF is not installed here; the ISO validation did not run")
    target = tmp_path / "logo.pdf"
    target.write_bytes(exports.export(_pack(), "pdf", _with_logo(_logo())).data)
    for flavour in ("3b", "ua1"):
        result = subprocess.run(
            [command, "-f", flavour, "--format", "text", str(target)],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert re.search(r"^PASS ", result.stdout, re.MULTILINE), (
            flavour,
            result.stdout,
        )


# --- the routes ------------------------------------------------------------------


@pytest.mark.usefixtures("enforcement")
def test_an_owner_uploads_a_logo_names_it_and_the_export_and_manifest_carry_it(
    sqlite_session, test_client
):
    company = _company(sqlite_session)
    pack = _stored(sqlite_session, company)
    owner = _member(sqlite_session, company.id, "Owner")
    manager = _member(sqlite_session, company.id, "Manager")
    viewer = _member(sqlite_session, company.id, "Viewer")
    base = f"/v1/companies/{company.id}/documentation/template"
    body = {"image_base64": base64.b64encode(_image()).decode()}

    assert test_client.post(f"{base}/logo", json=body, headers=manager).status_code == (
        403
    )
    refused = test_client.post(
        f"{base}/logo", json={"image_base64": "bm90IGFuIGltYWdl"}, headers=owner
    )
    assert refused.status_code == 422 and "PNG or a JPEG" in refused.json()["detail"]
    assert (
        test_client.post(
            f"{base}/logo", json={"image_base64": "***"}, headers=owner
        ).status_code
        == 422
    )
    # A digest the client sends is not read: the answer is the backend's.
    up = test_client.post(
        f"{base}/logo", json={**body, "sha256": "00" * 32}, headers=owner
    )
    assert up.status_code == 200, up.text
    sha256 = up.json()["sha256"]
    stored = sqlite_session.exec(select(DocumentationLogo)).one()
    assert sha256 == hashlib.sha256(stored.data).hexdigest() != "00" * 32

    png = test_client.get(f"{base}/logo/{sha256}", headers=viewer)
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert png.content == stored.data
    assert test_client.get(f"{base}/logo/{'ef' * 32}", headers=viewer).status_code == (
        404
    )

    put = test_client.put(
        base, json={"template": {**GOOD, "logo": sha256}}, headers=owner
    )
    assert put.status_code == 200, put.text
    assert put.json()["current"]["template"]["logo"] == sha256
    unknown = test_client.put(
        base, json={"template": {**GOOD, "logo": "ef" * 32}}, headers=owner
    )
    assert unknown.status_code == 422

    export_url = f"/v1/documentation/{pack.id}/export/docx"
    got = test_client.get(export_url, headers=viewer)
    assert got.status_code == 200, got.text
    with zipfile.ZipFile(io.BytesIO(got.content)) as z:
        assert stored.data in [z.read(n) for n in z.namelist()]
    manifest = test_client.get(
        f"{export_url}/manifest?template_version=1", headers=viewer
    ).json()
    assert manifest["manifest"]["export"]["template"]["logo_sha256"] == sha256

    # Stored bytes that stop matching their digest are never drawn.
    stored.data = stored.data + b"x"
    sqlite_session.add(stored)
    sqlite_session.commit()
    assert test_client.get(export_url, headers=viewer).status_code == 409
    assert test_client.get(f"{base}/logo/{sha256}", headers=viewer).status_code == 404
