"""Send a request to one checked address, as the host its URL names.

The backend resolves a company connection's host once and checks it
(``services/models/provider_destination.py``); ``sender`` connects to that
address, with the host in ``Host`` and, over https, in the TLS server name and
the certificate check. A name that would answer differently a second time is
never asked again. Redirects are not followed.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from urllib.parse import urlsplit, urlunsplit

import requests
from requests.adapters import HTTPAdapter


class _NamedAdapter(HTTPAdapter):
    """An https adapter that greets and verifies *host*, whatever the URL's."""

    def __init__(self, host: str):
        self._tls = {"server_hostname": host, "assert_hostname": host}
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **{**kwargs, **self._tls})

    def proxy_manager_for(self, proxy, **kwargs):
        return super().proxy_manager_for(proxy, **{**kwargs, **self._tls})


def pin(url: str, address: str) -> tuple[str, str]:
    """*url* with its host replaced by *address*, and the ``Host`` to send."""
    parts = urlsplit(url)
    literal = f"[{address}]" if ":" in address else address
    netloc = literal if parts.port is None else f"{literal}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, "")), parts.netloc


def sender(url: str, address: str | None) -> Callable[..., requests.Response]:
    """What ``upstream.post_upstream`` posts with, for a request to *url* on
    *address*; without one (a host the operator allowed), the URL as it is."""
    if address is None:
        return partial(requests.post, allow_redirects=False)
    session = requests.Session()
    host = urlsplit(url).hostname or ""
    if host != address:  # an address has no name to greet
        session.mount("https://", _NamedAdapter(host))
    return partial(session.post, allow_redirects=False)
