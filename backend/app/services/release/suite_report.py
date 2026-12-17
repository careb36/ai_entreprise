"""The JUnit report the daemon read back after a test run, decoded and parsed here (issue #781).

``workspace.execute`` with ``test_report`` (``vscode-daemon/junit_report.py``,
PROTOCOL.md §5.15) runs pytest with ``--junitxml`` at a path the daemon names
and sends the file's bytes, gzip-compressed and base64-encoded. The backend
decodes them, inflates at most ``MAX_REPORT_BYTES`` (a larger stream is
refused, not cut), computes the sha256 of what it inflated, and reads each
``<testcase>`` with ``expat``, refusing any document type, entity declaration
or external entity before anything is expanded (an "XML bomb"), as
``scripts/bench/junit_xml.py`` and ``vscode-daemon/document_text.py`` do.

A case's id is ``<classname>::<name>`` (pytest writes the module path, dotted,
and the class, as ``classname``), or ``<name>`` alone for a collection error,
which pytest writes with an empty class name. Its outcome is ``fail`` with a
``failure`` or ``error`` child, else ``skip`` with a ``skipped`` one, else
``pass``; an id written twice (a test whose teardown also failed) keeps the
worse outcome. Anything that cannot be read is a ``state`` and a ``reason``,
never an empty report: a missing or unreadable report proves nothing.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import zlib
from typing import Any

# Every DTD and entity is refused below, before expansion (see the docstring).
# nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
from xml.parsers import expat

MAX_REPORT_BYTES = 16 * 1024 * 1024  # As the daemon's own bound.
MAX_CASES = 200_000
MAX_ID_CHARS = 1000
PASS, FAIL, SKIP = "pass", "fail", "skip"
_RANK = {PASS: 0, SKIP: 1, FAIL: 2}
READ, UNREADABLE = "read", "unreadable"


class ReportError(ValueError):
    """The report is not a JUnit document this module accepts; the text says why."""


def _refuse(*_args: object) -> None:
    raise ReportError("a document type or entity declaration is not accepted")


def _inflate(field: dict[str, Any]) -> bytes:
    try:
        packed = base64.b64decode(field.get("content_gz_b64") or "", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ReportError("the report is not valid base64") from exc
    inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)  # gzip only
    try:
        data = inflater.decompress(packed, MAX_REPORT_BYTES + 1)
    except zlib.error as exc:
        raise ReportError("the report is not valid gzip") from exc
    if len(data) > MAX_REPORT_BYTES or inflater.unconsumed_tail:
        raise ReportError(f"the report inflates to more than {MAX_REPORT_BYTES} bytes")
    if not inflater.eof or inflater.unused_data:
        raise ReportError("the report is not one whole gzip stream")
    return data


def cases(data: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """``(outcomes, files)``: each case's outcome by id, and the ``file``
    attribute pytest's ``xunit1`` family writes, by id, when present."""
    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.UnparsedEntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse
    outcomes: dict[str, str] = {}
    files: dict[str, str] = {}
    stack: list[str] = []
    current: list[str] = []  # [id, outcome] of the open testcase

    def start(name: str, attrs: dict[str, str]) -> None:
        if name == "testcase":
            classname, test = attrs.get("classname", ""), attrs.get("name", "")
            case_id = (f"{classname}::{test}" if classname else test)[:MAX_ID_CHARS]
            if not case_id:
                raise ReportError("a testcase has neither a class name nor a name")
            current[:] = [case_id, PASS]
            if attrs.get("file"):
                files[case_id] = attrs["file"][:MAX_ID_CHARS]
        elif stack and stack[-1] == "testcase" and current:
            if name in ("failure", "error"):
                current[1] = FAIL
            elif name == "skipped" and current[1] == PASS:
                current[1] = SKIP
        stack.append(name)

    def end(name: str) -> None:
        stack.pop()
        if name == "testcase" and current:
            case_id, outcome = current
            if _RANK[outcome] >= _RANK[outcomes.get(case_id, PASS)]:
                outcomes[case_id] = outcome
            if len(outcomes) > MAX_CASES:
                raise ReportError(f"the report has more than {MAX_CASES} test cases")
            current.clear()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise ReportError(f"the report is not well-formed XML: {exc}") from exc
    return outcomes, files


def read(field: Any) -> dict[str, Any]:
    """The daemon's ``test_report`` as an observation: ``state`` ``read``
    with ``sha256``, ``bytes``, ``outcomes`` and ``files``, or another state
    and the ``reason``."""
    if not isinstance(field, dict):
        return {
            "state": "missing",
            "reason": "the daemon sent no test report (an older daemon)",
        }
    if field.get("state") != READ:
        reason = str(field.get("reason") or "no reason given")[:300]
        return {"state": str(field.get("state") or UNREADABLE)[:40], "reason": reason}
    try:
        data = _inflate(field)
        outcomes, files = cases(data)
    except ReportError as exc:
        return {"state": UNREADABLE, "reason": str(exc)[:300]}
    if not outcomes:
        return {"state": UNREADABLE, "reason": "the report names no test case"}
    return {
        "state": READ,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "outcomes": outcomes,
        "files": files,
    }


def failing(report: dict[str, Any]) -> list[str]:
    """The ids that failed, in the report's order."""
    return [i for i, o in (report.get("outcomes") or {}).items() if o == FAIL]


__all__ = [
    "FAIL",
    "MAX_REPORT_BYTES",
    "PASS",
    "SKIP",
    "ReportError",
    "cases",
    "failing",
    "read",
]
