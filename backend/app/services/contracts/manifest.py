"""The file manifest of a deliverable: which files an agent's answer declares.

An agent writes each file as a fenced block whose info string carries
``path=<relative path>``; a block marked ``edit`` carries SEARCH/REPLACE
edits instead (``edit_blocks``). The task worker sends what this module reads
to the daemon, and the evidence (the Verifier, the standards check, the
acceptance guard) reads the same manifest back from the stored artifact, so
the shape lives here, apart from both (ADR 0013). Pure: no I/O, no decision.
"""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

from services.contracts import edit_blocks

ALLOWED_ARTIFACT_EXTENSIONS = {
    ".md",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".css",
    ".scss",
    ".html",
    ".sql",
    ".sh",
    ".go",
    ".java",
    ".kt",
    ".rs",
    ".rb",
    ".php",
    ".cs",
    ".vue",
    ".svelte",
    ".xml",
    ".ini",
    ".cfg",
    ".graphql",
}

# Fenced block whose info string carries ``path=<relative path>``, e.g.
# ```python path=src/auth/login.py
MANIFEST_BLOCK = re.compile(
    r"^```(?P<info>[^\n`]*\bpath=[^\n`]*)\n(?P<body>.*?)^```[ \t]*$",
    flags=re.DOTALL | re.MULTILINE,
)
_MANIFEST_PATH = re.compile(r"""\bpath=(?:"([^"]+)"|'([^']+)'|(\S+))""")


def sanitize_relative_path(path: str) -> str | None:
    """Normalize a relative path and reject unsafe values."""
    p = (path or "").strip().replace("\\", "/")
    if not p or p.startswith("/") or ".." in p.split("/"):
        return None
    return p


def _sha256_text(content: str) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def parse_file_manifest(deliverable: str) -> list[dict[str, str]]:
    """
    Extract the files an agent declared with ```` ```<lang> path=<file> ```` blocks.

    Each block becomes one ``{"path", "content"}`` entry (plus ``edits`` when marked ``edit``).
    Unsafe paths (absolute, ``..``) and disallowed extensions are dropped.  When
    the same path appears twice the last block wins, keeping the position of
    the first.  Returns ``[]`` when the answer declares no files.
    """
    files: dict[str, dict] = {}
    for block in MANIFEST_BLOCK.finditer(deliverable or ""):
        match = _MANIFEST_PATH.search(block.group("info"))
        if not match:
            continue
        rel = sanitize_relative_path(next(g for g in match.groups() if g))
        if not rel:
            continue
        if os.path.splitext(rel)[1].lower() not in ALLOWED_ARTIFACT_EXTENSIONS:
            continue
        files[rel] = {"path": rel, "content": block.group("body")}
        flagged, body = edit_blocks.split_flag_line(block.group("body"))
        if edit_blocks.is_flag_only(block.group("body")):
            # Only an ``edit`` marker: the edits, if any, are in the next
            # pathless block; never written over the file (run 19, task 20).
            edits, _ = edit_blocks.following_edits(deliverable[block.end() :])
            files[rel]["edits"] = edits
            files[rel]["content"] = "\n".join(
                f"<<<<<<< SEARCH\n{e['search']}=======\n{e['replace']}>>>>>>> REPLACE"
                for e in edits
            )
        elif flagged or edit_blocks.is_edit_block(block.group("info"), match):
            files[rel]["edits"] = edit_blocks.parse(body)
        elif edits := edit_blocks.parse(body):
            # Only well-formed SEARCH/REPLACE edits and nothing else, the
            # ``edit`` flag left out: no whole file is made of edits alone,
            # and written as one it would never parse (run 9, task 56).
            files[rel]["edits"] = edits
    return list(files.values())


def expected_hashes(targets: list[dict[str, Any]]) -> dict[str, str]:
    """The sha256 of what was sent; none for an edit, whose result only the daemon knows."""
    return {t["path"]: _sha256_text(t["content"]) for t in targets if "edits" not in t}


# A fence line: three backticks at the start of a line, with its info string.
_FENCE_LINE = re.compile(r"^```(?P<info>[^\n`]*)$", flags=re.MULTILINE)

TRUNCATED_BLOCK_NOTE = (
    "[The reply was cut off inside the block for {path}; that file was not "
    "written. Deliver it again with edit blocks, or in a shorter reply.]"
)


def close_unterminated_block(text: str) -> tuple[str, str | None]:
    """The reply with a fence left open at its end settled, and the path of a
    file block that was cut off (``None`` when none was).

    A reply cut off inside a file block (``path=``) loses that block: closing
    it would write the file's first lines as the whole file. In the #780
    rerun a Developer retyped a 409-line test file, its reply stopped at line
    58, and the closed block replaced the file. The block is dropped and a
    note says which file was not written. A fence left open outside a file
    block (prose, an example) is closed, as before.
    """
    opened: re.Match[str] | None = None
    for fence in _FENCE_LINE.finditer(text):
        opened = None if opened is not None else fence
    if opened is None:
        return text, None
    path = _MANIFEST_PATH.search(opened.group("info"))
    if not path:
        return f"{text}\n```", None
    cut = next(g for g in path.groups() if g)
    head = text[: opened.start()].rstrip()
    note = TRUNCATED_BLOCK_NOTE.format(path=cut)
    return (f"{head}\n\n{note}" if head else note), cut
