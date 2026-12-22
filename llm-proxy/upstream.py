"""
Talking to a provider, and the error that comes back when it cannot answer.

Every provider call funnels through :func:`post_upstream`, so one place decides
what counts as a failure and whether the caller may try another provider. A
timeout is not retried elsewhere: the request's time budget is already spent.

Some failures carry a named ``reason`` the caller can act on, and the
message starts with it: ``upstream_timeout`` (no complete answer within the
budget, keep-alive lines included; not retried), ``upstream_stalled`` (a
streamed call's provider sent nothing, not even a keep-alive, for the idle
timeout; retried on the fallback model while the budget lasts),
``stream_closed`` (a stream that ended without ``[DONE]`` or a stop; not
retried, ``sse.py``), ``empty_content`` (a 2xx answer with no
text and no tool call) and ``empty_content_reasoning_exhausted`` (the same,
cut at ``finish_reason: length`` after the model's reasoning, DeepSeek's
``reasoning_content``, used the whole ``max_tokens``). Reasoning text is
never passed off as the answer.

How the model stopped is read too (:func:`check_stop`). ``stop`` and
``tool_calls`` are a complete answer; ``length`` is passed on for the backend
to name (``services/loop/answers.py``). A content filter or refusal is
``content_refused`` and an answer stopped for any other reason, DeepSeek's
``insufficient_system_resource`` and ``aborted`` or a value no provider
documents, is ``answer_cut``. Neither is retried here or on another provider:
the provider has billed the tokens, which the error reports, and a refusal is
an answer about the prompt that another provider should not be asked to
overrule. Design source: DeepSeek Harness (MIT),
``packages/llm/llm-deepseek/src/translate.ts``: a refusal is
``CONTENT_REFUSED``, not retried, its usage reported first.
"""

import json
import socket
import threading
import time

import requests
import sse
import urllib3
from timeouts import CONNECT_TIMEOUT_SECONDS
from usage import openai_reported_count

UPSTREAM_TIMEOUT = "upstream_timeout"
UPSTREAM_STALLED = "upstream_stalled"
EMPTY_CONTENT = "empty_content"
EMPTY_CONTENT_REASONING_EXHAUSTED = "empty_content_reasoning_exhausted"
CONTENT_REFUSED = "content_refused"
ANSWER_CUT = "answer_cut"

# How a complete answer stops (OpenAI's deprecated ``function_call`` included).
COMPLETE_STOPS = frozenset({"stop", "tool_calls", "function_call"})
# Cut at the request's ``max_tokens``: passed on, named by the backend's gate.
LENGTH_STOP = "length"
# The provider withheld the answer: OpenAI, DeepSeek and Nebius spell it
# ``content_filter``; ``gemini.py`` maps Gemini's safety reasons to it.
REFUSAL_STOPS = frozenset({"content_filter", "refusal"})


class UpstreamError(Exception):
    """A provider call that produced no usable answer."""

    def __init__(
        self,
        provider: str,
        model: str,
        status: int | None,
        message: str,
        retriable: bool | None = None,
        reason: str | None = None,
    ):
        super().__init__(f"{provider} {status} {message}")
        self.provider = provider
        self.model = model
        self.status = status
        self.message = message
        self.reason = reason
        self.attempts: list[dict] = []
        # Tokens the provider reported for this failed call (an empty answer
        # still costs them); charged to the quota, never shown as usage.
        self.tokens = 0
        # 429 and 5xx may succeed elsewhere; so may a refused connection.
        if retriable is None:
            retriable = status is None or status == 429 or status >= 500
        self.retriable = retriable

    def as_dict(self) -> dict:
        record = {
            "provider": self.provider,
            "model": self.model,
            "status": self.status,
            "message": self.message,
        }
        if self.reason:
            record["reason"] = self.reason
        if self.tokens:
            record["tokens"] = self.tokens
        return record


def failed_tokens(source) -> int:
    """Tokens the failed calls behind *source* reported: an ``UpstreamError``
    (every attempt it carries) or the ``fallback_from`` record of a served
    answer. Charged to the quota apart from the served answer's usage."""
    if isinstance(source, UpstreamError):
        attempts = source.attempts or [source.as_dict()]
        return sum(int(a.get("tokens") or 0) for a in attempts)
    if isinstance(source, dict):
        return int(source.get("failed_attempts_tokens") or 0)
    return 0


