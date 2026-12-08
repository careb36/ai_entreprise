"""A documentation pack as a DOCX file, with python-docx (issue #694, phase 4).

``export.source_of`` gives the parsed pack; this module draws it with Word's
built-in styles (Title, Heading 1 to 3, List Bullet and List Number with
their levels, Quote, Table Grid) so a reader's own Word styles and its
navigation pane apply. Each document starts on a new page with a Heading 1;
the header row of every table repeats across pages; the document language is
set on the defaults so a screen reader and the spelling checker read Spanish
as Spanish.

With an organisation's template (``doc_template``) the page size and margins,
the body font and its size, the colour of the title, headings and table
header rows, and the organisation's name on the cover follow it; each
document is a section of its own whose page header and footer carry the
template's text, ``{page}`` as Word's PAGE field. The template's logo (the
PNG the backend re-encoded) opens the cover, with the organisation's name as
its alternative text. Every template field applies to DOCX
(``TEMPLATE_NOT_APPLIED`` is empty).

The bytes are reproducible: the core properties carry the pack's compile time,
and the zip is rewritten with one fixed timestamp per entry (python-docx
stamps each entry with the time of writing).

python-docx (MIT) and lxml (BSD) are imported only when a DOCX is rendered.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import UTC, datetime
from typing import Any

from services.planning.project_docs import doc_template
from services.planning.project_docs import export_markdown as md

RENDERER = "python-docx"
TEMPLATE_NOT_APPLIED: tuple[str, ...] = ()
HEADING_STYLES = ("Title", "Heading 1", "Heading 2", "Heading 3")
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
LIST_STYLES = {False: "List Bullet", True: "List Number"}
WORD_LANGUAGES = {"en": "en-GB", "es": "es-ES"}
# Characters XML 1.0 cannot carry; the sanitizer drops them already, this is
# the renderer's own guard.
_NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def unavailable_reason() -> str | None:
    try:
        import docx  # noqa: F401
    except ImportError as exc:  # pragma: no cover - the lock installs it
        return f"python-docx is not installed ({exc})"
    return None


def renderer_name() -> str:
    from importlib.metadata import version

    return f"{RENDERER} {version('python-docx')}"


def _text(value: str) -> str:
    return _NOT_XML.sub("", value)


def _runs(paragraph: Any, inlines: list[md.Inline], bold: bool = False) -> None:
    for kind, text in inlines:
        run = paragraph.add_run(_text(text))
        if kind in ("strong", "strong_em") or bold:
            run.bold = True
        if kind in ("em", "strong_em"):
            run.italic = True
        if kind == "code":
            run.style = "Code Char"


def _styles(document: Any, lang: str) -> None:
    from docx.enum.style import WD_STYLE_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    styles = document.styles
    code = styles.add_style("Code Block", WD_STYLE_TYPE.PARAGRAPH)
    code.base_style = styles["Normal"]
    code.font.name = "Courier New"
    code.font.size = Pt(8)
    code.paragraph_format.space_after = Pt(0)
    char = styles.add_style("Code Char", WD_STYLE_TYPE.CHARACTER)
    char.font.name = "Courier New"
    styles["Normal"].font.size = Pt(10)
    # The language on the document's run defaults.
    defaults = styles.element.find(qn("w:docDefaults"))
    rpr = defaults.find(qn("w:rPrDefault")).find(qn("w:rPr"))
    for old in rpr.findall(qn("w:lang")):
        rpr.remove(old)
    language = OxmlElement("w:lang")
    language.set(qn("w:val"), WORD_LANGUAGES.get(lang, lang))
    rpr.append(language)


def _repeat_header(row: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    header = OxmlElement("w:tblHeader")
    header.set(qn("w:val"), "true")
    row._tr.get_or_add_trPr().append(header)


def _shade(cell: Any, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill.lstrip("#"))
    cell._tc.get_or_add_tcPr().append(shading)


def _table(document: Any, table: md.Table, header_fill: str | None = None) -> None:
    grid = document.add_table(rows=1 + len(table.rows), cols=len(table.header))
    grid.style = "Table Grid"
    for row_index, cells in enumerate([table.header, *table.rows]):
        row = grid.rows[row_index]
        for cell, inlines in zip(row.cells, cells, strict=True):
            _runs(cell.paragraphs[0], inlines, bold=row_index == 0)
            if row_index == 0 and header_fill:
                _shade(cell, header_fill)
    _repeat_header(grid.rows[0])


def _list(document: Any, block: md.ListBlock, level: int = 1) -> None:
    style = LIST_STYLES[block.ordered] + (f" {level}" if level > 1 else "")
    for item in block.items:
        _runs(document.add_paragraph(style=style), item.inlines)
        for child in item.children:
            _list(document, child, min(level + 1, 3))


def _code(document: Any, block: md.Code, mermaid_label: str) -> None:
    if block.language == "mermaid":
        label = document.add_paragraph()
        label.add_run(_text(mermaid_label)).italic = True
    for line in block.text.split("\n"):
        document.add_paragraph(_text(line), style="Code Block")


def _blocks(
    document: Any,
    blocks: list[md.Block],
    mermaid_label: str,
    first_heading_breaks: bool,
    quoted: bool = False,
    header_fill: str | None = None,
) -> None:
    for index, block in enumerate(blocks):
        if isinstance(block, md.Heading):
            heading = document.add_heading(level=min(block.level, 9))
            _runs(heading, block.inlines)
            if index == 0 and first_heading_breaks and block.level == 1:
                heading.paragraph_format.page_break_before = True
        elif isinstance(block, md.Paragraph):
            style = "Quote" if quoted else None
            _runs(document.add_paragraph(style=style), block.inlines)
        elif isinstance(block, md.ListBlock):
            _list(document, block)
        elif isinstance(block, md.Table):
            _table(document, block, header_fill)
        elif isinstance(block, md.Quote):
            _blocks(
                document,
                block.blocks,
                mermaid_label,
                False,
                quoted=True,
                header_fill=header_fill,
            )
        elif isinstance(block, md.Code):
            _code(document, block, mermaid_label)


def _core(document: Any, source: Any) -> None:
    core = document.core_properties
    moment = _moment(source.compiled_at)
    core.title = source.title
    core.language = source.language
    core.author = "La Fabrique"
    core.last_modified_by = "La Fabrique"
    core.created = moment
    core.modified = moment
    core.last_printed = moment
    core.revision = 1
    core.identifier = source.identifier
    core.subject = ""
    core.keywords = ""
    core.comments = ""
    core.category = ""


def _moment(compiled_at: str) -> datetime:
    try:
        return datetime.strptime(compiled_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return datetime(1980, 1, 1, tzinfo=UTC)


def _fixed_zip(data: bytes) -> bytes:
    """The same entries in the same order, each with one fixed timestamp."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            entry = zipfile.ZipInfo(info.filename, date_time=ZIP_TIME)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            dst.writestr(entry, src.read(info.filename))
    return out.getvalue()


