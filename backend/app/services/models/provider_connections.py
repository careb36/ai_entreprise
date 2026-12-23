"""A company's model provider connections (``models/provider.py``).

Where a connection's requests go, how its secrets are stored, what the API
shows of it, and the check that its key works. The key and the headers are
encrypted at rest (``crypto.py``) and never serialized: the API says whether
a key is set, and which header names are configured.

The base URL is the provider's own when the catalogue knows it
(``model_catalog.base_url_for``, from models.dev) and whatever the Manager
gives for ``openai-compatible``. ``provider_destination`` decides whether it
may be called: public addresses, and the private hosts the operator lists.
The key and the headers were given for one address, so they never follow a
connection to another (``set_base_url``).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from crypto import decrypt_value, encrypt_value
from models.provider import ProviderConnection

from services.contracts import refusals
from services.models import model_catalog, provider_client, provider_destination

OPENAI_COMPATIBLE = "openai-compatible"


VALIDATION_TIMEOUT_SECONDS = 15.0
_PROVIDER_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,64}$")
# Headers the backend sets itself; a connection may not override them.
_RESERVED_HEADERS = {"authorization", "host", "content-length", "content-type"}


class ProviderConfigError(ValueError):
    """A connection that cannot be stored as given; the message says why."""


def normalize_provider(provider: str) -> str:
    value = (provider or "").strip().lower()
    if not _PROVIDER_ID.match(value):
        raise ProviderConfigError(
            refusals.say("provider_id_invalid", compatible=OPENAI_COMPATIBLE)
        )
    return value


def normalize_base_url(provider: str, base_url: str | None) -> str:
    """The URL requests go to: the given one, else the known provider's."""
    url = (base_url or "").strip().rstrip("/")
    if not url:
        known = model_catalog.base_url_for(provider)
        if not known:
            raise ProviderConfigError(
                refusals.say("provider_url_missing", provider=provider)
            )
        return known
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ProviderConfigError(refusals.say("provider_url_invalid"))
    if parsed.username or parsed.password:
        raise ProviderConfigError(refusals.say("provider_url_credentials"))
    if parsed.query or parsed.fragment:
        raise ProviderConfigError(refusals.say("provider_url_query"))
    return url


def normalize_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in (headers or {}).items():
        key = str(name).strip()
        if not _HEADER_NAME.match(key):
            raise ProviderConfigError(refusals.say("header_name_invalid", header=name))
        if key.lower() in _RESERVED_HEADERS:
            raise ProviderConfigError(refusals.say("header_reserved", header=key))
        text = str(value)
        if "\n" in text or "\r" in text:
            raise ProviderConfigError(refusals.say("header_line_break", header=key))
        out[key] = text
    return out


def set_base_url(row: ProviderConnection, base_url: str | None) -> list[str]:
    """Point *row* at *base_url*. When its scheme, host or port changes, the
    stored key and headers are cleared, with the models the earlier host
    listed: they belong to the other address. Returns what was cleared;
    ``set_secrets`` then stores the ones given for the new one."""
    url = normalize_base_url(row.provider, base_url)
    if provider_destination.origin(url) == provider_destination.origin(row.base_url):
        row.base_url = url
        return []
    check_address(url)
    row.base_url = url
    cleared = [name for name in ("api_key", "headers") if getattr(row, name)]
    row.api_key = row.headers = None
    row.listed_models = []
    return cleared


def check_address(url: str) -> None:
    """Refuse to store an address the operator does not allow."""
    try:
        provider_destination.check_written(url)
    except provider_destination.DestinationRefused as exc:
        raise ProviderConfigError(refusals.of(exc)) from exc


def set_secrets(
    row: ProviderConnection,
    api_key: str | None = None,
    headers: dict[str, Any] | None = None,
) -> None:
    """Store a key and headers on *row*. ``None`` keeps what is there; an
    empty key or an empty map clears it."""
    if api_key is not None:
        key = api_key.strip()
        row.api_key = encrypt_value(key) if key else None
    if headers is not None:
        clean = normalize_headers(headers)
        row.headers = encrypt_value(json.dumps(clean)) if clean else None


def read_secrets(row: ProviderConnection) -> tuple[str | None, dict[str, str]]:
    """The key and headers in clear, for a request to the provider."""
    key = decrypt_value(row.api_key) if row.api_key else None
    headers = json.loads(decrypt_value(row.headers)) if row.headers else {}
    return key, headers


