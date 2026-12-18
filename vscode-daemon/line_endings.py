"""A text file's own line endings and byte order mark, kept through an edit.

Ported from DeepSeek Harness (``packages/util/file-operations/src/index.ts``,
``normalize``, ``crlfOf`` and ``restore``; MIT, Copyright (c) 2026
DeepSeek): an edit matches the model's text against the file with its line
endings made ``\\n``, and the result is stored back in the file's own style.
A file checked out by Git for Windows with ``core.autocrlf=true`` has CRLF
endings, while a model writes ``\\n``: matched byte for byte, every
multi-line search failed, a line-range edit left mixed endings, and a
delivery rewrote the whole file with ``\\n`` (its diff showed every line).

- The style is CRLF when ``\\r\\n`` ends more of the file's lines than a lone
  ``\\n`` does: ``newline_of``, the rule ``git_resolve`` applies to a
  conflict region. Writing it back gives every line that style, so a file
  that mixed both comes out in its dominant one.
- A UTF-8 byte order mark is taken off before matching and checking (Python's
  ``compile`` and ``json.loads`` refuse ``U+FEFF``) and put back on write.
"""

from __future__ import annotations

from dataclasses import dataclass

BOM = "\ufeff"


def newline_of(text: str) -> str:
    """``\\r\\n`` when most of *text*'s line endings are ``\\r\\n``, else ``\\n``."""
    crlf = text.count("\r\n")
    return "\r\n" if crlf and crlf * 2 > text.count("\n") else "\n"


def normalize(text: str) -> str:
    """*text* with each ``\\r\\n`` made ``\\n``."""
    return text.replace("\r\n", "\n")


def restore(text: str, newline: str) -> str:
    """*text* with every line ending in *newline*."""
    text = normalize(text)
    return text.replace("\n", "\r\n") if newline == "\r\n" else text


@dataclass(frozen=True)
class Style:
    """How a file stores its text: its line ending and whether it starts with a BOM."""

    newline: str = "\n"
    bom: bool = False

    def write(self, text: str) -> str:
        """*text* (``\\n`` endings, no BOM) in this style."""
        return (BOM if self.bom else "") + restore(text, self.newline)


def split(raw: str) -> tuple[str, Style]:
    """The text of *raw* with ``\\n`` endings and no BOM, and the style it had."""
    bom = raw.startswith(BOM)
    body = raw[1:] if bom else raw
    return normalize(body), Style(newline_of(body), bom)


def strip_bom(text: str) -> str:
    return text[1:] if text.startswith(BOM) else text


def keep_style(previous: str | None, content: str) -> str:
    """A whole file's new *content* in the style of the text it replaces.

    Only what *content* leaves open: content with a ``\\r`` already chose its
    line endings and keeps them, content starting with a BOM keeps it; a new
    file (``previous`` ``None``) is written as given."""
    if previous is None:
        return content
    _, style = split(previous)
    if "\r" not in content and style.newline == "\r\n":
        content = restore(content, "\r\n")
    if style.bom and not content.startswith(BOM):
        content = BOM + content
    return content