def _look(document: Any, template: dict[str, Any]) -> None:
    """Page, font and colours from the organisation's template."""
    from docx.shared import Mm, Pt, RGBColor

    section = document.sections[0]
    width, height = doc_template.PAGE_SIZES[template["page_size"]]
    section.page_width, section.page_height = Mm(width), Mm(height)
    margins = template["margins_mm"]
    section.top_margin = Mm(margins["top"])
    section.right_margin = Mm(margins["right"])
    section.bottom_margin = Mm(margins["bottom"])
    section.left_margin = Mm(margins["left"])
    styles = document.styles
    styles["Normal"].font.name = template["font_family"]
    styles["Normal"].font.size = Pt(template["font_size_pt"])
    colour = RGBColor.from_string(template["heading_colour"].lstrip("#"))
    for name in HEADING_STYLES:
        styles[name].font.name = template["font_family"]
        styles[name].font.color.rgb = colour


def _page_text(paragraph: Any, parts: tuple[str, ...]) -> None:
    """*parts* as runs with Word's PAGE field between each two.

    The parts come split already (``doc_template.page_parts``): the text in
    them is never searched for a placeholder again.
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for index, part in enumerate(parts):
        if index:
            field = OxmlElement("w:fldSimple")
            field.set(qn("w:instr"), "PAGE")
            run = OxmlElement("w:r")
            shown = OxmlElement("w:t")
            shown.text = "1"
            run.append(shown)
            field.append(run)
            paragraph._p.append(field)
        if part:
            paragraph.add_run(_text(part))


def _document_section(document: Any, doc: Any) -> None:
    """A new page and section for *doc*, with the template's header and footer."""
    from docx.enum.section import WD_SECTION

    section = document.add_section(WD_SECTION.NEW_PAGE)
    for part, text in ((section.header, doc.header), (section.footer, doc.footer)):
        part.is_linked_to_previous = False
        _page_text(part.paragraphs[0], text)


def _logo(document: Any, source: Any) -> None:
    """The template's logo first on the cover, with its text alternative."""
    from docx.oxml.ns import qn
    from docx.shared import Mm

    width, height = source.logo_mm
    run = document.add_paragraph().add_run()
    shape = run.add_picture(io.BytesIO(source.logo), width=Mm(width), height=Mm(height))
    # The alternative a screen reader reads (Word's Alt Text, ``descr``).
    properties = shape._inline.find(qn("wp:docPr"))
    properties.set("descr", _text(source.logo_alt))
    properties.set("name", "Logo")


def render(source: Any) -> bytes:
    """The pack (``export.Source``) as DOCX bytes."""
    from docx import Document

    template = source.template
    document = Document()
    _styles(document, source.language)
    if template:
        _look(document, template)
    _core(document, source)
    if source.logo:
        _logo(document, source)
    if template:
        organisation = document.add_paragraph(style="Subtitle")
        organisation.add_run(_text(template["organisation"]))
    document.add_paragraph(_text(source.title), style="Title")
    for label, value in source.cover:
        paragraph = document.add_paragraph()
        paragraph.add_run(_text(f"{label}: ")).bold = True
        paragraph.add_run(_text(value))
    document.add_paragraph(_text(source.note))
    document.add_heading(_text(source.contents_heading), level=1)
    for title in source.contents:
        document.add_paragraph(_text(title), style="List Bullet")
    for doc in source.documents:
        if template:
            _document_section(document, doc)
            _blocks(
                document,
                doc.blocks,
                source.mermaid_label,
                first_heading_breaks=False,
                header_fill=template["table_header_colour"],
            )
        else:
            _blocks(
                document, doc.blocks, source.mermaid_label, first_heading_breaks=True
            )
    buffer = io.BytesIO()
    document.save(buffer)
    return _fixed_zip(buffer.getvalue())
