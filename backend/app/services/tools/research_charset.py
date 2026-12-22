"""The character encoding of a fetched page: which one, and its text.

``research__fetch`` used to read every page as UTF-8 with replacement
characters, so a GBK, Shift_JIS or Windows-1252 page reached the model as
mojibake nobody saw. ``decode_page`` reads the bytes under the encoding the
page declares, in the order of the WHATWG Encoding Standard's *decode* and
the HTML standard's encoding sniffing:

1. a byte order mark (UTF-8, UTF-16LE, UTF-16BE), which wins over any label;
2. the ``charset`` parameter of ``Content-Type`` (RFC 9110, section 8.3);
3. for HTML, a ``<meta charset>`` or ``<meta http-equiv="Content-Type">`` in
   the first 1024 bytes (the HTML prescan's window);
4. UTF-8 when nothing is declared.

A label is resolved by the Encoding Standard's table (``LABELS``: ASCII and
ISO-8859-1 are Windows-1252, GB2312 and GBK are GB18030, Shift_JIS is
Windows-31J), onto Python's own codecs; no dependency. A declaration that is
unknown, or names an encoding whose bytes do not decode, fails the fetch with
``CharsetError`` naming why: the text is context for the model, never
evidence, and a page of substituted characters is worse context than a named
refusal the model can act on (another source, another URL). The one recovery
is DeepSeek Harness's (MIT, note "Malformed charset recovery prefers UTF-8"):
a malformed list such as ``utf-8,gbk`` decodes as strict UTF-8 when one of
its labels is UTF-8, and fails like any other when the bytes are not.

A body cut at ``RESEARCH_FETCH_MAX_BYTES`` may end inside a character; that
incomplete tail is dropped, never replaced.
"""

from __future__ import annotations

import codecs
import re

from services.tools.research_registries import ResearchError

