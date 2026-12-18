"""Replay a recorded model transcript, keyless, for tests (issue #892).

The LLM proxy records with ``LLM_RECORD_DIR`` (``llm-proxy/recording.py``):
one ``<role>.jsonl`` per role, one line per call, in the role's call order.
``Replay`` serves such a directory in place of the proxy, the design of
DeepSeek Harness's ``llm-replay`` (MIT, ``packages/test-support/llm-replay``):

- each role has its own script and cursor; the n-th call of a role gets the
  n-th recorded answer of that role, whatever the other roles did between;
- an answer is never invented: a role with no script, a call past the end of
  its script, or a request whose shape differs from the recorded one raises
  ``ReplayError`` (``fake_llm.py`` answers it with a 500 and writes it to the
  violations log, so the run fails);
- the shape is what the code under test decides, not the model: the tool
  names offered and, per message, its role and whether it carries
  ``reasoning_content`` or ``tool_calls``. So a request that dropped the
  reasoning DeepSeek requires on the next tool round does not match;
- a sidecar (``replay.override.json`` in the directory, or the path given)
  injects what a recording cannot hold: ``{"patches": [{"role", "at",
  "mode": "replace" | "insert", "entry"}]}``, the entry one of ``empty``,
  ``length_cut``, ``http_error`` (``status``, default 503), ``hang``
  (``seconds``, ``ready_file``) or ``response`` (``status``, ``body``).
  ``insert`` at a call shifts the recorded ones after it, for a retry.

A recording is refused when it holds a result that cannot be right (DeepSeek
Harness's postmortem 0002: a refreshed fixture can lock in a regression): a
tool reply that is the loop's unknown-tool note
(``services/tools/mcp_tools.unknown_tool_note``), or an answer calling a tool
the request did not offer (by name, or by the unique offered name ending in
``__<name>``, as ``mcp_tools.resolve_tool_name`` reads a dropped prefix). The
run that recorded it misbehaved; record it again rather than replay it.

``assert_consumed`` at the end turns a run that made fewer calls than were
recorded into a named failure. The answers are the proxy's (status and
body), so the client and everything after it run as with a real proxy.

Mock only the model, the network and the clock: a replayed answer is a test
fixture, never evidence of what an agent did.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

FORMAT = "fabrique-llm-recording/1"
OVERRIDE_FILE = "replay.override.json"
# The text of ``mcp_tools.unknown_tool_note`` (test_tool_history.py keeps the two in step).
UNKNOWN_TOOL_REPLY = re.compile(
    r"^(?:Unknown tool (?:'.*'|\".*\")\.|The call named no tool\.)(?: Did you mean \S+\?)? Call a tool by its exact name: ",
    re.S,
)
INJECTED = {"empty", "length_cut", "http_error", "hang", "response"}


class ReplayError(Exception):
    """A call the recording cannot answer; never answered with an invented one."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass
class Served:
    status: int
    body: dict | None
    hang_seconds: float = 0.0
    ready_file: str | None = None


def shape(body: dict) -> dict:
    """What a request's code decided: the tools offered and each message's kind."""
    tools = sorted(str((t.get("function") or {}).get("name")) for t in body.get("tools") or [] if isinstance(t, dict))
    turns = []
    for message in body.get("messages") or []:
        kind = str(message.get("role"))
        if message.get("reasoning_content"):
            kind += "+reasoning"
        if message.get("tool_calls"):
            kind += "+tool_calls"
        turns.append(kind)
    return {"tools": tools, "turns": turns}


def _error_body(model: str, reason: str, detail: str) -> dict:
    """The proxy's 502 for an answer with no text and no tool call (``upstream.error_body``)."""
    return {"error": "upstream_error", "provider": "deepseek", "model": model, "status": 200,
            "message": f"{reason}: {detail}", "reason": reason, "requested_model": model}


def _injected(entry: dict, request: dict) -> Served:
    kind = entry["kind"]
    model = str(request.get("model") or "")
    if kind == "empty":
        return Served(502, _error_body(model, "empty_content", "finish_reason=stop; the answer has no text and no tool call"))
    if kind == "length_cut":
        return Served(502, _error_body(
            model, "empty_content_reasoning_exhausted",
            "finish_reason=length; the reasoning used the whole max_tokens and the answer is empty"))
    if kind == "http_error":
        status = int(entry.get("status", 503))
        return Served(status, {"error": "upstream_error", "provider": "deepseek", "model": model,
                               "status": status, "message": entry.get("message", "injected failure"),
                               "requested_model": model})
    if kind == "hang":
        return Served(0, None, float(entry.get("seconds", 3600)), entry.get("ready_file"))
    return Served(int(entry.get("status", 200)), entry.get("body"))


def _offered(name: str, offered: list[str]) -> bool:
    part = name.rpartition("__")[2]
    return name in offered or (bool(part) and sum(o.endswith("__" + part) for o in offered) == 1)


