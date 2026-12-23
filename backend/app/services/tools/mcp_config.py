"""The MCP servers a company configures, read from and written to the database.

The input is the ``mcpServers`` map every MCP client understands (Claude
Desktop, Cursor, OpenHands): ``{"github": {"command": "npx", "args": [...],
"env": {...}}, "docs": {"url": "https://...", "headers": {...}}}``. A server
declaring ``command`` is a stdio server; one declaring ``url`` speaks
streamable HTTP unless its ``type``/``transport`` says ``sse``. Unknown keys
are dropped, as OpenHands does (``drop_unknown_mcp_server_fields``).

Secrets (``env``, ``headers``) are encrypted with the Fernet key and the API
only ever lists their names (``serialize``); ``connection_spec`` decrypts them
for the client, inside the backend.

What may be saved and started is the operator's (``mcp_policy``): a stdio
server only for a command on ``MCP_STDIO_ALLOWED_COMMANDS``, an HTTP server
only on a public https URL. ``start_refusal`` re-checks a stored row, since
the allowlist can shrink after it was saved, and ``audit_start`` records each
start in the company's audit chain before it happens.

``readOnlyTools`` names the server's tools the company holds to be read-only
(issue #934): a Manager's decision, audited when it changes, and the only
thing that keeps an MCP call from raising a delivery's risk tier or lets it
run beside other reads. A tool's ``readOnlyHint`` is the server's claim.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import crypto
from models.mcp import MCP_TRANSPORTS, McpServer
from sqlmodel import Session, select

from services.contracts import refusals
from services.platform.agent_service import AgentService
from services.tools import mcp_policy

NAME_LIMIT = 64
READ_ONLY_TOOLS_LIMIT = 200  # A Manager's list, bounded like any input.
# Names the built-in toolboxes use for their tools (``<name>__<tool>``).
RESERVED_SERVER_NAMES = {"workspace", "research", "board", "results"}
_TRANSPORT_ALIASES = {
    "streamable-http": "http",
    "streamable_http": "http",
    "shttp": "http",
    "http": "http",
    "sse": "sse",
    "stdio": "stdio",
}


class McpConfigError(ValueError):
    """A server definition the backend refuses, with the reason."""


def _string_map(value: Any, field: str, name: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, Mapping) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise McpConfigError(refusals.say("mcp_map", server=name, key=field))
    return dict(value)


def normalize_server(name: str, raw: Any, *, resolve: bool = True) -> dict[str, Any]:
    """One server from the ``mcpServers`` map, validated and in the row's shape.

    Returns the row fields plus ``env`` and ``headers`` in clear; the caller
    stores those through ``store_secrets``. A stdio command must be on the
    operator's allowlist and a URL public (resolved unless not *resolve*).
    """
    name = (name or "").strip()
    if not name or len(name) > NAME_LIMIT or "__" in name:
        raise McpConfigError(
            refusals.say("mcp_name_invalid", server=name, limit=NAME_LIMIT)
        )
    if name.lower() in RESERVED_SERVER_NAMES:
        # The built-in toolboxes (``services/developer_tools.py``) own it.
        raise McpConfigError(refusals.say("mcp_name_reserved", server=name))
    if not isinstance(raw, Mapping):
        raise McpConfigError(refusals.say("mcp_not_object", server=name))
    declared = raw.get("transport", raw.get("type"))
    transport = None
    if declared is not None:
        transport = _TRANSPORT_ALIASES.get(str(declared).strip().lower())
        if transport is None:
            raise McpConfigError(
                refusals.say(
                    "mcp_transport_unknown",
                    server=name,
                    transport=declared,
                    allowed=MCP_TRANSPORTS,
                )
            )
    command = raw.get("command")
    url = raw.get("url")
    if transport is None:
        transport = "stdio" if command else "http"
    if transport == "stdio" and not (isinstance(command, str) and command.strip()):
        raise McpConfigError(refusals.say("mcp_needs_command", server=name))
    if transport != "stdio" and not (isinstance(url, str) and url.strip()):
        raise McpConfigError(
            refusals.say("mcp_needs_url", server=name, transport=transport)
        )
    args = raw.get("args") or []
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise McpConfigError(refusals.say("mcp_args_list", server=name))
    roles = raw.get("roles") or []
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        raise McpConfigError(refusals.say("mcp_roles_list", server=name))
    read_only = raw.get("readOnlyTools") or []
    if (
        not isinstance(read_only, list)
        or len(read_only) > READ_ONLY_TOOLS_LIMIT
        or not all(
            isinstance(t, str) and 0 < len(t.strip()) <= NAME_LIMIT * 2
            for t in read_only
        )
    ):
        raise McpConfigError(
            refusals.say("mcp_read_only_list", server=name, limit=READ_ONLY_TOOLS_LIMIT)
        )
    timeout = raw.get("timeout")
    if timeout is not None and (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or timeout <= 0
    ):
        raise McpConfigError(refusals.say("mcp_timeout_invalid", server=name))
    env = _string_map(raw.get("env"), "env", name)
    headers = _string_map(raw.get("headers"), "headers", name)
    cwd = raw.get("cwd") if isinstance(raw.get("cwd"), str) else None
    try:
        if transport == "stdio":
            mcp_policy.check_stdio(command.strip(), args, env.keys(), cwd)
        else:
            mcp_policy.check_url(url, resolve=resolve)
    except mcp_policy.McpPolicyError as exc:
        raise McpConfigError(
            refusals.say("mcp_server_problem", server=name, problem=refusals.of(exc))
        ) from exc
    return {
        "name": name,
        "transport": transport,
        "url": url.strip() if transport != "stdio" and isinstance(url, str) else None,
        "command": command.strip() if transport == "stdio" else None,
        "args": list(args) if transport == "stdio" else [],
        "cwd": cwd if transport == "stdio" else None,
        "env": env,
        "headers": headers,
        "roles": roles,
        "read_only_tools": sorted({t.strip() for t in read_only}),
        "enabled": bool(raw.get("enabled", True)),
        "description": raw.get("description")
        if isinstance(raw.get("description"), str)
        else None,
        "timeout_seconds": float(timeout) if timeout is not None else None,
    }


def parse_mcp_servers(
    payload: Any, *, resolve: bool = True
) -> dict[str, dict[str, Any]]:
    """The ``mcpServers`` map (or a bare map of servers), each one normalized."""
    servers = payload
    if isinstance(payload, Mapping) and "mcpServers" in payload:
        servers = payload.get("mcpServers") or {}
    if not isinstance(servers, Mapping):
        raise McpConfigError(refusals.say("mcp_not_a_map"))
    if not servers:
        raise McpConfigError(refusals.say("mcp_no_servers"))
    return {
        name: normalize_server(name, raw, resolve=resolve)
        for name, raw in servers.items()
    }


def store_secrets(env: Mapping[str, str], headers: Mapping[str, str]) -> str | None:
    if not env and not headers:
        return None
    return crypto.encrypt_value(
        json.dumps({"env": dict(env), "headers": dict(headers)})
    )


def load_secrets(stored: str | None) -> dict[str, dict[str, str]]:
    if not stored:
        return {"env": {}, "headers": {}}
    data = json.loads(crypto.decrypt_value(stored))
    return {
        "env": dict(data.get("env") or {}),
        "headers": dict(data.get("headers") or {}),
    }


def secret_names(stored: str | None) -> dict[str, list[str]]:
    """The names of a server's secrets, never their values."""
    try:
        secrets = load_secrets(stored)
    except Exception:  # noqa: BLE001 - A row this key cannot read still lists as a server.
        return {"env_keys": [], "header_names": [], "secrets_readable": False}
    return {
        "env_keys": sorted(secrets["env"]),
        "header_names": sorted(secrets["headers"]),
        "secrets_readable": True,
    }