def fallback_record(primary: "UpstreamError") -> dict:
    """What a served answer says about the failure it fell back from."""
    record = primary.as_dict()
    spent = failed_tokens(primary)
    if spent:
        record["failed_attempts_tokens"] = spent
    return record


def error_body(exc: "UpstreamError", requested: str) -> dict:
    """The proxy's answer when no provider could answer."""
    body = {"error": "upstream_error", **exc.as_dict(), "requested_model": requested}
    if len(exc.attempts) > 1:
        body["attempts"] = exc.attempts
    return body


def upstream_message(status_code: int, text: str) -> str:
    """The provider's own error text, or the start of the body."""
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
        if isinstance(err, str) and err:
            return err
        if body.get("message"):
            return str(body["message"])
    text_body = (text or "").strip()
    return text_body[:300] or f"HTTP {status_code}"


# What a provider says when the account, not the request, is the problem.
# Whole phrases: "insufficient permissions" or a "load balancer" error is not
# a lack of credit, and neither is a plain 401 or 403 (a key or an access).
CREDIT_PHRASES = (
    "insufficient balance",
    "insufficient credit",
    "insufficient funds",
    "insufficient_quota",
    "insufficient quota",
    "credit balance",
    "out of credit",
    "no credit",
    "credits exhausted",
    "account balance",
    "balance is not enough",
    "arrearage",
    "payment required",
    "billing",
)


def credit_refusal(status: int | None, message: str | None) -> bool:
    """Whether the provider refused for lack of credit (402, or a message saying so)."""
    if status == 402:
        return True
    low = (message or "").lower()
    return any(phrase in low for phrase in CREDIT_PHRASES)


class _Overdue(Exception):
    """The call's deadline passed while its body was still arriving."""


def _timed_out(provider: str, model: str, timeout: float) -> UpstreamError:
    return UpstreamError(
        provider,
        model,
        None,
        f"{UPSTREAM_TIMEOUT}: no complete answer within {timeout:.0f}s",
        retriable=False,
        reason=UPSTREAM_TIMEOUT,
    )


def _stalled(provider: str, model: str, idle: float) -> UpstreamError:
    return UpstreamError(
        provider,
        model,
        None,
        f"{UPSTREAM_STALLED}: the provider sent nothing for {idle:g}s",
        retriable=True,
        reason=UPSTREAM_STALLED,
    )


def _socket_of(resp):
    """The response's socket, or ``None`` (a test's fake, another transport)."""
    try:
        return resp.raw._fp.fp.raw._sock
    except AttributeError:
        return None


class _Deadline:
    """Shuts the response's socket down at the deadline.

    A read blocked on a provider that sends nothing, or one byte at a time,
    returns then: the socket's own read timeout restarts at every byte, so on
    its own it lets a call run past its budget (issue #916: a body that
    stalled after its first bytes ran to twice the budget, past gunicorn's
    worker timeout). ``fired`` says the deadline, not the provider, ended it.
    """

    def __init__(self, resp, deadline: float):
        self.fired = False
        self._timer = None
        sock = _socket_of(resp)
        if sock is not None:
            self._timer = threading.Timer(max(0.0, deadline - time.monotonic()), self._fire, (sock,))
            self._timer.daemon = True
            self._timer.start()

    def _fire(self, sock) -> None:
        self.fired = True
        try:
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        except OSError:
            pass

    def cancel(self) -> None:
        if self._timer is not None:
            self._timer.cancel()


def _chunks(resp, deadline: float):
    """The body chunk by chunk as it arrives (keep-alive lines included), until *deadline*."""
    # ``None``: each chunk as it arrives, so the deadline is checked between them.
    for chunk in resp.iter_content(chunk_size=None):
        if chunk:
            yield chunk
        if time.monotonic() >= deadline:
            raise _Overdue()


def _read_within(resp, deadline: float) -> str:
    """The response body as text, read chunk by chunk until *deadline*."""
    return b"".join(_chunks(resp, deadline)).decode("utf-8", errors="replace")


def _read_stream(resp, deadline: float) -> dict:
    """An event-stream body read back into the answer (``sse.py``)."""
    decoder, assembler = sse.EventDecoder(), sse.Assembler()
    for chunk in _chunks(resp, deadline):
        for data in decoder.feed(chunk):
            assembler.add_data(data)
            if assembler.done:
                return assembler.answer()
    return assembler.answer()


