"""
Global exception handlers for the Fabrique Enterprise API.

An unhandled exception answers 500 with an error id and nothing else
(WSTG-v42-ERRH-01, ERRH-02): no traceback, no exception text, no path. The
traceback goes to the backend's own log under that id, where an operator
finds it. Two optional notices carry a redacted report, never the traceback,
the message, a file path or a request body (issue #541):

- ``system.maintenance.create_ticket`` on NATS, the internal bus;
- a POST to ``ERROR_REPORT_URL``, off unless the operator sets it (https only).

A report holds the error id, the exception's class, the route template
(``/v1/sprints/{sprint_id}``, never the concrete path or query) and the
method, plus ``ERROR_REPORT_SOURCE`` when set.

A request that fails validation answers 422 with each error's ``type``,
``loc`` and ``msg``, without FastAPI's ``input`` and ``ctx``: the value sent
can be a password or a key, and the answer does not repeat it.

A refusal said with a code (``services/contracts/refusals.py``) answers
``detail`` as the string it always was, with ``code`` and ``params`` beside it.
"""

import json
import secrets
import traceback

from config import settings
from fastapi import Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from logging_config import logger
from security import apply_security_headers
from services.contracts import refusals
from starlette.exceptions import HTTPException as StarletteHTTPException

TICKET_SUBJECT = "system.maintenance.create_ticket"
REPORT_TIMEOUT_SECONDS = 2.0


def _route_template(request: Request) -> str:
    """The matched route's template, or ``unmatched``; never the raw path."""
    route = request.scope.get("route")
    template = getattr(route, "path_format", None) or getattr(route, "path", None)
    return template if isinstance(template, str) else "unmatched"


def error_report(request: Request, exc: Exception, error_id: str) -> dict:
    """The redacted report of one unhandled error."""
    report = {
        "error_id": error_id,
        "error_type": type(exc).__name__,
        "method": request.method,
        "route": _route_template(request),
    }
    source = (settings.ERROR_REPORT_SOURCE or "").strip()
    if source:
        report["source"] = source[:100]
    return report


async def _post_report(report: dict) -> None:
    """POST *report* to ``ERROR_REPORT_URL`` when the operator set one."""
    url = (settings.ERROR_REPORT_URL or "").strip()
    if not url:
        return
    if not url.startswith("https://"):
        logger.warning("ERROR_REPORT_URL is not https: the error report is not sent")
        return
    try:
        from services.integrations import webhook_client

        body = json.dumps(report, sort_keys=True).encode()
        await webhook_client.post_json(url, body, REPORT_TIMEOUT_SECONDS)
    except Exception as report_exc:  # noqa: BLE001 - Reporting must not replace the original error.
        logger.warning(
            "error report %s not sent: %s",
            report["error_id"],
            type(report_exc).__name__,
        )


async def _publish_ticket(request: Request, report: dict) -> None:
    nats = getattr(request.app.state, "nats_client", None)
    if not nats:
        return
    try:
        await nats.publish(
            TICKET_SUBJECT,
            json.dumps(
                {
                    "subject": f"[SYSTEM ERROR] {report['error_type']} on {report['route']}",
                    "priority": "critical",
                    **report,
                },
                sort_keys=True,
            ).encode(),
        )
    except Exception:  # noqa: BLE001, S110 - Ticket publishing is best-effort during error handling.
        pass


VALIDATION_ERROR_KEYS = ("type", "loc", "msg")
# What ``ctx`` may add: a limit the field declares (it is in the OpenAPI
# document), never what was sent.
VALIDATION_LIMITS = (
    "max_length",
    "min_length",
    "ge",
    "gt",
    "le",
    "lt",
    "expected",
)


def validation_errors(exc: RequestValidationError) -> list[dict]:
    """Each validation error as its type, location and message only.

    FastAPI's default 422 also returns ``input`` (the value sent, which can be
    a password, a provider key or a webhook secret) and ``ctx``; neither is
    needed to correct the request (WSTG-v42-ERRH-01, issue #541). The limit the
    field declares goes in ``params``, and a validator's own refusal brings its
    ``code``, so the page can word both (issue #1010).
    """
    errors = []
    for error in exc.errors():
        kept = {k: error[k] for k in VALIDATION_ERROR_KEYS if k in error}
        kept["loc"] = list(kept.get("loc", ()))
        kept.update(_validation_words(error.get("ctx") or {}))
        errors.append(kept)
    return errors


def _validation_words(ctx: dict) -> dict:
    """The code of a validator's refusal, or the limits the field declares."""
    raised = ctx.get("error")
    if isinstance(raised, ValueError):
        return refusals.beside(refusals.of(raised))
    limits = {
        name: ctx[name]
        for name in VALIDATION_LIMITS
        if isinstance(ctx.get(name), int | float | str)
    }
    return {"params": limits} if limits else {}


def register_exception_handlers(app):
    """Register global exception handlers on the FastAPI app."""

    @app.exception_handler(StarletteHTTPException)
    async def refusal_handler(request: Request, exc: StarletteHTTPException):
        """FastAPI's own answer, with the ``code`` and ``params`` of a refusal
        said through ``services/contracts/refusals.py`` beside ``detail``."""
        words = refusals.beside(exc.detail)
        if not words:
            return await http_exception_handler(request, exc)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail, **words},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ):
        """422 with what is wrong and where, never the value that was sent."""
        return JSONResponse(status_code=422, content={"detail": validation_errors(exc)})

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        """Log the traceback under an error id; answer 500 with the id only."""
        error_id = secrets.token_hex(8)
        logger.error(
            "unhandled %s on %s %s [error_id=%s]\n%s",
            type(exc).__name__,
            request.method,
            _route_template(request),
            error_id,
            "".join(traceback.format_exception(exc))[-4000:],
        )
        report = error_report(request, exc, error_id)
        await _publish_ticket(request, report)
        await _post_report(report)
        return apply_security_headers(
            JSONResponse(
                status_code=500,
                content={"detail": "Internal server error", "error_id": error_id},
            )
        )