def apply(server: McpServer, fields: Mapping[str, Any]) -> McpServer:
    """Write a normalized definition onto a row (new or existing)."""
    for key in (
        "name",
        "transport",
        "url",
        "command",
        "args",
        "cwd",
        "roles",
        "read_only_tools",
        "enabled",
        "description",
        "timeout_seconds",
    ):
        setattr(server, key, fields[key])
    server.secrets = store_secrets(fields["env"], fields["headers"])
    server.updated_at = datetime.now(UTC).replace(tzinfo=None)
    return server


def upsert_servers(
    session: Session,
    company_id: int,
    definitions: Mapping[str, Mapping[str, Any]],
    actor: str | None,
) -> list[McpServer]:
    """Create or replace, by name, the company's servers in *definitions*."""
    existing = {
        row.name: row
        for row in session.exec(
            select(McpServer).where(McpServer.company_id == company_id)
        ).all()
    }
    rows = []
    for name, fields in definitions.items():
        row = existing.get(name) or McpServer(
            company_id=company_id,
            name=name,
            transport=fields["transport"],
            created_by=actor,
        )
        before = sorted(row.read_only_tools or [])
        apply(row, fields)
        if before != list(row.read_only_tools or []):
            # The list keeps calls from raising the risk tier: who changed it
            # is in the audit chain (issue #934).
            _audit_read_only(session, company_id, name, before, row, actor)
        session.add(row)
        rows.append(row)
    session.commit()
    for row in rows:
        session.refresh(row)
    return rows


