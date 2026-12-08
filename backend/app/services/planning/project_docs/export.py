"""Exporting a stored documentation pack to DOCX and PDF (issue #694, phase 4).

``docs/archive/design/PROJECT_DOCUMENTATION.md``, "Export to DOCX and PDF" and the
decision of 2026-11-19: DOCX with python-docx, PDF with WeasyPrint as PDF/A-3b
(ISO 19005-3) declaring PDF/UA-1 (ISO 14289-1).

- **From the stored pack only.** The input is ``pack.documents`` as compiled,
  never anything the client sends: the same Markdown the repository gets,
  parsed by ``export_markdown`` (the pack's own subset). Citations, sources,
  claim marks, person sections and the person's statements are text and
  quotes in that Markdown, so they are carried as they are.
- **A cover page** names the pack, its version and status (a draft says so),
  its compile time, its inputs digest and the digest of the pack's manifest
  (``pack_manifest``), so a printed copy points back to the record.
- **The same bytes every time.** Both renderers fix every date to the pack's
  compile time and every identifier to the content, so an export of one pack
  in one status gives the same sha256, and the export's manifest
  (``pack_manifest.build_export``) can be checked against a file found later.
- **An organisation's template** (``doc_template``, the version in force from
  ``template_store``) changes presentation only: the cover's organisation, a
  reference per document, page size and margins, font, colours, header and
  footer, the documents' order and a logo on the cover (the PNG the backend
  re-encoded, ``doc_logo``; the caller hands its bytes in after checking
  their sha256). It reaches no document's text. The cover
  and the export's manifest name its version and sha256; without one the
  export is the same bytes as before templates existed.
- **Optional renderers degrade.** Each renderer's library is imported only
  when an export is asked for. A library or native library that is missing
  (WeasyPrint without Pango, for instance) makes that one format
  ``ExportUnavailable`` with a named reason; the backend and the other format
  keep working.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from models import DocumentationPack

from services.planning.project_docs import (
    doc_logo,
    doc_template,
    export_markdown,
    texts,
)
from services.planning.project_docs import pack_manifest as manifests
from services.planning.project_docs.pack import file_name

FORMATS = ("docx", "pdf")
MEDIA_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}
# What each format declares; ``docs/archive/design/PROJECT_DOCUMENTATION.md`` says
# which of it the tests verify and which is only declared.
CONFORMANCE = {"docx": [], "pdf": ["PDF/A-3b", "PDF/UA-1"]}

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "cover_title": "Project documentation pack",
        "version": "Pack version",
        "status": "Status",
        "language": "Language",
        "compiled_at": "Compiled at (UTC)",
        "inputs_sha256": "Inputs digest (sha256)",
        "manifest_sha256": "Pack manifest digest (sha256)",
        "template": "Organisation template (version, sha256)",
        "contents": "Contents",
        "note": "Exported by La Fabrique from the stored pack: the same documents, "
        "citations, claim marks and person sections as the Markdown in the "
        "repository. The sha256 of this file is listed in its export manifest.",
        "mermaid": "Diagram, as its Mermaid source (drawn in the app)",
        "status.draft": "Draft, not approved",
        "status.approved": "Approved",
        "status.superseded": "Superseded",
    },
    "es": {
        "cover_title": "Paquete de documentación del proyecto",
        "version": "Versión del paquete",
        "status": "Estado",
        "language": "Idioma",
        "compiled_at": "Compilado el (UTC)",
        "inputs_sha256": "Resumen de las entradas (sha256)",
        "manifest_sha256": "Resumen del manifiesto del paquete (sha256)",
        "template": "Plantilla de la organización (versión, sha256)",
        "contents": "Contenido",
        "note": "Exportado por La Fabrique desde el paquete guardado: los mismos "
        "documentos, citas, marcas de afirmación y secciones para una persona "
        "que el Markdown del repositorio. El sha256 de este archivo figura en "
        "su manifiesto de exportación.",
        "mermaid": "Diagrama, como su código Mermaid (se dibuja en la aplicación)",
        "status.draft": "Borrador, sin aprobar",
        "status.approved": "Aprobado",
        "status.superseded": "Reemplazado",
    },
}


class ExportUnavailable(Exception):
    """A format cannot be produced here; ``reason`` names why (a missing library)."""

    def __init__(self, fmt: str, reason: str) -> None:
        super().__init__(f"{fmt} export is unavailable: {reason}")
        self.format = fmt
        self.reason = reason


@dataclass(frozen=True)
class Document:
    """One document of the pack, parsed: its file name, title and blocks."""

    key: str
    title: str
    blocks: list[export_markdown.Block]
    # From the organisation's template, filled in. The header and footer are
    # the runs between page numbers (``doc_template.page_parts``), split
    # before filling so no filled value becomes a page field. Empty without
    # a template.
    reference: str = ""
    header: tuple[str, ...] = ()
    footer: tuple[str, ...] = ()


@dataclass(frozen=True)
class Source:
    """What a renderer gets: the cover and the documents, nothing else."""

    language: str
    title: str
    compiled_at: str
    cover: list[tuple[str, str]]
    contents_heading: str
    contents: list[str]
    note: str
    mermaid_label: str
    documents: list[Document]
    identifier: str
    # The organisation's template, normalised (``doc_template.normalize``),
    # and its version; None without one.
    template: dict[str, Any] | None = None
    template_version: int | None = None
    # The template's logo: the PNG, its size on the cover in millimetres and
    # its text alternative (the organisation's name). None without one.
    logo: bytes | None = None
    logo_mm: tuple[float, float] | None = None
    logo_alt: str = ""


@dataclass(frozen=True)
class Export:
    format: str
    data: bytes
    file_name: str
    media_type: str
    sha256: str
    renderer: str
    conformance: list[str]
    # The template drawn with, and the template fields this format leaves out.
    template: Template | None = None
    not_applied: list[str] | None = None


def labels(lang: str) -> dict[str, str]:
    return LABELS[texts.language(lang)]


def export_file_name(
    pack: DocumentationPack, fmt: str, template: Template | None = None
) -> str:
    """The file's name; with a template, its version too (``-t<n>``), so two
    exports of one pack in different templates never share a name."""
    suffix = f"-t{template.version}" if template is not None else ""
    return f"documentation-pack-{pack.id}-v{pack.version}{suffix}.{fmt}"


@dataclass(frozen=True)
class Template:
    """The template an export is drawn with: what ``template_store`` holds."""

    version: int
    template: dict[str, Any]
    sha256: str
    # The ``{project}`` value the version recorded when it was set: an export
    # depends on no company field that can change after it (issue #694).
    project: str = ""
    # The PNG the template's ``logo`` names, read by the caller from
    # ``logo_store.verified_png`` (its sha256 recomputed); None without one.
    logo: bytes | None = None


def _documents(
    pack: DocumentationPack,
    template: Template | None,
    compiled: str,
) -> list[Document]:
    stored = [d for d in pack.documents or [] if isinstance(d, dict)]
    if template is None:
        return [
            Document(
                str(d.get("key")),
                str(d.get("title") or file_name(str(d.get("key")))),
                export_markdown.parse(str(d.get("markdown") or "")),
            )
            for d in stored
        ]
    t = template.template
    by_key = {str(d.get("key")): d for d in stored}
    keys = doc_template.ordered(list(by_key), t["document_order"])
    out = []
    for index, key in enumerate(keys, start=1):
        doc = by_key[key]
        title = str(doc.get("title") or file_name(key))
        ref = doc_template.reference(t["reference_scheme"], index, key, pack.version)
        values = {
            "organisation": t["organisation"],
            "project": template.project,
            "document": title,
            "reference": ref,
            "version": str(pack.version),
            "date": compiled[:10],
        }
        out.append(
            Document(
                key,
                title,
                export_markdown.parse(str(doc.get("markdown") or "")),
                reference=ref,
                header=doc_template.page_parts(t["header"], values),
                footer=doc_template.page_parts(t["footer"], values),
            )
        )
    return out


def _logo_of(template: Template | None) -> bytes | None:
    """The logo to draw: the bytes given, only if they hash to the template's ``logo``."""
    named = (template.template.get("logo") or "") if template is not None else ""
    given = template.logo if template is not None else None
    if not named:
        return None
    if given is None or hashlib.sha256(given).hexdigest() != named:
        raise ValueError("the template names a logo whose bytes were not given")
    return given


