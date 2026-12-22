"""Record chat transcripts for keyless replay in tests (issue #892).

Off unless ``LLM_RECORD_DIR`` names a directory. Then every
``/v1/chat/completions`` exchange is appended, as one JSON line, to
``<LLM_RECORD_DIR>/<role>.jsonl``, the role being the backend's
``X-Agent-Role`` header. A line holds:

- ``role`` and ``call``: the role and the 0-based order of this call among
  the role's calls, the key ``scripts/e2e/llm_replay.py`` replays by;
- ``request``: the body the backend sent;
- ``response``: the status and body the proxy answered;
- ``upstream``: each provider call the proxy made for it, the provider's raw
  answer (``body``) or its error (``error``), so a test can feed the real
  proxy what the provider said and check what the proxy makes of it.

Only bodies are written, never a header: the provider keys travel in
headers, and so do a company connection's key and the internal token. A key
the proxy is configured with, the internal token, and anything shaped like a
bearer token or a provider key is replaced by ``[REDACTED]`` in what is
written. The directory holds at most ``LLM_RECORD_MAX_BYTES`` (10 MB by
default); past it the exchange is left out and a warning logged once.

The call order is taken under an exclusive lock on the role's file, so
several gunicorn workers number one role's calls without a gap. Calls of one
role that run concurrently are numbered in the order they finish; replaying
them assumes the same order, the limit DeepSeek Harness's ``llm-replay``
names for sibling sessions.

A recording is a test fixture, never evidence: it is what one run of a
model said, kept to replay the shape of real output.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable, Iterable
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - the proxy runs on Linux
    fcntl = None

from flask import g, has_request_context, request

logger = logging.getLogger("llm-proxy")

FORMAT = "fabrique-llm-recording/1"
DEFAULT_MAX_BYTES = 10_000_000
REDACTED = "[REDACTED]"
CHAT_PATH = "/v1/chat/completions"
# Bearer tokens and the shapes of provider keys (OpenAI-style ``sk-``,
# Google's ``AIza``), wherever they appear in a body.
_KEY_SHAPES = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._~+/-]{8,}=*|\bsk-[A-Za-z0-9_-]{16,}|\bAIza[0-9A-Za-z_-]{30,})"
)
_ROLE_FILE = re.compile(r"[^A-Za-z0-9_.-]+")


def role_file(role: str) -> str:
    """The file a role's calls go to: its name with anything unsafe replaced."""
    name = _ROLE_FILE.sub("_", role.strip()).strip("._") or "unknown"
    return f"{name}.jsonl"