def _audit_read_only(
    session: Session,
    company_id: int,
    name: str,
    before: list[str],
    row: McpServer,
    actor: str | None,
) -> None:
    AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"mcp:{company_id}:{name}",
        agent_id=actor or "unknown",
        action="mcp_read_only_tools_set",
        details={"company_id": company_id, "server": name},
        result={"before": before, "after": list(row.read_only_tools or [])},
        decision_signature=None,
        cost_tokens=0,
        commit=False,  # Committed with the change it records.
    )


def serialize(server: McpServer) -> dict[str, Any]:
    """The server as the API shows it: configuration in full, secrets by name."""
    return {
        "id": server.id,
        "company_id": server.company_id,
        "name": server.name,
        "transport": server.transport,
        "url": server.url,
        "command": server.command,
        "args": list(server.args or []),
        "cwd": server.cwd,
        "roles": list(server.roles or []),
        "read_only_tools": list(server.read_only_tools or []),
        "enabled": server.enabled,
        "description": server.description,
        "timeout_seconds": server.timeout_seconds,
        "created_by": server.created_by,
        "created_at": server.created_at.isoformat() if server.created_at else None,
        "updated_at": server.updated_at.isoformat() if server.updated_at else None,
        "start_refused": start_refusal(server),
        **secret_names(server.secrets),
    }


def start_refusal(server: McpServer) -> str | None:
    """Why this deployment would not start the stored server now, or ``None``.

    Reads only the row and the operator's settings: it starts nothing and
    resolves nothing (the URL's address is checked when connecting).
    """
    try:
        if server.transport == "stdio":
            env_keys = secret_names(server.secrets)["env_keys"]
            mcp_policy.check_stdio(server.command, server.args, env_keys, server.cwd)
        elif server.transport in ("http", "sse"):
            mcp_policy.check_url(server.url, resolve=False)
        else:
            return f"unknown transport {server.transport!r}"
    except mcp_policy.McpPolicyError as exc:
        return refusals.of(exc)
    return None


def audit_start(
    session: Session,
    server: McpServer | Mapping[str, Any],
    company_id: int,
    actor: str,
    purpose: str,
    refused: str | None = None,
) -> None:
    """One audit row for a start of *server* (or its refusal), committed.

    Names the command or the host, never an argument's value or a secret.
    """

    def get(key: str) -> Any:
        return server.get(key) if isinstance(server, Mapping) else getattr(server, key)

    transport = get("transport")
    target: dict[str, Any] = {"transport": transport}
    if transport == "stdio":
        target["command"] = get("command")
        target["args_count"] = len(get("args") or [])
    else:
        try:
            target["host"] = urlsplit(str(get("url") or "")).hostname
        except ValueError:  # A malformed URL is audited without a host.
            target["host"] = None
    AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"mcp:{company_id}:{get('name')}",
        agent_id=actor,
        action="mcp_server_start_refused" if refused else "mcp_server_start",
        details={"company_id": company_id, "server": get("name"), "purpose": purpose},
        result={**target, "refused": refused} if refused else target,
        decision_signature=None,
        cost_tokens=0,
    )
    session.commit()


def connection_spec(server: McpServer) -> dict[str, Any]:
    """What the client needs to connect, secrets decrypted. Backend-internal."""
    secrets = load_secrets(server.secrets)
    return {
        "name": server.name,
        "transport": server.transport,
        "url": server.url,
        "command": server.command,
        "args": list(server.args or []),
        "cwd": server.cwd,
        "env": secrets["env"],
        "headers": secrets["headers"],
        "timeout_seconds": server.timeout_seconds,
        "read_only_tools": list(server.read_only_tools or []),
    }


def servers_for_role(
    session: Session, company_id: int, role: str | None
) -> list[McpServer]:
    """The company's enabled servers whose roles include *role* (or name none)."""
    rows = session.exec(
        select(McpServer)
        .where(McpServer.company_id == company_id, McpServer.enabled.is_(True))  # type: ignore[union-attr]
        .order_by(McpServer.name)
    ).all()
    wanted = (role or "").strip().lower()
    return [
        row
        for row in rows
        if not row.roles or wanted in {str(r).strip().lower() for r in row.roles}
    ]