def source_of(pack: DocumentationPack, template: Template | None = None) -> Source:
    """The stored pack as a renderer reads it: parsed documents and the cover.

    *template* changes presentation only. The export is a function of the
    pack and the template version alone, both immutable once stored.
    """
    lang = texts.language(pack.language)
    tr = labels(lang)
    built = manifests.build(pack)
    documents = _documents(pack, template, built["compiled_at"])
    manifest_sha256 = manifests.digest(built)
    status = str(pack.status or "draft")
    cover = [
        (tr["version"], str(pack.version)),
        (tr["status"], tr.get(f"status.{status}", status)),
        (tr["language"], lang),
        (tr["compiled_at"], built["compiled_at"]),
        (tr["inputs_sha256"], str(pack.inputs_sha256 or "")),
        (tr["manifest_sha256"], manifest_sha256),
    ]
    seed = f"{manifest_sha256}:{status}"
    if template is not None:
        cover.append((tr["template"], f"{template.version} · {template.sha256}"))
        seed = f"{seed}:{template.sha256}"
    logo = _logo_of(template)
    return Source(
        language=lang,
        title=f"{tr['cover_title']} {pack.version}",
        compiled_at=built["compiled_at"],
        cover=cover,
        contents_heading=tr["contents"],
        contents=[
            f"{d.reference} · {d.title}" if d.reference else d.title for d in documents
        ],
        note=tr["note"],
        mermaid_label=tr["mermaid"],
        documents=documents,
        # The file identifier: from the content, never random.
        identifier=hashlib.sha256(seed.encode()).hexdigest()[:32],
        template=template.template if template else None,
        template_version=template.version if template else None,
        logo=logo,
        logo_mm=doc_logo.display_mm(logo) if logo else None,
        logo_alt=template.template["organisation"] if logo and template else "",
    )


