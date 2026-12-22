"""A company's own provider connection, sent by the backend for one request.

The backend (``services/provider_connections.py``) stores each company's
provider keys encrypted and, when an agent uses a model of one of them, sends
the connection with the request in ``X-Provider-Connection`` (base64 JSON:
``base_url``, ``api_key``, ``headers``, ``name``, ``destination``). The proxy then calls that
OpenAI-compatible endpoint with that key instead of its own, and the company's
token budget still applies (``X-Business-Unit-ID``).

The header is honoured only with ``X-Internal-Token`` equal to
``LLM_PROXY_INTERNAL_TOKEN``, a secret the backend and the proxy share: the
proxy's port can be reached from outside the backend, and without that check
anyone reaching it could make it call any URL with any key. With no token
configured, connections are refused. The key never reaches a log line or a
response.

``destination`` is the backend's decision on where that endpoint may be
(``services/models/provider_destination.py``, issue #955): the one public
address it resolved to, which the proxy connects to (``pinned.py``), or that
the operator allowed the host. A connection without one is refused, and a
redirect is never followed.
"""

from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import os
from urllib.parse import urlparse

import pinned
import thinking
from upstream import UpstreamError, check_openai_answer
from usage import openai_reported_count, openai_text, with_usage

CONNECTION_HEADER = "X-Provider-Connection"
TOKEN_HEADER = "X-Internal-Token"


class ConnectionRefused(Exception):
    """A connection header the proxy will not use; the message says why."""


def configured_token() -> str:
    return os.getenv("LLM_PROXY_INTERNAL_TOKEN", "").strip()


def _address(conn: dict) -> str | None:
    """The address to connect to, or ``None`` for a host the operator allowed."""
    destination = conn.get("destination")
    if not isinstance(destination, dict):
        raise ConnectionRefused("the connection's destination was not checked: run the same release of the backend and the proxy")
    if destination.get("operator_allowed") is True:
        return None
    try:
        return str(ipaddress.ip_address(str(destination.get("address") or "")))
    except ValueError as exc:
        raise ConnectionRefused("the connection's destination is not an address") from exc


def from_headers(headers) -> dict | None:
    """The connection the request carries, or ``None``; raises when refused."""
    raw = headers.get(CONNECTION_HEADER)
    if not raw:
        return None
    token = configured_token()
    if not token:
        raise ConnectionRefused("company connections are disabled: LLM_PROXY_INTERNAL_TOKEN is not set")
    if not hmac.compare_digest(str(headers.get(TOKEN_HEADER) or ""), token):
        raise ConnectionRefused("the internal token is missing or wrong")
    try:
        conn = json.loads(base64.b64decode(raw, validate=True).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ConnectionRefused("the connection header is not base64 JSON") from exc
    if not isinstance(conn, dict):
        raise ConnectionRefused("the connection header is not an object")
    base_url = str(conn.get("base_url") or "").rstrip("/")
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ConnectionRefused("the connection's base_url is not an http(s) URL")
    extra = conn.get("headers") or {}
    if not isinstance(extra, dict):
        raise ConnectionRefused("the connection's headers are not an object")
    return {
        "name": str(conn.get("name") or parsed.netloc),
        "base_url": base_url,
        "api_key": str(conn.get("api_key") or ""),
        "headers": {str(k): str(v) for k, v in extra.items()},
        "address": _address(conn),
    }


def request_headers(conn: dict) -> dict[str, str]:
    out = dict(conn["headers"])
    if conn["api_key"]:
        out["Authorization"] = f"Bearer {conn['api_key']}"
    return out


def redact(conn: dict, text: str) -> str:
    """*text* with the connection's key and header values replaced."""
    secrets = [conn.get("api_key") or "", *(conn.get("headers") or {}).values()]
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        text = text.replace(secret, "[redacted]")
    return text


def call(conn: dict, model: str, data: dict, post, timeout: float) -> tuple[dict, int]:
    """One chat completion on the connection's endpoint with its key.

    A provider or transport error that echoes the key or a header value is
    redacted before it travels on: the proxy answers and the backend logs it.
    """
    # DeepSeek's ``thinking`` field goes only to DeepSeek's own API, explicit.
    host = (urlparse(conn["base_url"]).hostname or "").lower()
    flavour = "deepseek" if host == "deepseek.com" or host.endswith(".deepseek.com") else "connection"
    payload = {**thinking.prepare(flavour, data), "model": model}
    url = f"{conn['base_url']}/chat/completions"
    headers = request_headers(conn)
    send = pinned.sender(url, conn["address"])
    if conn["address"] is not None:
        url, headers["Host"] = pinned.pin(url, conn["address"])
    try:
        status, result = post(conn["name"], model, url, headers, payload, timeout, send=send)
    except UpstreamError as exc:
        # The reason and the billed tokens travel on: dropping them turned a
        # named ``upstream_timeout`` into an anonymous failure (issue #916).
        clean = UpstreamError(
            exc.provider, exc.model, exc.status, redact(conn, str(exc.message)),
            retriable=exc.retriable, reason=exc.reason,
        )
        clean.tokens = exc.tokens
        raise clean from None
    # No choices, or an empty answer, is a named error here as on every route.
    check_openai_answer(conn["name"], model, status, result)
    thinking.annotate(result, payload)
    return with_usage(result, openai_reported_count(result), data.get("messages", []), openai_text(result))