def impossible(record: dict) -> str | None:
    """Why *record* cannot be a right result, or ``None`` (see the module doc)."""
    request = record.get("request") or {}
    for message in request.get("messages") or []:
        content = message.get("content")
        if message.get("role") == "tool" and isinstance(content, str) and UNKNOWN_TOOL_REPLY.match(content):
            return f"a tool reply is the unknown-tool note ({content[:80]!r})"
    offered = shape(request)["tools"]
    body = (record.get("response") or {}).get("body") or {}
    for choice in body.get("choices") or []:
        for call in (choice.get("message") or {}).get("tool_calls") or []:
            name = str((call.get("function") or {}).get("name") or "")
            if not _offered(name, offered):
                return f"the answer calls {name!r}, which the request did not offer ({offered})"
    return None


def _load_role(path: Path) -> list[dict]:
    entries = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as exc:
            raise ReplayError("bad_recording", f"{path.name}:{number} is not JSON ({exc})") from None
        if record.get("format") != FORMAT:
            raise ReplayError("bad_recording", f"{path.name}:{number} is not {FORMAT}")
        if record.get("call") != len(entries):
            raise ReplayError("bad_recording", f"{path.name}:{number} is call {record.get('call')}, expected {len(entries)}")
        response = record.get("response") or {}
        if not isinstance(response.get("status"), int):
            raise ReplayError("bad_recording", f"{path.name}:{number} has no response status")
        why = impossible(record)
        if why:
            raise ReplayError("impossible_recording", f"{path.name}:{number}: {why}; record it again")
        entries.append(record)
    return entries


def apply_override(scripts: dict[str, list[dict]], override: dict) -> None:
    """Apply a sidecar's patches in order (see the module doc); a bad patch raises."""
    for patch in override.get("patches") or []:
        role, at, mode = patch.get("role"), patch.get("at"), patch.get("mode", "replace")
        entry = dict(patch.get("entry") or {})
        if entry.get("kind") not in INJECTED:
            raise ReplayError("bad_override", f"entry kind {entry.get('kind')!r} is not one of {sorted(INJECTED)}")
        script = scripts.setdefault(str(role), [])
        if not isinstance(at, int) or not 0 <= at <= len(script) or mode not in ("replace", "insert"):
            raise ReplayError("bad_override", f"patch {patch!r} names no call of {role!r} ({len(script)} recorded)")
        entry["injected"] = True
        if mode == "insert" or at == len(script):
            script.insert(at, entry)
        else:
            script[at] = entry


class Replay:
    """Serves recorded answers per role in call order; thread-safe."""

    def __init__(self, scripts: dict[str, list[dict]]):
        self.scripts = scripts
        self.cursors = {role: 0 for role in scripts}
        self.received: list[tuple[str, int, dict]] = []
        self.release = threading.Event()  # Set to end every hang at once.
        self._lock = threading.Lock()

    @classmethod
    def from_dir(cls, directory: str | os.PathLike, override: str | os.PathLike | None = None) -> Replay:
        root = Path(directory)
        if not root.is_dir():
            raise ReplayError("bad_recording", f"{root} is not a directory")
        scripts = {}
        for path in sorted(root.glob("*.jsonl")):
            entries = _load_role(path)
            if entries:
                scripts[entries[0]["role"]] = entries
        sidecar = Path(override) if override else root / OVERRIDE_FILE
        if sidecar.is_file():
            apply_override(scripts, json.loads(sidecar.read_text(encoding="utf-8")))
        elif override:
            raise ReplayError("bad_override", f"{sidecar} does not exist")
        return cls(scripts)

    def serve(self, role: str, request: dict) -> Served:
        with self._lock:
            script = self.scripts.get(role)
            if script is None:
                raise ReplayError("unknown_role", f"no recorded calls for role {role!r}; record the scenario again")
            call = self.cursors.get(role, 0)
            if call >= len(script):
                raise ReplayError("replay_exhausted",
                                  f"call {call} of {role!r}, but only {len(script)} were recorded")
            entry = script[call]
            if "request" in entry and not entry.get("injected"):
                want, got = shape(entry["request"] or {}), shape(request)
                if want != got:
                    raise ReplayError("replay_mismatch",
                                      f"call {call} of {role!r}: recorded {json.dumps(want)}, got {json.dumps(got)}")
            self.cursors[role] = call + 1
            self.received.append((role, call, request))
        if entry.get("injected"):
            return _injected(entry, request)
        response = entry["response"]
        return Served(response["status"], response.get("body"))

    def remaining(self) -> dict[str, int]:
        with self._lock:
            return {role: len(s) - self.cursors.get(role, 0)
                    for role, s in self.scripts.items() if len(s) > self.cursors.get(role, 0)}

    def assert_consumed(self) -> None:
        left = self.remaining()
        if left:
            raise ReplayError("replay_unconsumed", f"recorded calls never made: {left}")


def from_env() -> Replay | None:
    """``FAKE_LLM_REPLAY`` (a recording's directory) and ``FAKE_LLM_REPLAY_OVERRIDE``, or ``None``."""
    directory = os.environ.get("FAKE_LLM_REPLAY", "").strip()
    if not directory:
        return None
    return Replay.from_dir(directory, os.environ.get("FAKE_LLM_REPLAY_OVERRIDE", "").strip() or None)