def availability() -> dict[str, dict[str, Any]]:
    """Whether each format can be produced here, and if not, why."""
    from services.planning.project_docs import export_docx, export_pdf

    out = {}
    for fmt, module in (("docx", export_docx), ("pdf", export_pdf)):
        reason = module.unavailable_reason()
        out[fmt] = {"available": reason is None, "reason": reason}
    return out


def export(
    pack: DocumentationPack,
    fmt: str,
    template: Template | None = None,
) -> Export:
    """Render *pack* as *fmt*; ``ExportUnavailable`` when its renderer is missing."""
    from services.planning.project_docs import export_docx, export_pdf

    if fmt not in FORMATS:
        raise ValueError(f"unknown export format: {fmt}")
    module = export_docx if fmt == "docx" else export_pdf
    reason = module.unavailable_reason()
    if reason is not None:
        raise ExportUnavailable(fmt, reason)
    data = module.render(source_of(pack, template))
    return Export(
        format=fmt,
        data=data,
        file_name=export_file_name(pack, fmt, template),
        media_type=MEDIA_TYPES[fmt],
        sha256=hashlib.sha256(data).hexdigest(),
        renderer=module.renderer_name(),
        conformance=list(CONFORMANCE[fmt]),
        template=template,
        not_applied=list(module.TEMPLATE_NOT_APPLIED) if template else None,
    )
