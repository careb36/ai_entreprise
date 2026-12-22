"""The secret the backend shares with the proxy, asked on every route (issue #951).

With ``LLM_PROXY_INTERNAL_TOKEN`` set, every request but ``GET /health`` must
carry it in ``X-Internal-Token``; anything else answers 403
``internal_token_required`` before the quota, the catalogue or a provider is
touched. ``/health`` stays open: Docker and the backend's probe read it.
With the variable empty the routes stay open too, and the proxy says so once
when it starts; a company's own connection is refused then
(``connections.py``).
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Callable

from flask import jsonify, request

HEADER = "X-Internal-Token"
OPEN_PATHS = frozenset({"/health"})
UNSET_WARNING = (
    "LLM_PROXY_INTERNAL_TOKEN is not set: the proxy answers any caller that reaches it, "
    "with the deployment's provider keys. Set the same value for the backend and the proxy."
)


def configured() -> str:
    return os.getenv("LLM_PROXY_INTERNAL_TOKEN", "").strip()


def matches(headers) -> bool:
    """Whether *headers* carry the configured token (compared in constant time)."""
    token = configured()
    sent = str(headers.get(HEADER) or "")
    # Bytes: ``compare_digest`` refuses text with a non-ASCII character.
    return bool(token) and hmac.compare_digest(sent.encode(), token.encode())


def require():
    """The refusal of a request without the token, or ``None`` to go on."""
    if request.path in OPEN_PATHS or not configured() or matches(request.headers):
        return None
    return jsonify({
        "error": "internal_token_required",
        "message": f"the internal token is missing or wrong: send LLM_PROXY_INTERNAL_TOKEN in {HEADER}",
    }), 403


def warn_if_unset(warn: Callable[[str], None]) -> None:
    if not configured():
        warn(UNSET_WARNING)
