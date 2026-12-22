"""
An OpenAI-compatible chat stream read back into the answer a non-streamed call returns.

The proxy asks DeepSeek, Qwen and Nebius for a streamed answer (``stream:
true``, ``stream_options.include_usage``, ``providers.py``) only to tell a
stalled provider from a slow one: between two chunks the socket's read
timeout is the idle timeout (``upstream.py``). What the proxy answers is
unchanged: :class:`Assembler` rebuilds the ``chat.completion`` object, with
``content``, ``reasoning_content``, ``refusal``, ``tool_calls``,
``finish_reason`` and the last ``usage`` (the cache-hit fields included), so
the stop and empty-answer checks, the inline tool-call reader and the backend
see the same answer either way.

Framing (:class:`EventDecoder`): an event is its ``data:`` lines up to a blank
line; comment lines (``: keep-alive``) carry nothing; an unterminated tail at
the end of the body is not an event. ``data: [DONE]`` ends the stream. A body
that ends without ``[DONE]`` and without any ``finish_reason`` was cut: it is
``stream_closed`` and not retried, since the provider may already have billed
a partial answer. An event that is not JSON is a malformed answer, not
retried; an in-band ``error`` event is a provider error.

Ported design: DeepSeek Harness (MIT), ``packages/llm/llm-deepseek/src/sse.ts``
(complete frames only, an unterminated tail is not an event, invalid JSON is
a malformed response, an in-band error is a provider failure).
Copyright (c) 2026 DeepSeek, for the logic ported from it.
"""

from __future__ import annotations

import json

DONE = "[DONE]"
STREAM_CLOSED = "stream_closed"
# What a request's ``stream_options`` must carry for the usage to arrive.
STREAM_OPTIONS = {"include_usage": True}


class StreamError(Exception):
    """A stream that cannot be read back into an answer."""

    def __init__(self, message: str, *, retriable: bool, reason: str | None = None,
                 error_body: dict | None = None, tokens: int = 0):
        super().__init__(message)
        self.message = message
        self.retriable = retriable
        self.reason = reason
        self.error_body = error_body
        self.tokens = tokens


class EventDecoder:
    """Bytes in, the ``data`` of each complete event out."""

    def __init__(self) -> None:
        self._buffer = b""
        self._data: list[str] = []

    def feed(self, chunk: bytes) -> list[str]:
        self._buffer += chunk
        *lines, self._buffer = self._buffer.split(b"\n")
        events = []
        for raw in lines:
            line = raw.rstrip(b"\r").decode("utf-8", errors="replace")
            if not line:
                if self._data:
                    events.append("\n".join(self._data))
                    self._data = []
                continue
            if line.startswith(":"):
                continue
            name, _, value = line.partition(":")
            if name == "data":
                self._data.append(value.removeprefix(" "))
        return events


def _append(target: dict, key: str, value) -> None:
    if isinstance(value, str):
        target[key] = (target.get(key) or "") + value


class Assembler:
    """The ``chat.completion.chunk`` events of one answer, merged into one ``chat.completion``."""

    def __init__(self) -> None:
        self.head: dict = {}
        self.choices: dict[int, dict] = {}
        self.tool_calls: dict[int, dict[int, dict]] = {}
        self.usage: dict | None = None
        self.done = False

    @property
    def finished(self) -> bool:
        return any(choice.get("finish_reason") for choice in self.choices.values())

    def add_data(self, data: str) -> None:
        if data.strip() == DONE:
            self.done = True
            return
        try:
            chunk = json.loads(data)
        except ValueError:
            raise StreamError("stream event is not JSON", retriable=False) from None
        if not isinstance(chunk, dict):
            raise StreamError("stream event is not a JSON object", retriable=False)
        if chunk.get("error"):
            raise StreamError("in-band error", retriable=False, error_body=chunk)
        self.add(chunk)

    def add(self, chunk: dict) -> None:
        for key in ("id", "created", "model", "system_fingerprint", "service_tier"):
            if key in chunk and key not in self.head:
                self.head[key] = chunk[key]
        if isinstance(chunk.get("usage"), dict):
            self.usage = chunk["usage"]
        for part in chunk.get("choices") or []:
            if isinstance(part, dict):
                self._add_choice(part)

    def _add_choice(self, part: dict) -> None:
        index = part.get("index", 0)
        choice = self.choices.setdefault(index, {"index": index, "message": {"role": "assistant"}})
        if "logprobs" in part and "logprobs" not in choice:
            choice["logprobs"] = None
        logprobs = part.get("logprobs")
        if isinstance(logprobs, dict):
            merged = choice["logprobs"] if isinstance(choice.get("logprobs"), dict) else {}
            for key, items in logprobs.items():
                if isinstance(items, list):
                    merged[key] = [*(merged.get(key) or []), *items]
            choice["logprobs"] = merged
        delta = part.get("delta") if isinstance(part.get("delta"), dict) else {}
        message = choice["message"]
        if isinstance(delta.get("role"), str) and delta["role"]:
            message["role"] = delta["role"]
        for key in ("content", "reasoning_content", "refusal"):
            _append(message, key, delta.get(key))
        for call in delta.get("tool_calls") or []:
            if isinstance(call, dict):
                self._add_tool_call(index, call)
        if part.get("finish_reason"):
            choice["finish_reason"] = part["finish_reason"]

    def _add_tool_call(self, choice: int, fragment: dict) -> None:
        calls = self.tool_calls.setdefault(choice, {})
        slot = calls.setdefault(fragment.get("index", len(calls)), {"function": {}})
        for key in ("id", "type"):
            if fragment.get(key) and not slot.get(key):
                slot[key] = fragment[key]
        function = fragment.get("function") if isinstance(fragment.get("function"), dict) else {}
        if function.get("name") and not slot["function"].get("name"):
            slot["function"]["name"] = function["name"]
        _append(slot["function"], "arguments", function.get("arguments"))

    def answer(self) -> dict:
        """The non-streamed answer; ``stream_closed`` when the stream was cut."""
        if not self.done and not self.finished:
            raise StreamError(
                f"{STREAM_CLOSED}: the stream ended without [DONE] and without a finish_reason, "
                "so the answer is incomplete",
                retriable=False, reason=STREAM_CLOSED, tokens=_total(self.usage),
            )
        choices = []
        for index in sorted(self.choices):
            choice = self.choices[index]
            message = choice["message"]
            message.setdefault("content", None)
            calls = self.tool_calls.get(index)
            if calls:
                message["tool_calls"] = [
                    {"id": c.get("id", ""), "type": c.get("type", "function"),
                     "function": {"name": c["function"].get("name", ""),
                                  "arguments": c["function"].get("arguments", "")}}
                    for _, c in sorted(calls.items())
                ]
            choice.setdefault("finish_reason", None)
            choices.append(choice)
        body = {**self.head, "object": "chat.completion", "choices": choices}
        if self.usage is not None:
            body["usage"] = self.usage
        return body


def _total(usage: dict | None) -> int:
    value = (usage or {}).get("total_tokens")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def looks_like_stream(text: str) -> bool:
    """Whether a body without an event-stream content type is SSE all the same."""
    head = text.lstrip()
    return head.startswith(("data:", ":"))


def read_text(text: str) -> dict:
    """A whole SSE body, already read, as the answer (:meth:`Assembler.answer`)."""
    decoder, assembler = EventDecoder(), Assembler()
    for data in decoder.feed(text.encode("utf-8")):
        assembler.add_data(data)
    return assembler.answer()