def _is_event_stream(resp) -> bool:
    headers = getattr(resp, "headers", None) or {}
    return "text/event-stream" in str(headers.get("Content-Type") or "").lower()


def _read_timeout(error: requests.RequestException) -> bool:
    """Whether *error* is the socket's read timeout (before or during the body)."""
    if isinstance(error, requests.ReadTimeout):
        return True
    return any(isinstance(arg, urllib3.exceptions.ReadTimeoutError) for arg in error.args)


def post_upstream(
    provider: str,
    model: str,
    url: str,
    headers: dict,
    payload: dict,
    timeout: float,
    *,
    idle_timeout: float | None = None,
    send=None,
) -> tuple[int, dict]:
    """POST to a provider; any non-2xx or unreadable body becomes an ``UpstreamError``.

    *timeout* is the call's whole budget, not a socket's: the body is read as
    it arrives and the call stops at the deadline even while the provider
    keeps the connection alive with empty lines (DeepSeek does,
    https://api-docs.deepseek.com/quick_start/rate_limit), where a plain read
    timeout would never fire, and even while a read is blocked (:class:`_Deadline`).

    *idle_timeout* is set for a streamed request (``stream: true``): the
    socket's read timeout is then the longest wait for the next byte, and a
    provider that sends nothing for that long, not even a keep-alive comment,
    is ``upstream_stalled``, retriable while the budget lasts. The event
    stream is read back into the non-streamed answer (``sse.py``). Unset, a
    call waits for its body up to the deadline, as a provider that does not
    stream sends nothing until the answer is complete.

    *send* replaces ``requests.post`` (a company connection's, ``pinned.py``).
    """
    deadline = time.monotonic() + timeout
    read_timeout = min(idle_timeout, timeout) if idle_timeout else timeout
    guard = None
    try:
        resp = (send or requests.post)(
            url,
            headers=headers,
            json=payload,
            timeout=(min(CONNECT_TIMEOUT_SECONDS, timeout), read_timeout),
            stream=True,
        )
        guard = _Deadline(resp, deadline)
        try:
            if 200 <= resp.status_code < 300 and _is_event_stream(resp):
                return resp.status_code, _read_stream(resp, deadline)
            text = _read_within(resp, deadline)
        finally:
            resp.close()
        if guard.fired:
            raise _Overdue()
    except _Overdue:
        raise _timed_out(provider, model, timeout) from None
    except sse.StreamError as exc:
        if guard is not None and guard.fired:
            raise _timed_out(provider, model, timeout) from None
        raise _stream_failure(provider, model, resp.status_code, exc) from None
    except requests.RequestException as exc:
        if (guard is not None and guard.fired) or time.monotonic() >= deadline:
            raise _timed_out(provider, model, timeout) from None
        if idle_timeout and _read_timeout(exc):
            raise _stalled(provider, model, read_timeout) from None
        if isinstance(exc, requests.Timeout):
            raise _timed_out(provider, model, timeout) from None
        raise UpstreamError(provider, model, None, f"request failed: {exc}") from None
    finally:
        if guard is not None:
            guard.cancel()
    if not 200 <= resp.status_code < 300:
        message = upstream_message(resp.status_code, text)
        # A provider without credit may still be answered by another one.
        retriable = True if credit_refusal(resp.status_code, message) else None
        raise UpstreamError(provider, model, resp.status_code, message, retriable=retriable)
    if idle_timeout and sse.looks_like_stream(text):
        # An event stream sent without its content type.
        try:
            return resp.status_code, sse.read_text(text)
        except sse.StreamError as exc:
            raise _stream_failure(provider, model, resp.status_code, exc) from None
    try:
        body = json.loads(text)
    except ValueError:
        raise UpstreamError(
            provider, model, resp.status_code, "response body is not JSON", retriable=False
        )
    if not isinstance(body, dict):
        raise UpstreamError(
            provider,
            model,
            resp.status_code,
            "response body is not a JSON object",
            retriable=False,
        )
    if body.get("error"):
        raise _in_band_error(provider, model, resp.status_code, body)
    return resp.status_code, body


def _in_band_error(provider: str, model: str, status: int, body: dict) -> UpstreamError:
    """A 2xx answer (or stream event) that carries an ``error``."""
    message = upstream_message(status, json.dumps(body))
    return UpstreamError(provider, model, status, message, retriable=credit_refusal(status, message))