UTF8 = "UTF-8"
# The Encoding Standard's encodings (name -> Python codec, labels). The
# "replacement" encoding's labels and x-user-defined are refused (no text).
_TABLE: dict[str, tuple[str, str]] = {
    "UTF-8": (
        "utf-8",
        "unicode-1-1-utf-8 unicode11utf8 unicode20utf8 utf-8 utf8 x-unicode20utf8",
    ),
    "IBM866": ("cp866", "866 cp866 csibm866 ibm866"),
    "ISO-8859-2": (
        "iso8859_2",
        (
            "csisolatin2 iso-8859-2 iso-ir-101 iso8859-2 iso88592 iso_8859-2 "
            "iso_8859-2:1987 l2 latin2"
        ),
    ),
    "ISO-8859-3": (
        "iso8859_3",
        (
            "csisolatin3 iso-8859-3 iso-ir-109 iso8859-3 iso88593 iso_8859-3 "
            "iso_8859-3:1988 l3 latin3"
        ),
    ),
    "ISO-8859-4": (
        "iso8859_4",
        (
            "csisolatin4 iso-8859-4 iso-ir-110 iso8859-4 iso88594 iso_8859-4 "
            "iso_8859-4:1988 l4 latin4"
        ),
    ),
    "ISO-8859-5": (
        "iso8859_5",
        (
            "csisolatincyrillic cyrillic iso-8859-5 iso-ir-144 iso8859-5 iso88595 "
            "iso_8859-5 iso_8859-5:1988"
        ),
    ),
    "ISO-8859-6": (
        "iso8859_6",
        (
            "arabic asmo-708 csiso88596e csiso88596i csisolatinarabic ecma-114 "
            "iso-8859-6 iso-8859-6-e iso-8859-6-i iso-ir-127 iso8859-6 iso88596 "
            "iso_8859-6 iso_8859-6:1987"
        ),
    ),
    "ISO-8859-7": (
        "iso8859_7",
        (
            "csisolatingreek ecma-118 elot_928 greek greek8 iso-8859-7 iso-ir-126 "
            "iso8859-7 iso88597 iso_8859-7 iso_8859-7:1987 sun_eu_greek"
        ),
    ),
    "ISO-8859-8": (
        "iso8859_8",
        (
            "csiso88598e csisolatinhebrew hebrew iso-8859-8 iso-8859-8-e iso-ir-138 "
            "iso8859-8 iso88598 iso_8859-8 iso_8859-8:1988 visual"
        ),
    ),
    "ISO-8859-8-I": ("iso8859_8", "csiso88598i iso-8859-8-i logical"),
    "ISO-8859-10": (
        "iso8859_10",
        "csisolatin6 iso-8859-10 iso-ir-157 iso8859-10 iso885910 l6 latin6",
    ),
    "ISO-8859-13": ("iso8859_13", "iso-8859-13 iso8859-13 iso885913"),
    "ISO-8859-14": ("iso8859_14", "iso-8859-14 iso8859-14 iso885914"),
    "ISO-8859-15": (
        "iso8859_15",
        "csisolatin9 iso-8859-15 iso8859-15 iso885915 iso_8859-15 l9",
    ),
    "ISO-8859-16": ("iso8859_16", "iso-8859-16"),
    "KOI8-R": ("koi8_r", "cskoi8r koi koi8 koi8-r koi8_r"),
    "KOI8-U": ("koi8_u", "koi8-ru koi8-u"),
    "macintosh": ("mac_roman", "csmacintosh mac macintosh x-mac-roman"),
    "windows-874": (
        "cp874",
        "dos-874 iso-8859-11 iso8859-11 iso885911 tis-620 windows-874",
    ),
    "windows-1250": ("cp1250", "cp1250 windows-1250 x-cp1250"),
    "windows-1251": ("cp1251", "cp1251 windows-1251 x-cp1251"),
    "windows-1252": (
        "cp1252",
        (
            "ansi_x3.4-1968 ascii cp1252 cp819 csisolatin1 ibm819 iso-8859-1 "
            "iso-ir-100 iso8859-1 iso88591 iso_8859-1 iso_8859-1:1987 l1 latin1 "
            "us-ascii windows-1252 x-cp1252"
        ),
    ),
    "windows-1253": ("cp1253", "cp1253 windows-1253 x-cp1253"),
    "windows-1254": (
        "cp1254",
        (
            "cp1254 csisolatin5 iso-8859-9 iso-ir-148 iso8859-9 iso88599 iso_8859-9 "
            "iso_8859-9:1989 l5 latin5 windows-1254 x-cp1254"
        ),
    ),
    "windows-1255": ("cp1255", "cp1255 windows-1255 x-cp1255"),
    "windows-1256": ("cp1256", "cp1256 windows-1256 x-cp1256"),
    "windows-1257": ("cp1257", "cp1257 windows-1257 x-cp1257"),
    "windows-1258": ("cp1258", "cp1258 windows-1258 x-cp1258"),
    "x-mac-cyrillic": ("mac_cyrillic", "x-mac-cyrillic x-mac-ukrainian"),
    "GBK": (
        "gb18030",
        (
            "chinese csgb2312 csiso58gb231280 gb2312 gb_2312 gb_2312-80 gbk "
            "iso-ir-58 x-gbk"
        ),
    ),
    "gb18030": ("gb18030", "gb18030"),
    "Big5": ("big5hkscs", "big5 big5-hkscs cn-big5 csbig5 x-x-big5"),
    "EUC-JP": ("euc_jp", "cseucpkdfmtjapanese euc-jp x-euc-jp"),
    "ISO-2022-JP": ("iso2022_jp", "csiso2022jp iso-2022-jp"),
    "Shift_JIS": (
        "cp932",
        "csshiftjis ms932 ms_kanji shift-jis shift_jis sjis windows-31j x-sjis",
    ),
    "EUC-KR": (
        "cp949",
        (
            "cseuckr csksc56011987 euc-kr iso-ir-149 korean ks_c_5601-1987 "
            "ks_c_5601-1989 ksc5601 ksc_5601 windows-949"
        ),
    ),
    "UTF-16BE": ("utf-16-be", "unicodefffe utf-16be"),
    "UTF-16LE": (
        "utf-16-le",
        "csunicode iso-10646-ucs-2 ucs-2 unicode unicodefeff utf-16 utf-16le",
    ),
}
LABELS: dict[str, str] = {
    label: name for name, (_codec, labels) in _TABLE.items() for label in labels.split()
}
_BOMS = (
    (codecs.BOM_UTF8, UTF8),
    (codecs.BOM_UTF16_LE, "UTF-16LE"),
    (codecs.BOM_UTF16_BE, "UTF-16BE"),
)
PRESCAN_BYTES = 1024
_META = re.compile(
    rb"<meta\b[^>]*?\bcharset\s*=\s*[\"']?\s*([^\s\"'/>;]+)", re.IGNORECASE
)
_CHARSET_PARAM = re.compile(r";\s*charset\s*=\s*(\"[^\"]*\"|[^;]*)", re.IGNORECASE)
_WHERE = {
    "bom": "byte order mark",
    "header": "Content-Type header",
    "meta": "<meta> tag",
    "default": "default (nothing declared)",
}


