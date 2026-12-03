"""Reading a connection's directory, one person at a time, for the group sync
(issue #716; ``docs/design/sso-group-sync.md``).

``Reader`` holds one run's access token (in memory only, never stored),
paces its requests at ``SSO_GROUP_SYNC_REQUESTS_PER_MINUTE`` and turns each
answer into a ``ClaimReading`` reduced at once to what decision 4 keeps
(``sso_groups.directory_reading``): the mapped values seen, the count and the
sha256 of the whole list. The rest of the answer is dropped here.

- *Entra*: ``getMemberGroups`` by the person's object id. Each value must be
  a GUID (lower-cased); 11,000 ids or Graph's
  ``Directory_ResultSizeLimitExceeded`` is ``overage``.
- *Google*: ``groups.list`` by the person's Google id, up to
  ``GOOGLE_MAX_PAGES`` pages; each group's address is lower-cased; more pages
  than that is ``overage``. The token comes from an RS256 assertion signed
  here with the service account's key (RFC 7523), for the read-only scope
  only, acting as the delegated admin when one is set.

A ``404`` is the person unknown to the directory: ``absent``, which changes
nothing (R7). A value of the wrong shape is ``malformed``, which changes
nothing (R8). Every other refusal raises the adapter's named error, which
ends the run before anything is applied. Throttling (``429``, or ``503``
with ``Retry-After``) is waited out and retried ``IN_RUN_RETRIES`` times when
``Retry-After`` is at most ``IN_RUN_MAX_WAIT`` seconds (Microsoft's and
Google's guidance); otherwise it is raised with the wait asked, and the
scheduler backs off. A token refused with ``401`` in the middle of a run (it
expired) is asked again once.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import jwt

from services.platform import directory_client as client
from services.platform import sso_groups as rules
from services.platform import sso_metrics

HTTP_TRANSPORT: Any = None  # an httpx transport, for the tests
SLEEP: Callable[[float], None] = time.sleep
CLOCK: Callable[[], float] = time.monotonic
IN_RUN_RETRIES = 2
IN_RUN_MAX_WAIT = 10.0
GRAPH_MAX_GROUPS = 11_000  # what getMemberGroups answers at most
GOOGLE_MAX_PAGES = 50  # 50 pages of 200 groups
ASSERTION_SECONDS = 3600  # Google's maximum


class Pacer:
    """At most *per_minute* requests a minute, spaced evenly."""

    def __init__(self, per_minute: int):
        self.gap = 60.0 / per_minute if per_minute > 0 else 0.0
        self.last: float | None = None

    def wait(self) -> None:
        if self.gap and self.last is not None:
            remaining = self.gap - (CLOCK() - self.last)
            if remaining > 0:
                SLEEP(remaining)
        self.last = CLOCK()


def google_assertion(creds: dict[str, Any], now: int | None = None) -> str:
    """The signed JWT a service account exchanges for a token (RFC 7523)."""
    issued = int(time.time()) if now is None else now
    claims = {
        "iss": creds["client_id"],
        "scope": client.GOOGLE_SCOPE,
        "aud": client.GOOGLE_TOKEN,
        "iat": issued,
        "exp": issued + ASSERTION_SECONDS,
    }
    if creds.get("subject"):
        claims["sub"] = creds["subject"]
    headers = {"kid": creds["key_id"]} if creds.get("key_id") else None
    return jwt.encode(claims, creds["secret"], algorithm="RS256", headers=headers)


class Reader:
    """One run's reads of one connection's directory."""

    def __init__(
        self,
        provider: str,
        tenant: str | None,
        creds: dict[str, Any],
        *,
        timeout: float,
        per_minute: int,
    ):
        if provider not in ("entra", "google"):
            raise ValueError(f"no directory reader for {provider!r}")
        self.provider, self.tenant, self.creds = provider, tenant, creds
        self.timeout = timeout
        self.pacer = Pacer(per_minute)
        self.requests = 0
        self.retry_after: float | None = None
        self._token: str | None = None

    def _call(self, fn, *args, **kwargs):
        """One request, paced, counted, retried on a short throttle."""
        for attempt in range(IN_RUN_RETRIES + 1):
            self.pacer.wait()
            self.requests += 1
            try:
                answer = fn(
                    *args, timeout=self.timeout, transport=HTTP_TRANSPORT, **kwargs
                )
            except client.DirectoryThrottled as exc:
                sso_metrics.record_sync_request(self.provider, "throttled")
                wait = exc.retry_after
                if (
                    attempt < IN_RUN_RETRIES
                    and wait is not None
                    and wait <= IN_RUN_MAX_WAIT
                ):
                    SLEEP(wait)
                    continue
                self.retry_after = wait
                raise
            except client.DirectoryNotFound:
                sso_metrics.record_sync_request(self.provider, "ok")
                raise
            except client.DirectoryError:
                sso_metrics.record_sync_request(self.provider, "failed")
                raise
            sso_metrics.record_sync_request(self.provider, "ok")
            return answer
        raise AssertionError("unreachable")  # pragma: no cover

    def token(self) -> str:
        if self._token is None:
            if self.provider == "entra":
                self._token = self._call(
                    client.entra_token,
                    self.tenant or "",
                    self.creds["client_id"],
                    self.creds["secret"],
                )
            else:
                self._token = self._call(
                    client.google_token, google_assertion(self.creds)
                )
        return self._token

    def read(self, directory_id: str, mapped: set[str]) -> rules.ClaimReading:
        """The person's reading; raises the adapter's error for a failure."""
        fresh = self._token is None
        try:
            return self._read(directory_id, mapped)
        except client.DirectoryRefused as exc:
            if fresh or exc.status != 401:
                raise
            self._token = None  # expired during the run: ask once more
            return self._read(directory_id, mapped)

    def _read(self, directory_id: str, mapped: set[str]) -> rules.ClaimReading:
        token = self.token()
        try:
            if self.provider == "entra":
                return self._entra(token, directory_id, mapped)
            return self._google(token, directory_id, mapped)
        except client.DirectoryNotFound:
            return rules.ClaimReading(rules.ABSENT)

    def _entra(self, token: str, oid: str, mapped: set[str]) -> rules.ClaimReading:
        try:
            raw = self._call(client.entra_member_groups, token, oid)
        except client.DirectoryTooMany:
            return rules.ClaimReading(rules.OVERAGE)
        if len(raw) >= GRAPH_MAX_GROUPS:
            return rules.ClaimReading(rules.OVERAGE)
        if any(not isinstance(v, str) or not client.GUID_RE.match(v) for v in raw):
            return rules.ClaimReading(rules.MALFORMED)
        return rules.directory_reading((v.lower() for v in raw), mapped)

    def _google(
        self, token: str, user_key: str, mapped: set[str]
    ) -> rules.ClaimReading:
        values: set[str] = set()
        page: str | None = None
        for _ in range(GOOGLE_MAX_PAGES):
            groups, page = self._call(
                client.google_groups, token, user_key, page_token=page
            )
            for group in groups:
                email = group.get("email") if isinstance(group, dict) else None
                if not isinstance(email, str) or not rules.GROUP_ADDRESS_RE.match(
                    email
                ):
                    return rules.ClaimReading(rules.MALFORMED)
                values.add(email.lower())
            if page is None:
                return rules.directory_reading(values, mapped)
        return rules.ClaimReading(rules.OVERAGE)
