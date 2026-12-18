"""
One chat completion on one of the deployment's providers.

Gemini has its own request shape (``gemini.py``); DeepSeek, Qwen and Nebius
speak the OpenAI chat API. The caller passes the key and base URL at call
time, so ``app`` reads them from its own globals (where the tests replace
them). Every call goes through ``upstream.post_upstream``.

DeepSeek's ``thinking`` field is made explicit here and sent to DeepSeek
only (``thinking.py``). A structured call whose thinking answer came back
empty because the reasoning used the whole budget is retried once, on the
same model, with thinking off, within what is left of the call's budget; the
answer then says so in ``thinking_retry``.

DeepSeek, Qwen and Nebius are asked for a streamed answer (``stream: true``
with ``stream_options.include_usage``; each documents both for its
OpenAI-compatible chat API) when the caller passes an *idle_timeout*, so a
provider that stopped sending is told from a slow one (``upstream.py``); the
stream is read back into the same answer (``sse.py``). Gemini keeps its
non-streamed call: its stream has another shape (``streamGenerateContent``).

Tool calls a model wrote as text are read back into ``tool_calls``
(``inline_tool_calls.py``); when the request offered no tools, the call is
asked once more with ``NO_TOOLS_NOTE`` and the answer says so in
``inline_tool_calls_retry``.
"""

import logging
import time

import inline_tool_calls
import sse
import thinking
import upstream
from gemini import call_gemini
from usage import openai_reported_count, openai_text, with_usage

logger = logging.getLogger("llm-proxy")

# The least time worth a retry without thinking; less, and the first error stands.
MIN_RETRY_SECONDS = 5.0
# Providers whose chat API streams with ``stream_options.include_usage``.
STREAMED_PROVIDERS = frozenset({"deepseek", "qwen", "nebius"})


def streamed_payload(provider: str, payload: dict, idle_timeout: float | None) -> tuple[dict, float | None]:
    """The request as sent, and the idle timeout to read it with (``None``: not streamed)."""
    plain = {k: v for k, v in payload.items() if k not in ("stream", "stream_options")}
    if not idle_timeout or provider not in STREAMED_PROVIDERS:
        return plain, None
    options = payload.get("stream_options") if isinstance(payload.get("stream_options"), dict) else {}
    return {**plain, "stream": True, "stream_options": {**options, **sse.STREAM_OPTIONS}}, idle_timeout


def call_openai_compatible(
    provider: str, model: str, data: dict, timeout: float, *, api_key: str, base_url: str,
    idle_timeout: float | None = None,
) -> tuple[dict, int]:
    payload, idle = streamed_payload(provider, {**data, "model": model}, idle_timeout)
    status, result = upstream.post_upstream(
        provider,
        model,
        f"{base_url}/chat/completions",
        {"Authorization": f"Bearer {api_key}"},
        payload,
        timeout,
        idle_timeout=idle,
    )
    inline_tool_calls.normalize(provider, model, status, result, data)
    upstream.check_openai_answer(provider, model, status, result)
    return with_usage(result, openai_reported_count(result), data.get("messages", []), openai_text(result))


def call_provider(
    provider: str,
    model: str,
    data: dict,
    timeout: float,
    *,
    api_key: str,
    base_url: str,
    structured: bool = False,
    idle_timeout: float | None = None,
) -> tuple[dict, int]:
    """``(result, tokens)`` from *provider*, or an ``UpstreamError``.

    *idle_timeout* set: a provider in ``STREAMED_PROVIDERS`` is asked for a
    streamed answer and read with that idle timeout."""
    if provider == "gemini":
        return call_gemini(model, data, timeout, post=upstream.post_upstream, base_url=base_url, api_key=api_key)
    deadline = time.monotonic() + timeout
    payload = thinking.prepare(provider, data)
    try:
        result, tokens = call_openai_compatible(provider, model, payload, timeout, api_key=api_key,
                                                base_url=base_url, idle_timeout=idle_timeout)
        return thinking.annotate(result, payload), tokens
    except upstream.UpstreamError as first:
        remaining = deadline - time.monotonic()
        retry = _retry_payload(provider, payload, first.reason, structured)
        if retry is None or remaining < MIN_RETRY_SECONDS:
            raise
        payload_again, label = retry
        logger.warning("%s; retrying once on %s (%s)", first, model, label)
        try:
            result, tokens = call_openai_compatible(
                provider, model, payload_again, remaining, api_key=api_key, base_url=base_url,
                idle_timeout=idle_timeout)
        except upstream.UpstreamError as second:
            second.tokens += first.tokens
            raise
        result[label] = {"reason": first.reason, "first_attempt_tokens": first.tokens}
        return thinking.annotate(result, payload_again), tokens + first.tokens


def _retry_payload(provider: str, payload: dict, reason: str | None, structured: bool) -> tuple[dict, str] | None:
    """The request to send once more after *reason*, and the answer's key that says so."""
    if reason == inline_tool_calls.INLINE_TOOL_CALLS_WITHOUT_TOOLS:
        note = {"role": "user", "content": inline_tool_calls.NO_TOOLS_NOTE}
        return {**payload, "messages": [*payload.get("messages", []), note]}, "inline_tool_calls_retry"
    if thinking.retry_without(provider, payload, reason, structured):
        return thinking.without_thinking(payload), "thinking_retry"
    return None