class CharsetError(ResearchError):
    """The page declares an encoding that cannot be honoured."""


def resolve_label(label: str) -> str | None:
    """The Encoding Standard's *get an encoding*: the name, or None if unknown."""
    return LABELS.get(label.strip("\t\n\f\r ").lower())


def header_label(content_type: str) -> str | None:
    """The ``charset`` parameter of a ``Content-Type`` value (RFC 9110 8.3), unquoted."""
    match = _CHARSET_PARAM.search(content_type or "")
    if not match:
        return None
    return match.group(1).strip().strip('"').strip() or None


def meta_label(data: bytes) -> str | None:
    """The charset a ``<meta>`` in the HTML prescan window declares, if any."""
    match = _META.search(data[:PRESCAN_BYTES])
    return match.group(1).decode("ascii", "replace") if match else None


def _declared(label: str, where: str) -> str:
    name = resolve_label(label)
    if name is not None and name in ("UTF-16LE", "UTF-16BE") and where == "meta":
        return UTF8  # HTML: a meta that says UTF-16 was read as ASCII, so UTF-8.
    if name is not None:
        return name
    # DeepSeek Harness's recovery: a malformed list that names UTF-8 is UTF-8.
    parts = [p for p in re.split(r"[,\s]+", label) if p]
    if len(parts) > 1 and any(resolve_label(p) == UTF8 for p in parts):
        return UTF8
    raise CharsetError(
        f"The page declares charset {label[:60]!r} in its {_WHERE[where]}, "
        "an encoding this fetch does not know; its text was not read."
    )


def detect(data: bytes, content_type: str) -> tuple[str, str]:
    """The encoding of *data* and where it came from: bom, header, meta or default."""
    for bom, name in _BOMS:
        if data.startswith(bom):
            return name, "bom"
    label = header_label(content_type)
    if label:
        return _declared(label, "header"), "header"
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind.startswith("text/html") or kind == "application/xhtml+xml" or not kind:
        label = meta_label(data)
        if label:
            return _declared(label, "meta"), "meta"
    return UTF8, "default"


def decode_page(data: bytes, content_type: str, cut: bool) -> tuple[str, str, str]:
    """``(text, encoding, source)``; strict, an incomplete tail dropped if *cut*."""
    name, source = detect(data, content_type)
    codec = _TABLE[name][0]
    for bom, bom_name in _BOMS:
        if source == "bom" and bom_name == name:
            data = data[len(bom) :]
            break
    decoder = codecs.getincrementaldecoder(codec)(errors="strict")
    try:
        text = decoder.decode(data, final=not cut)
    except UnicodeDecodeError as exc:
        raise CharsetError(
            f"The page's bytes are not {name} (from its {_WHERE[source]}): "
            f"byte {exc.start} does not decode; its text was not read."
        ) from exc
    return text, name, source