def _stream_failure(provider: str, model: str, status: int, exc: "sse.StreamError") -> UpstreamError:
    if exc.error_body is not None:
        return _in_band_error(provider, model, status, exc.error_body)
    error = UpstreamError(provider, model, status, exc.message, retriable=exc.retriable, reason=exc.reason)
    error.tokens = exc.tokens
    return error


def check_stop(
    provider: str,
    model: str,
    status: int,
    finish: str | None,
    *,
    answered: bool,
    refusal: str | None,
    tokens: int,
) -> None:
    """Refuse an answer the model did not finish, naming how it stopped.

    A refusal (*finish* in ``REFUSAL_STOPS``, or the message's ``refusal``
    text) is ``content_refused``, with or without text. An *answered* call
    that stopped any way other than ``COMPLETE_STOPS`` or ``length`` is
    ``answer_cut``. Both carry *tokens*, the provider's reported count, and
    are not retriable. A missing *finish* on an answered call is let through:
    no provider documents one, and there is nothing to name. An empty answer
    that is not a refusal is left to the empty checks.
    """
    if finish in REFUSAL_STOPS or refusal:
        detail = f"finish_reason={finish or 'none'}; the provider withheld the answer"
        if refusal:
            detail += f": {refusal[:300]}"
        _raise_stop(provider, model, status, CONTENT_REFUSED, detail, tokens)
    if answered and finish and finish not in COMPLETE_STOPS and finish != LENGTH_STOP:
        detail = (
            f"finish_reason={finish}; the model stopped before finishing, "
            "so the answer is incomplete"
        )
        _raise_stop(provider, model, status, ANSWER_CUT, detail, tokens)


def _raise_stop(provider, model, status, reason: str, detail: str, tokens: int) -> None:
    error = UpstreamError(
        provider, model, status, f"{reason}: {detail}", retriable=False, reason=reason
    )
    error.tokens = tokens
    raise error


def check_openai_answer(provider: str, model: str, status: int, result: dict) -> None:
    """Refuse an OpenAI-shaped 2xx body that carries no usable answer.

    No choices is an error no other provider would fix. How the model
    stopped is checked first (:func:`check_stop`). A tool call with no
    text is a real answer. An answer with neither text nor a tool call is
    never a success, whatever the status: it is
    ``empty_content_reasoning_exhausted`` when it stopped at the length limit
    after reasoning (DeepSeek's ``reasoning_content``) used the budget, and
    ``empty_content`` otherwise (blank text, JSON mode's spaces, a cut with no
    reasoning). Both are retriable: another provider, or the same one with
    thinking off (``providers.py``), may answer. The reasoning is never
    returned as the answer.
    """
    choices = result.get("choices")
    if not choices:
        raise UpstreamError(
            provider, model, status, "response contained no choices", retriable=False
        )
    choice = choices[0] if isinstance(choices[0], dict) else {}
    message = choice.get("message")
    message = message if isinstance(message, dict) else {}
    text = message.get("content")
    answered = bool((isinstance(text, str) and text.strip()) or message.get("tool_calls"))
    refusal = message.get("refusal")
    check_stop(
        provider,
        model,
        status,
        choice.get("finish_reason"),
        answered=answered,
        refusal=refusal.strip() if isinstance(refusal, str) else None,
        tokens=openai_reported_count(result) or 0,
    )
    if answered:
        return
    finish = choice.get("finish_reason") or "none"
    reasoning = message.get("reasoning_content")
    reasoned = len(reasoning) if isinstance(reasoning, str) and reasoning.strip() else 0
    if finish == "length" and reasoned:
        reason = EMPTY_CONTENT_REASONING_EXHAUSTED
        detail = (
            f"finish_reason=length; the reasoning ({reasoned} characters of "
            "reasoning_content) used the whole max_tokens and the answer is empty"
        )
    else:
        reason = EMPTY_CONTENT
        detail = f"finish_reason={finish}; the answer has no text and no tool call"
        if reasoned:
            detail += f" (reasoning_content: {reasoned} characters)"
    empty = UpstreamError(provider, model, status, f"{reason}: {detail}", retriable=True, reason=reason)
    empty.tokens = openai_reported_count(result) or 0
    raise empty
