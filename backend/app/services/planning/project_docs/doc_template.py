"""An organisation's template for exporting a documentation pack (issue #694).

``docs/archive/design/PROJECT_DOCUMENTATION.md``, "Organisation templates". A
template makes an export look like the organisation's own documents. It
changes presentation, never content:

- **What it may change.** The organisation's name on the cover, a document
  reference scheme, the page size and margins, the font and its size, the
  colour of headings and of table header rows, a page header and footer with
  fixed placeholders, the order of the documents in the export, and a logo
  on the cover, named by the sha256 of the PNG the backend re-encoded from
  an Owner's upload (``doc_logo``, ``logo_store``).
- **What it cannot reach.** Any document's text, tables, sources, citations,
  digests, claim marks, person sections, the "generated from records" note,
  which documents exist, or the language. The schema is closed: a field not
  listed in ``FIELDS`` is refused, and no field takes markup, a path, a URL or
  code. Placeholders are a fixed list, filled by the renderer.
- **Accessible by construction.** A heading colour must reach a contrast of
  4.5:1 on white and a table header colour 4.5:1 behind the body text (WCAG
  2.1, 1.4.3, level AA), so a template cannot make the PDF/UA-1 export
  unreadable. The fonts are the ones the backend image ships and embeds
  (PDF/A asks every font to be embedded).

``normalize`` returns the template with every default filled in, so two
templates that render the same have the same ``digest``: the sha256 the
backend computes over the canonical JSON. Nothing here trusts a digest the
client sends. ``logo`` is left out of the normalised template when there is
none, so a template saved before logos existed keeps its digest; whether
the digest names an uploaded logo of the company is ``template_store``'s
check, since this module reads no database.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from services.contracts import refusals
from services.planning.project_docs import doc_logo

SCHEMA_VERSION = 1

# Millimetres, portrait (ISO 216 and the North American sizes).
PAGE_SIZES: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
}
# The families the backend image installs (``fonts-dejavu-core``) and so can
# embed in a PDF/A; a DOCX names the same family.
FONTS = ("DejaVu Sans", "DejaVu Serif")
MARGIN_RANGE = (10, 50)
FONT_SIZE_RANGE = (8.0, 12.0)
BODY_TEXT = "#1B1B1B"
MIN_CONTRAST = 4.5

HEADER_PLACEHOLDERS = (
    "organisation",
    "project",
    "document",
    "reference",
    "version",
    "date",
    "page",
)
REFERENCE_PLACEHOLDERS = ("index", "key", "version")
MAX_ORDER = 64

DEFAULTS: dict[str, Any] = {
    "organisation": "",
    "reference_scheme": "",
    "page_size": "A4",
    "margins_mm": {"top": 18, "right": 16, "bottom": 18, "left": 16},
    "font_family": "DejaVu Sans",
    "font_size_pt": 9.5,
    "heading_colour": "#1B1B1B",
    "table_header_colour": "#ECECEC",
    "header": "",
    "footer": "",
    "document_order": [],
    "logo": "",
}
FIELDS = tuple(DEFAULTS)
LIMITS = {"organisation": 120, "reference_scheme": 80, "header": 160, "footer": 160}

_COLOUR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_KEY = re.compile(r"^[a-z0-9_]{1,64}$")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
# Control characters, the Unicode line and paragraph separators and the
# bidirectional overrides: a template's text is one plain line.
_NOT_PLAIN = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


class InvalidTemplate(ValueError):
    """A template the backend refuses; the message names the field."""


def _text(raw: Mapping[str, Any], field: str, allowed: tuple[str, ...] = ()) -> str:
    value = raw.get(field, DEFAULTS[field])
    if not isinstance(value, str):
        raise InvalidTemplate(refusals.say("field_text", field=field))
    value = value.strip()
    if len(value) > LIMITS[field]:
        raise InvalidTemplate(
            refusals.say("field_too_long", field=field, limit=LIMITS[field])
        )
    if _NOT_PLAIN.search(value):
        raise InvalidTemplate(refusals.say("field_one_line", field=field))
    names = _PLACEHOLDER.findall(value)
    for name in names:
        if name not in allowed:
            listed = ", ".join("{" + a + "}" for a in allowed) or "none"
            raise InvalidTemplate(
                refusals.say(
                    "field_placeholder",
                    field=field,
                    placeholder="{" + name + "}",
                    allowed=listed,
                )
            )
    if "{" in _PLACEHOLDER.sub("", value) or "}" in _PLACEHOLDER.sub("", value):
        raise InvalidTemplate(refusals.say("field_brace", field=field))
    return value


def _channel(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(colour: str) -> float:
    """The relative luminance of ``#RRGGBB`` (WCAG 2.1)."""
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(left: str, right: str) -> float:
    """The contrast ratio of two ``#RRGGBB`` colours (WCAG 2.1), from 1 to 21."""
    a, b = sorted((luminance(left), luminance(right)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def _colour(raw: Mapping[str, Any], field: str, against: str) -> str:
    value = raw.get(field, DEFAULTS[field])
    if not isinstance(value, str) or not _COLOUR.match(value):
        raise InvalidTemplate(refusals.say("field_colour", field=field))
    value = value.upper()
    ratio = contrast(value, against)
    if ratio < MIN_CONTRAST:
        raise InvalidTemplate(
            refusals.say(
                "field_contrast",
                field=field,
                value=value,
                ratio=f"{ratio:.2f}",
                against=against,
                minimum=MIN_CONTRAST,
            )
        )
    return value


def _margins(raw: Mapping[str, Any]) -> dict[str, int]:
    value = raw.get("margins_mm", DEFAULTS["margins_mm"])
    if not isinstance(value, Mapping) or set(value) != {
        "top",
        "right",
        "bottom",
        "left",
    }:
        raise InvalidTemplate(refusals.say("margins_missing"))
    out = {}
    low, high = MARGIN_RANGE
    for side in ("top", "right", "bottom", "left"):
        number = value[side]
        if isinstance(number, bool) or not isinstance(number, int):
            raise InvalidTemplate(
                refusals.say("field_millimetres", field=f"margins_mm.{side}")
            )
        if not low <= number <= high:
            raise InvalidTemplate(
                refusals.say(
                    "field_from",
                    field=f"margins_mm.{side}",
                    minimum=low,
                    maximum=high,
                )
            )
        out[side] = number
    return out


def _font_size(raw: Mapping[str, Any]) -> float:
    value = raw.get("font_size_pt", DEFAULTS["font_size_pt"])
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise InvalidTemplate(refusals.say("field_number", field="font_size_pt"))
    low, high = FONT_SIZE_RANGE
    if not low <= value <= high or (value * 2) != int(value * 2):
        raise InvalidTemplate(
            refusals.say("font_size_range", minimum=f"{low:g}", maximum=f"{high:g}")
        )
    return float(value)


def _order(raw: Mapping[str, Any]) -> list[str]:
    value = raw.get("document_order", DEFAULTS["document_order"])
    if not isinstance(value, list) or len(value) > MAX_ORDER:
        raise InvalidTemplate(
            refusals.say("field_list", field="document_order", limit=MAX_ORDER)
        )
    out: list[str] = []
    for key in value:
        if not isinstance(key, str) or not _KEY.match(key):
            raise InvalidTemplate(refusals.say("document_order_keys"))
        if key in out:
            raise InvalidTemplate(refusals.say("document_order_twice", key=key))
        out.append(key)
    return out


def _logo(raw: Mapping[str, Any]) -> str:
    value = raw.get("logo", DEFAULTS["logo"])
    if not isinstance(value, str) or not (value == "" or doc_logo.SHA256.match(value)):
        raise InvalidTemplate(refusals.say("template_logo_sha"))
    return value


def normalize(raw: Any) -> dict[str, Any] | None:
    """The template with its defaults, checked; None for none. Raises ``InvalidTemplate``."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise InvalidTemplate("a template is an object")
    unknown = sorted(set(raw) - set(FIELDS))
    if unknown:
        raise InvalidTemplate(f"unknown template fields: {', '.join(unknown)}")
    organisation = _text(raw, "organisation")
    if not organisation:
        raise InvalidTemplate(refusals.say("field_required", field="organisation"))
    page_size = raw.get("page_size", DEFAULTS["page_size"])
    # The type first: a list or an object is unhashable, and a lookup would
    # raise TypeError (a 500) instead of naming the field.
    if not isinstance(page_size, str) or page_size not in PAGE_SIZES:
        raise InvalidTemplate(
            refusals.say("field_choice", field="page_size", allowed=PAGE_SIZES)
        )
    font = raw.get("font_family", DEFAULTS["font_family"])
    if not isinstance(font, str) or font not in FONTS:
        raise InvalidTemplate(
            refusals.say("field_choice", field="font_family", allowed=FONTS)
        )
    out = {
        "organisation": organisation,
        "reference_scheme": _text(raw, "reference_scheme", REFERENCE_PLACEHOLDERS),
        "page_size": page_size,
        "margins_mm": _margins(raw),
        "font_family": font,
        "font_size_pt": _font_size(raw),
        "heading_colour": _colour(raw, "heading_colour", "#FFFFFF"),
        "table_header_colour": _colour(raw, "table_header_colour", BODY_TEXT),
        "header": _text(raw, "header", HEADER_PLACEHOLDERS),
        "footer": _text(raw, "footer", HEADER_PLACEHOLDERS),
        "document_order": _order(raw),
    }
    logo = _logo(raw)
    if logo:
        out["logo"] = logo
    return out


def canonical(template: Mapping[str, Any] | None) -> bytes:
    return json.dumps(
        {"schema": SCHEMA_VERSION, "template": template},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def digest(template: Mapping[str, Any] | None) -> str:
    """The sha256 the backend computes over the normalised template."""
    return hashlib.sha256(canonical(template)).hexdigest()


def fill(text: str, values: Mapping[str, str]) -> str:
    """*text* with each known placeholder replaced; ``{page}`` is left for the renderer."""

    def one(match: re.Match[str]) -> str:
        name = match.group(1)
        if name == "page" or name not in values:
            return match.group(0)
        return values[name]

    return _PLACEHOLDER.sub(one, text)


def page_parts(text: str, values: Mapping[str, str]) -> tuple[str, ...]:
    """*text* as the filled runs between its ``{page}`` placeholders.

    The template is split on ``{page}`` before anything is filled in, so a
    value that holds the characters ``{page}`` (a company named so) stays
    text and never becomes a page number. The renderer puts a page field
    between consecutive parts; empty text gives no parts.
    """
    if not text:
        return ()
    return tuple(fill(part, values) for part in text.split("{page}"))


def ordered(keys: list[str], order: list[str]) -> list[str]:
    """*keys* with those *order* names first, in its order, then the rest as they were."""
    first = [k for k in order if k in keys]
    return first + [k for k in keys if k not in first]


def reference(scheme: str, index: int, key: str, version: int) -> str:
    """The document reference *scheme* gives the document at *index* (from 1)."""
    if not scheme:
        return ""
    return fill(scheme, {"index": f"{index:02d}", "key": key, "version": str(version)})
