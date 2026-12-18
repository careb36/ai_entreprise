"""The language server protocol on the wire: framing and the answers' shapes.

Pure functions, no process and no file (issue #893). ``encode`` frames one
JSON-RPC message (``Content-Length: N\\r\\n\\r\\n`` and the UTF-8 body);
``Decoder`` cuts a byte stream back into messages, bounding the header and
each body so a broken or hostile server cannot fill the daemon's memory.
``locations`` and ``hover`` normalize what a server answered to
``textDocument/definition``, ``references`` and ``hover`` (a ``Location``, a
``LocationLink`` or a list of them; ``MarkupContent``, a ``MarkedString`` or a
list of them), and refuse anything else as malformed. ``supports`` and
``transient_open`` read the server's ``initialize`` capabilities: an operation
is asked only when the server advertises it, and a file is opened for one
query (``didOpen``, the request, ``didClose``) only when the server accepts
open and close notifications.

Ported from DeepSeek Harness (MIT, Copyright (c) 2026 DeepSeek):
``packages/lsp/lsp-stdio/src/framing.ts`` (``encodeMessage``,
``MessageDecoder``) and ``src/translate.ts`` (``normalizeLocations``,
``normalizeHover``, ``supportsOperation``, ``supportsTransientOpen``,
``negotiatePositionEncoding``), translated from TypeScript to Python.
Changes: one error class, a smaller default message bound, and hover text
cut by the caller.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

HEADER_SEPARATOR = b"\r\n\r\n"
MAX_HEADER_BYTES = 1 << 16
# The largest single message the daemon accepts from a server.
MAX_MESSAGE_BYTES = 4 * 1024 * 1024

METHODS = {
    "definition": "textDocument/definition",
    "references": "textDocument/references",
    "hover": "textDocument/hover",
}
_CAPABILITY = {
    "definition": "definitionProvider",
    "references": "referencesProvider",
    "hover": "hoverProvider",
}


class LspError(Exception):
    """The server's stream or answer does not follow the protocol; ``code`` says how."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def encode(message: Dict[str, Any]) -> bytes:
    """One JSON-RPC message framed for a server's stdin."""
    body = json.dumps(message, separators=(",", ":")).encode("utf-8")
    return b"Content-Length: " + str(len(body)).encode("ascii") + HEADER_SEPARATOR + body


def _content_length(header: str) -> int:
    for line in header.split("\r\n"):
        name, colon, value = line.partition(":")
        if not colon or name.strip().lower() != "content-length":
            continue
        value = value.strip()
        if not value.isdigit():
            raise LspError("protocol_error", f"invalid Content-Length header: {line[:80]!r}")
        return int(value)
    raise LspError("protocol_error", "an LSP header without Content-Length")


class Decoder:
    """Feed it a server's stdout; it returns each message once its body is whole."""

    def __init__(self, max_message_bytes: int = MAX_MESSAGE_BYTES):
        self.buffer = b""
        self.max_message_bytes = max_message_bytes

    def push(self, chunk: bytes) -> List[Any]:
        self.buffer += chunk
        messages: List[Any] = []
        while True:
            separator = self.buffer.find(HEADER_SEPARATOR)
            if separator < 0:
                if len(self.buffer) > MAX_HEADER_BYTES:
                    raise LspError("protocol_error", f"an LSP header longer than {MAX_HEADER_BYTES} bytes")
                return messages
            if separator > MAX_HEADER_BYTES:
                raise LspError("protocol_error", f"an LSP header longer than {MAX_HEADER_BYTES} bytes")
            length = _content_length(self.buffer[:separator].decode("ascii", errors="replace"))
            if length > self.max_message_bytes:
                raise LspError("message_too_large", f"an LSP message of {length} bytes, over {self.max_message_bytes}")
            start = separator + len(HEADER_SEPARATOR)
            if len(self.buffer) < start + length:
                return messages
            body = self.buffer[start:start + length]
            self.buffer = self.buffer[start + length:]
            try:
                messages.append(json.loads(body.decode("utf-8")))
            except (UnicodeDecodeError, ValueError) as exc:
                raise LspError("protocol_error", f"an LSP body that is not JSON: {exc}") from None


def capabilities(result: Any) -> Dict[str, Any]:
    """The server's capabilities from its ``initialize`` result; malformed otherwise.
    A position encoding other than UTF-16 (the protocol's default) is refused."""
    caps = result.get("capabilities") if isinstance(result, dict) else None
    if not isinstance(caps, dict):
        raise LspError("malformed_response", "the initialize result has no capabilities object")
    encoding = caps.get("positionEncoding")
    if encoding not in (None, "utf-16"):
        raise LspError("unsupported_encoding", f"the server asked for the position encoding {str(encoding)[:40]!r}")
    return caps


def supports(caps: Dict[str, Any], kind: str) -> bool:
    """Whether the server advertises *kind* (``true`` or an options object)."""
    value = caps.get(_CAPABILITY[kind])
    return value is True or isinstance(value, dict)


def transient_open(caps: Dict[str, Any]) -> bool:
    """Whether the server accepts ``didOpen`` / ``didClose``: the legacy kinds
    Full (1) and Incremental (2), or options with ``openClose: true``."""
    sync = caps.get("textDocumentSync")
    if isinstance(sync, bool):
        return False
    if isinstance(sync, int):
        return sync in (1, 2)
    return isinstance(sync, dict) and sync.get("openClose") is True


def _coordinate(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _range(value: Any) -> Optional[Dict[str, Dict[str, int]]]:
    if not isinstance(value, dict):
        return None
    out = {}
    for end in ("start", "end"):
        point = value.get(end)
        if not isinstance(point, dict) or not (_coordinate(point.get("line")) and _coordinate(point.get("character"))):
            return None
        out[end] = {"line": point["line"], "character": point["character"]}
    return out


def locations(payload: Any) -> List[Dict[str, Any]]:
    """``[{"uri", "range"}]`` from a navigation answer; ``null`` is none."""
    if payload is None:
        return []
    out = []
    for element in payload if isinstance(payload, list) else [payload]:
        if not isinstance(element, dict):
            raise LspError("malformed_response", "a navigation answer with an entry that is not an object")
        link = _range(element.get("targetSelectionRange"))
        plain = _range(element.get("range"))
        if isinstance(element.get("targetUri"), str) and link is not None:
            out.append({"uri": element["targetUri"], "range": link})
        elif isinstance(element.get("uri"), str) and plain is not None:
            out.append({"uri": element["uri"], "range": plain})
        else:
            raise LspError("malformed_response", "a navigation answer with neither a Location nor a LocationLink")
    return out


def _marked(value: Any) -> Optional[str]:
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("language"), str) and isinstance(value.get("value"), str):
        return f"```{value['language']}\n{value['value']}\n```"
    return None


def hover(payload: Any) -> Optional[str]:
    """A hover's text (markdown or plain), or ``None`` when there is none."""
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise LspError("malformed_response", "a hover answer that is not an object")
    contents = payload.get("contents")
    if isinstance(contents, list):
        parts = [_marked(part) for part in contents]
        if any(part is None for part in parts):
            raise LspError("malformed_response", "a hover with a malformed MarkedString")
        text = "\n\n".join(p for p in parts if p is not None)
    elif isinstance(contents, dict) and contents.get("kind") in ("markdown", "plaintext"):
        if not isinstance(contents.get("value"), str):
            raise LspError("malformed_response", "a hover MarkupContent without a value")
        text = contents["value"]
    else:
        text = _marked(contents)
        if text is None:
            raise LspError("malformed_response", "a hover that is not MarkupContent nor a MarkedString")
    return text or None
