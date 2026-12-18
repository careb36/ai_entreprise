"""
A scriptable upstream for the proxy's tests: a real HTTP server on a real
socket, so the proxy's own handling of transport faults is exercised (issue
#916). Test-only: it lives in ``tests/`` and the image copies no test file.

Each accepted chat request consumes one :class:`Step` of the script, in
arrival order; a request after the script ends is answered 500 and counted in
``exhausted``, so a test that made one call too many fails loud. The server
reports wire facts only (what it sent and when); deciding whether a failure is
retriable is the proxy's job, and the tests check it.

A request with ``stream: true`` is answered as Server-Sent Events (chunked
transfer encoding, ``data:`` lines, ``data: [DONE]``), one without as one
JSON body with a ``Content-Length``. The same complete answer is sent either
way (:func:`completion` and :func:`as_sse`), so a test can compare the
proxy's reassembled stream with the plain answer.

Design source: DeepSeek Harness (MIT), its scriptable LLM wire fault server,
``.agents/notes/archived/testing/2026-07-25-scriptable-llm-wire-fault-server.md``
and ``packages/test-support/llm-mock-server``: one explicit behaviour per
request, script exhaustion fails loud, stalls are torn down on close.
"""

from __future__ import annotations

import json
import socket
import struct
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Self

BEHAVIOURS = (
    "success",  # a complete answer
    "empty",  # a complete answer with no text and no tool call
    "reset_before_bytes",  # TCP reset before the status line
    "reset_after_partial",  # headers and part of the body, then a TCP reset
    "eof_without_done",  # part of the stream, then a clean end: no finish_reason, no [DONE]
    "stall",  # nothing at all for ``seconds``, then the connection is closed
    "stall_mid_stream",  # headers and part of the body, then nothing for ``seconds``
    "rate_limit",  # 429 with ``Retry-After``
    "server_error",  # ``status`` (5xx) with an OpenAI-shaped error body
    "trickle",  # the answer in ``pieces`` parts, ``seconds`` apart; keep-alives between
)

USAGE = {
    "prompt_tokens": 9,
    "completion_tokens": 5,
    "total_tokens": 14,
    "prompt_cache_hit_tokens": 6,
    "prompt_cache_miss_tokens": 3,
}


@dataclass
class Step:
    """One request's behaviour (``kind`` is one of :data:`BEHAVIOURS`)."""

    kind: str
    seconds: float = 0.0
    status: int = 503
    retry_after: str = "7"
    text: str = "hello from the fault server"
    reasoning: str = ""
    tool_calls: list | None = None
    finish_reason: str = "stop"
    pieces: int = 3
    delay: float = 0.0  # stall_mid_stream: how long before the partial body is sent

    def __post_init__(self):
        if self.kind not in BEHAVIOURS:
            raise ValueError(f"unknown behaviour {self.kind!r}")


@dataclass
class Received:
    path: str
    body: dict
    kind: str
    outcome: str = "open"
    sent: list[bytes] = field(default_factory=list)


def completion(step: Step, model: str) -> dict:
    """The complete non-streamed answer *step* stands for."""
    message: dict = {"role": "assistant", "content": "" if step.kind == "empty" else step.text}
    if step.reasoning:
        message["reasoning_content"] = step.reasoning
    if step.tool_calls:
        message["tool_calls"] = step.tool_calls
    return {
        "id": "chatcmpl-fault",
        "object": "chat.completion",
        "created": 1766000000,
        "model": model,
        "system_fingerprint": "fp_fault",
        "choices": [{"index": 0, "message": message, "logprobs": None,
                     "finish_reason": step.finish_reason}],
        "usage": dict(USAGE),
    }


