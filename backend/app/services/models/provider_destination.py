"""Where a company's provider connection may send its key (issue #955).

A Manager chooses the address, so a request to it goes through
``platform/egress.py``: the host is resolved once, refused unless every
address is public, and connected to by that address. A model server on the
operator's own computer or network (Ollama, LM Studio, vLLM) is a supported
use, and the operator allows it by naming its host in
``PROVIDER_PRIVATE_HOSTS``: ``host`` (any port) or ``host:port``, joined by
commas. A host is matched as it is written in the connection's address, never
by what it resolves to.

The decision is made here only. The LLM proxy, which sends the chat requests,
gets it with the connection (``for_proxy``) and refuses a connection that
arrives without one (``llm-proxy/connections.py``).
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from config import settings

from services.platform import egress


class DestinationRefused(ValueError):
    """The address may not be called; the message names what would allow it."""


def origin(url: str) -> tuple[str, str, int | None]:
    """Scheme, host and port: what decides who receives the key."""
    parts = urlsplit(url)
    default = {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, (parts.hostname or "").rstrip("."), parts.port or default


def operator_allowed(url: str) -> bool:
    """Whether the operator named the URL's host in ``PROVIDER_PRIVATE_HOSTS``."""
    _, host, port = origin(url)
    for raw in (settings.PROVIDER_PRIVATE_HOSTS or "").split(","):
        parts = urlsplit(f"//{raw.strip()}")
        try:
            listed_port = parts.port
        except ValueError:
            continue  # not a port: the entry allows nothing
        if (parts.hostname or "").rstrip(".") == host and listed_port in (None, port):
            return True
    return False


def _refusal(host: str, why: str) -> DestinationRefused:
    return DestinationRefused(
        f"{host}: {why}. A model server on a private network is used only when the "
        "operator lists its host in PROVIDER_PRIVATE_HOSTS"
    )


def check_written(url: str) -> None:
    """Refuse an address that names a private host outright, before it is
    stored. No lookup: a name is resolved when it is called."""
    if operator_allowed(url):
        return
    host = origin(url)[1]
    try:
        private = not egress.address_is_public(str(ipaddress.ip_address(host)))
    except ValueError:
        # A name with no dot is a machine or container of the local network.
        private = "." not in host or host.endswith((".localhost", ".internal"))
    if private:
        raise _refusal(host, "a private or local address")


def target(url: str) -> egress.Target:
    """Where to send a request for *url*, checked now."""
    try:
        return egress.pin(url, allow_private=operator_allowed(url))
    except egress.EgressRefused as exc:
        if "does not resolve" in str(exc):
            raise DestinationRefused(str(exc)) from exc
        raise _refusal(origin(url)[1], "resolves to a private address") from exc


def for_proxy(base_url: str) -> dict[str, str | bool]:
    """The decision as the LLM proxy reads it: the one address to connect to,
    or that the operator allowed the host as it is."""
    if operator_allowed(base_url):
        return {"operator_allowed": True}
    pinned = target(base_url)
    return {"address": urlsplit(pinned.connect_url).hostname or ""}