def redact(text: str, secrets: Iterable[str]) -> str:
    """*text* with every secret value and key-shaped token replaced."""
    for secret in sorted({s for s in secrets if s and len(s) >= 8}, key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    return _KEY_SHAPES.sub(REDACTED, text)


class Recorder:
    """Appends each chat exchange of *app* to *directory* (see the module doc)."""

    def __init__(self, directory: str, max_bytes: int, secrets: Callable[[], Iterable[str]]):
        self.directory = Path(directory)
        self.max_bytes = max_bytes
        self._secrets = secrets
        self._warned = False
        self._app = None
        self._upstream = None
        self._original_post = None

    # --- hooks ---
    def install(self, app, upstream_module) -> Recorder:
        self.directory.mkdir(parents=True, exist_ok=True)
        self._app, self._upstream = app, upstream_module
        self._original_post = upstream_module.post_upstream
        upstream_module.post_upstream = self._post
        # The registry itself, not ``app.after_request``: a test installs a
        # recorder on an app that has already served requests.
        app.after_request_funcs.setdefault(None, []).append(self._after)
        return self

    def uninstall(self) -> None:
        if self._upstream is not None and self._original_post is not None:
            self._upstream.post_upstream = self._original_post
        if self._app is not None:
            funcs = self._app.after_request_funcs.get(None, [])
            if self._after in funcs:
                funcs.remove(self._after)
        self._app = self._upstream = self._original_post = None

    def _post(self, provider, model, *args, **kwargs):
        """``upstream.post_upstream``, noting the provider's raw answer (never the headers).

        Every other argument (``url``, ``headers``, ``payload``, ``timeout``,
        ``idle_timeout``, whatever comes next) is passed on unchanged, so the
        recorder never constrains the signature it wraps.
        """
        attempts = g.setdefault("recorded_upstream", []) if has_request_context() else None
        try:
            status, body = self._original_post(provider, model, *args, **kwargs)
        except Exception as exc:
            if attempts is not None:
                attempts.append({"provider": provider, "model": model,
                                 "status": getattr(exc, "status", None),
                                 "error": getattr(exc, "message", str(exc))})
            raise
        if attempts is not None:
            # A copy: the proxy reshapes the body after this returns.
            attempts.append({"provider": provider, "model": model, "status": status,
                             "body": json.loads(json.dumps(body))})
        return status, body

    def _after(self, response):
        if request.method == "POST" and request.path == CHAT_PATH:
            try:
                self.record(request.headers.get("X-Agent-Role") or "unknown",
                            request.get_json(silent=True), response.status_code,
                            response.get_json(silent=True), g.get("recorded_upstream", []))
            except Exception:  # noqa: BLE001 - a recording never breaks an answer
                logger.exception("recording: the exchange was not written")
        return response

    # --- writing ---
    def record(self, role: str, request_body, status: int, response_body, upstream_calls) -> bool:
        """Append one exchange; ``False`` when it was left out (over the size bound)."""
        record = {"format": FORMAT, "role": role, "call": None, "request": request_body,
                  "response": {"status": status, "body": response_body}, "upstream": upstream_calls}
        path = self.directory / role_file(role)
        with open(path, "a+", encoding="utf-8") as handle:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                handle.seek(0)
                record["call"] = sum(1 for line in handle if line.strip())
                line = redact(json.dumps(record, ensure_ascii=False), self._secrets()) + "\n"
                json.loads(line)  # The redaction must leave a JSON line.
                if self._used() + len(line.encode()) > self.max_bytes:
                    if not self._warned:
                        logger.warning("recording: %s reached LLM_RECORD_MAX_BYTES (%d); "
                                       "later exchanges are not written", self.directory, self.max_bytes)
                        self._warned = True
                    return False
                handle.seek(0, os.SEEK_END)
                handle.write(line)
                handle.flush()
            finally:
                if fcntl is not None:
                    fcntl.flock(handle, fcntl.LOCK_UN)
        return True

    def _used(self) -> int:
        return sum(p.stat().st_size for p in self.directory.glob("*.jsonl"))


def max_bytes_from(value: str | None) -> int:
    try:
        parsed = int(value) if value else DEFAULT_MAX_BYTES
    except ValueError:
        logger.warning("recording: LLM_RECORD_MAX_BYTES=%r is not a number; using %d", value, DEFAULT_MAX_BYTES)
        return DEFAULT_MAX_BYTES
    return parsed if parsed > 0 else DEFAULT_MAX_BYTES


def install(app, upstream_module, secrets: Callable[[], Iterable[str]],
            directory: str | None = None, max_bytes: int | None = None) -> Recorder | None:
    """A recorder on *app* when ``LLM_RECORD_DIR`` (or *directory*) is set, else ``None``."""
    directory = directory if directory is not None else os.getenv("LLM_RECORD_DIR", "").strip()
    if not directory:
        return None
    token = os.getenv("LLM_PROXY_INTERNAL_TOKEN", "")
    recorder = Recorder(
        directory,
        max_bytes if max_bytes is not None else max_bytes_from(os.getenv("LLM_RECORD_MAX_BYTES")),
        lambda: [*secrets(), token],
    )
    logger.warning("recording: chat exchanges are written to %s (test fixtures only)", directory)
    return recorder.install(app, upstream_module)