def _split(text: str, pieces: int) -> list[str]:
    if not text:
        return []
    size = max(1, -(-len(text) // max(1, pieces)))
    return [text[i:i + size] for i in range(0, len(text), size)]


def as_sse(body: dict, pieces: int = 3, *, include_usage: bool = True) -> list[bytes]:
    """*body* as the SSE events an OpenAI-compatible provider streams, ``[DONE]`` last."""
    head = {k: body[k] for k in ("id", "created", "model", "system_fingerprint") if k in body}
    head["object"] = "chat.completion.chunk"
    choice = body["choices"][0]
    message = choice["message"]

    def event(delta: dict, finish=None) -> bytes:
        chunk = {**head, "choices": [{"index": 0, "delta": delta, "logprobs": None,
                                      "finish_reason": finish}]}
        if include_usage:
            chunk["usage"] = None
        return b"data: " + json.dumps(chunk).encode() + b"\n\n"

    events = [event({"role": "assistant", "content": ""})]
    for part in _split(message.get("reasoning_content") or "", pieces):
        events.append(event({"reasoning_content": part}))
    for part in _split(message.get("content") or "", pieces):
        events.append(event({"content": part}))
    for index, call in enumerate(message.get("tool_calls") or []):
        args = call["function"]["arguments"]
        half = len(args) // 2
        events.append(event({"tool_calls": [{"index": index, "id": call["id"], "type": call["type"],
                                             "function": {"name": call["function"]["name"],
                                                          "arguments": args[:half]}}]}))
        events.append(event({"tool_calls": [{"index": index, "function": {"arguments": args[half:]}}]}))
    events.append(event({}, choice["finish_reason"]))
    if include_usage:
        events.append(b"data: " + json.dumps({**head, "choices": [], "usage": body["usage"]}).encode() + b"\n\n")
    events.append(b"data: [DONE]\n\n")
    return events


class FaultServer:
    """``with FaultServer([Step("stall", seconds=3), Step("success")]) as server:``"""

    def __init__(self, script: list[Step]):
        self.script = list(script)
        self.received: list[Received] = []
        self.exhausted = 0
        self._lock = threading.Lock()
        self._closing = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                owner._serve(self)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self._httpd.block_on_close = False
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}/v1"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        """Stop accepting requests and wake every stalled one."""
        self._closing.set()
        self._httpd.shutdown()
        self._httpd.server_close()

    # --- serving one request ---

    def _serve(self, handler: BaseHTTPRequestHandler) -> None:
        length = int(handler.headers.get("Content-Length") or 0)
        try:
            body = json.loads(handler.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        with self._lock:
            step = self.script.pop(0) if self.script else None
            if step is None:
                self.exhausted += 1
        record = Received(handler.path, body, step.kind if step else "script_exhausted")
        self.received.append(record)
        handler.close_connection = True
        if step is None:
            self._send_json(handler, record, 500, {"error": {"message": "fault server: script exhausted"}})
            return
        try:
            self._behave(handler, record, step, body)
        except OSError:
            record.outcome = "client_closed"

    def _behave(self, handler, record: Received, step: Step, body: dict) -> None:
        kind = step.kind
        if kind == "reset_before_bytes":
            self._reset(handler, record)
            return
        if kind == "stall":
            self._closing.wait(step.seconds)
            record.outcome = "stalled"
            return
        if kind == "rate_limit":
            self._send_json(handler, record, 429, {"error": {"message": "rate limited"}},
                            {"Retry-After": step.retry_after})
            return
        if kind == "server_error":
            self._send_json(handler, record, step.status, {"error": {"message": "upstream overloaded"}})
            return
        answer = completion(step, str(body.get("model") or ""))
        if body.get("stream"):
            include = bool((body.get("stream_options") or {}).get("include_usage"))
            self._stream(handler, record, step, as_sse(answer, step.pieces, include_usage=include))
        else:
            self._plain(handler, record, step, json.dumps(answer).encode())

    def _stream(self, handler, record: Received, step: Step, events: list[bytes]) -> None:
        self._headers(handler, 200, {"Content-Type": "text/event-stream", "Transfer-Encoding": "chunked"})
        if step.kind in ("reset_after_partial", "eof_without_done", "stall_mid_stream"):
            # The role and first content events only: no finish_reason, no [DONE].
            self._closing.wait(step.delay)
            for event in events[:2]:
                self._chunk(handler, record, event)
            if step.kind == "reset_after_partial":
                self._reset(handler, record)
            elif step.kind == "stall_mid_stream":
                self._closing.wait(step.seconds)
                record.outcome = "stalled"
            else:
                handler.wfile.write(b"0\r\n\r\n")
                record.outcome = "eof"
            return
        for event in events:
            if step.kind == "trickle":
                self._closing.wait(step.seconds)
                self._chunk(handler, record, b": keep-alive\n\n")
            self._chunk(handler, record, event)
        handler.wfile.write(b"0\r\n\r\n")
        record.outcome = "completed"

    def _plain(self, handler, record: Received, step: Step, payload: bytes) -> None:
        if step.kind == "trickle":
            # DeepSeek's non-streamed keep-alive: empty lines while the answer is made.
            self._headers(handler, 200, {"Content-Type": "application/json", "Transfer-Encoding": "chunked"})
            for _ in range(step.pieces):
                self._closing.wait(step.seconds)
                self._chunk(handler, record, b"\n")
            self._chunk(handler, record, payload)
            handler.wfile.write(b"0\r\n\r\n")
            record.outcome = "completed"
            return
        self._headers(handler, 200, {"Content-Type": "application/json", "Content-Length": str(len(payload))})
        if step.kind in ("reset_after_partial", "eof_without_done", "stall_mid_stream"):
            self._closing.wait(step.delay)
            handler.wfile.write(payload[: len(payload) // 2])
            handler.wfile.flush()
            record.sent.append(payload[: len(payload) // 2])
            if step.kind == "reset_after_partial":
                self._reset(handler, record)
            elif step.kind == "stall_mid_stream":
                self._closing.wait(step.seconds)
                record.outcome = "stalled"
            else:
                record.outcome = "eof"
            return
        handler.wfile.write(payload)
        record.sent.append(payload)
        record.outcome = "completed"

    # --- wire helpers ---

    @staticmethod
    def _headers(handler, status: int, headers: dict) -> None:
        handler.send_response(status)
        for name, value in headers.items():
            handler.send_header(name, value)
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.flush()

    @staticmethod
    def _chunk(handler, record: Received, data: bytes) -> None:
        handler.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        handler.wfile.flush()
        record.sent.append(data)

    def _send_json(self, handler, record: Received, status: int, body: dict, headers=None) -> None:
        payload = json.dumps(body).encode()
        self._headers(handler, status, {"Content-Type": "application/json",
                                        "Content-Length": str(len(payload)), **(headers or {})})
        handler.wfile.write(payload)
        record.sent.append(payload)
        record.outcome = "completed"

    @staticmethod
    def _reset(handler, record: Received) -> None:
        """Close with SO_LINGER 0: the kernel sends a TCP RST, not a FIN."""
        handler.wfile.flush()
        sock = handler.connection
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()
        record.outcome = "reset"