def serialize(row: ProviderConnection) -> dict[str, Any]:
    """What the API shows: never the key or the header values."""
    try:
        header_names = sorted(read_secrets(row)[1])
        readable = True
    except Exception:  # noqa: BLE001 - A key this deployment cannot read.
        header_names, readable = [], False
    return {
        "id": row.id,
        "company_id": row.company_id,
        "provider": row.provider,
        "name": row.name,
        "base_url": row.base_url,
        "api_key_set": bool(row.api_key),
        "header_names": header_names,
        "secrets_readable": readable,
        "enabled": row.enabled,
        "validated_at": row.validated_at.isoformat() if row.validated_at else None,
        "validation_ok": row.validation_ok,
        "validation_detail": row.validation_detail,
        "listed_models": list(row.listed_models or []),
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def validate(row: ProviderConnection, transport: Any = None) -> dict[str, Any]:
    """Ask the provider for its models with this connection's key.

    Lists models rather than sending a completion, so the check spends no
    tokens. Records the outcome on *row* (the caller commits) and returns
    it with the model ids the provider listed. The request itself goes
    through ``provider_client`` (*transport*: an httpx transport, for the
    tests)."""
    try:
        key, headers = read_secrets(row)
    except Exception as exc:  # noqa: BLE001 - Reported, not raised.
        return _record(
            row, False, f"the stored secrets cannot be read ({type(exc).__name__})"
        )
    request_headers = dict(headers)
    if key:
        request_headers["Authorization"] = f"Bearer {key}"
    try:
        status_code, body = provider_client.list_models(
            provider_destination.target(f"{row.base_url}/models"),
            request_headers,
            VALIDATION_TIMEOUT_SECONDS,
            transport,
        )
    except provider_destination.DestinationRefused as exc:
        return _record(row, False, str(exc))
    except provider_client.ProviderUnreachable as exc:
        return _record(row, False, f"could not reach {row.base_url}: {exc}")
    if status_code in (401, 403):
        return _record(row, False, f"the provider refused the key ({status_code})")
    if status_code >= 300:  # a redirect is not followed
        return _record(row, False, f"the provider answered {status_code}")
    try:
        data = json.loads(body).get("data") or []
        models = sorted(
            {str(m["id"]) for m in data if isinstance(m, dict) and m.get("id")}
        )
    except (ValueError, AttributeError, TypeError):
        return _record(row, False, "the provider's /models answer is not a model list")
    result = _record(row, True, f"{len(models)} models listed")
    row.listed_models = models
    result["models"] = models
    return result


def _record(row: ProviderConnection, ok: bool, detail: str) -> dict[str, Any]:
    row.validated_at = datetime.now(UTC).replace(tzinfo=None)
    row.validation_ok = ok
    row.validation_detail = detail[:500]
    return {"ok": ok, "detail": row.validation_detail, "models": []}


# A model of a company's connection, as an agent stores it: ``conn:<id>:<model>``.
CONNECTION_PREFIX = "conn:"


def model_ref(connection_id: int, model: str) -> str:
    return f"{CONNECTION_PREFIX}{connection_id}:{model}"


def parse_model_ref(model: str) -> tuple[int, str] | None:
    """``(connection_id, model)`` for a connection's model, else ``None``."""
    if not (model or "").startswith(CONNECTION_PREFIX):
        return None
    rest = model[len(CONNECTION_PREFIX) :]
    conn_id, _, name = rest.partition(":")
    if not conn_id.isdigit() or not name:
        raise ProviderConfigError(f"{model!r} is not conn:<id>:<model>")
    return int(conn_id), name


def proxy_route(
    model: str, company_id: int | None, engine: Any = None
) -> tuple[str, dict[str, str]]:
    """The model to send the proxy and the headers that route it.

    A plain model id passes through with no header. ``conn:<id>:<model>``
    loads the connection, checks it belongs to *company_id* and is enabled,
    and returns the headers that make the proxy call it with the company's
    key (``llm-proxy/connections.py``). Raises ``ProviderConfigError`` when
    that cannot be done, so the call fails with the reason instead of falling
    back to another provider."""
    import base64

    from config import settings

    ref = parse_model_ref(model)
    if ref is None:
        return model, {}
    conn_id, name = ref
    token = (settings.LLM_PROXY_INTERNAL_TOKEN or "").strip()
    if not token:
        raise ProviderConfigError(
            "company provider connections need LLM_PROXY_INTERNAL_TOKEN (backend and proxy)"
        )
    if company_id is None:
        raise ProviderConfigError(
            "a connection's model needs the company it belongs to"
        )
    from database import engine as default_engine
    from sqlmodel import Session

    with Session(engine or default_engine) as session:
        row = session.get(ProviderConnection, conn_id)
        if row is None or row.company_id != company_id:
            raise ProviderConfigError(
                f"provider connection {conn_id} is not this company's"
            )
        if not row.enabled:
            raise ProviderConfigError(f"provider connection {row.name!r} is disabled")
        key, headers = read_secrets(row)
        payload = {
            "name": row.name,
            "base_url": row.base_url,
            "api_key": key or "",
            "headers": headers,
        }
    try:
        payload["destination"] = provider_destination.for_proxy(payload["base_url"])
    except provider_destination.DestinationRefused as exc:
        raise ProviderConfigError(refusals.of(exc)) from exc
    encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return name, {"X-Provider-Connection": encoded, "X-Internal-Token": token}
