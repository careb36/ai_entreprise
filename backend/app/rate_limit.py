"""One request budget per caller over the whole API (issue #954).

``RateLimitMiddleware`` counts every HTTP request against
``RATE_LIMIT_DEFAULT``, whatever its route, and answers 429 with
``Retry-After`` once the caller's budget is spent (OWASP API Security Top 10
2023, API4; RFC 6585 §4). The limits a route sets for itself
(``security.limiter``) come on top.

**Why not slowapi's middleware.** Read in slowapi 0.1.10: a default limit is
counted per URL, so a caller had as many budgets as there are paths;
``SlowAPIMiddleware`` is a ``BaseHTTPMiddleware``, and ``SlowAPIASGIMiddleware``
holds the start of a response back until its first body chunk and sends that
start again before every later one, which an event stream does not survive.
This one is plain ASGI: a request within budget is passed on with the
server's own ``receive`` and ``send``, so a stream is untouched. It uses the
same storage as slowapi (``RATE_LIMIT_STORAGE_URI``).

**The caller** (``caller_key``) is the signed-in person, else a known API
token, else the client's address as ``security.TrustedProxyMiddleware``
resolved it, so people behind one proxy each have their own budget. A
credential names its own budget only once the platform has checked it: an
access token's signature is checked here, an API token is known after
``auth_deps`` first accepted it. Anything else counts on the address.
"""

import hashlib
import math
import threading
import time
from collections import OrderedDict
from functools import lru_cache

import auth_tokens
import session_cookies
from config import settings
from fastapi import Request
from limits import RateLimitItem, parse_many
from limits.errors import StorageError
from logging_config import logger
from services.platform import in_process_principal
from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# The identifier the whole API's budget is counted under, beside the caller.
API_SCOPE = "api"
KNOWN_TOKENS_MAX = 10_000

_known_tokens: OrderedDict[str, None] = OrderedDict()
_known_tokens_lock = threading.Lock()
_storage_warned_at = -math.inf


@lru_cache(maxsize=8)
def parse_budget(value: str) -> tuple[RateLimitItem, ...]:
    """The limits of ``RATE_LIMIT_DEFAULT`` (``1200/minute``, or several joined
    by a comma); empty means none. A malformed value raises ``ValueError``
    naming the setting: a typo must not quietly lift the budget."""
    if not value.strip():
        return ()
    try:
        return tuple(parse_many(value))
    except ValueError as exc:
        raise ValueError(
            f"RATE_LIMIT_DEFAULT is {value!r}, which is not a rate such as "
            "1200/minute (leave it empty for no budget)"
        ) from exc


def is_probe(path: str) -> bool:
    """Whether *path* is a health route or the Prometheus scrape: neither may
    fail because of who else shares the prober's address."""
    return path in ("/health", "/metrics") or path.startswith("/health/")


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def remember_api_token(raw: str) -> None:
    """*raw* was just accepted as an API token: from now on this process
    counts its requests on the token, not on the address."""
    digest = _digest(raw)
    with _known_tokens_lock:  # requests are authenticated on several threads
        _known_tokens[digest] = None
        _known_tokens.move_to_end(digest)
        while len(_known_tokens) > KNOWN_TOKENS_MAX:
            _known_tokens.popitem(last=False)


def _person(raw: str) -> str | None:
    """The person a correctly signed, unexpired access token names."""
    try:
        return f"user:{int(auth_tokens.decode_access_token(raw)['sub'])}"
    except (auth_tokens.AuthTokenError, KeyError, TypeError, ValueError):
        return None


def caller_key(request: Request) -> str:
    """Whose budget *request* spends. As in ``auth_deps``, an Authorization
    header wins over the session cookie."""
    scheme, _, bearer = request.headers.get("Authorization", "").partition(" ")
    bearer = bearer.strip()
    if scheme.lower() == "bearer" and bearer:
        digest = _digest(bearer)
        key = f"token:{digest}" if digest in _known_tokens else _person(bearer)
    else:
        cookie = request.cookies.get(session_cookies.SESSION_COOKIE)
        key = _person(cookie) if cookie else None
    return key or f"address:{get_remote_address(request)}"


def refusal(limiter: Limiter, item: RateLimitItem, ids: list[str], scope: str):
    """The 429 for the spent *item*: when to ask again, in ``Retry-After``
    and in the body. *scope* is ``api`` (every request waits) or ``route``."""
    try:
        reset = limiter.limiter.get_window_stats(item, *ids).reset_time
        wait = max(1, math.ceil(reset - time.time()))
    except StorageError:  # after the count: the whole window is a safe answer
        wait = item.get_expiry()
    return JSONResponse(
        status_code=429,
        content={
            "detail": {
                "code": "rate_limited",
                "scope": scope,
                "message": f"Too many requests. Try again in {wait} seconds.",
                "retry_after_seconds": wait,
            },
            "error": f"Rate limit exceeded: {item}",
        },
        headers={"Retry-After": str(wait)},
    )


def _spent(limiter: Limiter, key: str) -> RateLimitItem | None:
    """Count one request of *key*; the limit it exceeded, or ``None``.

    An unreachable storage lets the request through and says so at most once
    a minute: the budget protects availability, so losing its counter must not
    take the API down."""
    global _storage_warned_at
    try:
        for item in parse_budget(settings.RATE_LIMIT_DEFAULT):
            if not limiter.limiter.hit(item, API_SCOPE, key):
                return item
    except StorageError as exc:
        now = time.monotonic()
        if now - _storage_warned_at >= 60:
            _storage_warned_at = now
            logger.warning(
                "rate limit storage failed (%s): requests are not counted",
                type(exc.storage_error).__name__,
            )
    return None


class RateLimitMiddleware:
    """Holds each caller to ``RATE_LIMIT_DEFAULT`` (see the module)."""

    def __init__(self, app: ASGIApp, limiter: Limiter):
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and not is_probe(scope["path"])
            # The platform's own work for an owner action, not a network caller.
            and in_process_principal.from_scope(scope) is None
        ):
            key = caller_key(Request(scope))
            item = _spent(self.limiter, key)
            if item is not None:
                response = refusal(self.limiter, item, [API_SCOPE, key], API_SCOPE)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def setup_rate_limit(app, limiter: Limiter) -> None:
    """Add the budget to *app*. Call it before the CORS middleware is added,
    so it runs inside it: a browser on another origin can then read the 429,
    and a preflight is not counted."""
    budget = parse_budget(settings.RATE_LIMIT_DEFAULT)  # refuse a malformed one
    app.add_middleware(RateLimitMiddleware, limiter=limiter)
    logger.info(
        "request budget per caller: %s",
        ", ".join(str(item) for item in budget) or "none (RATE_LIMIT_DEFAULT is empty)",
    )
