"""MCP tools in a task: what the model may call, the bounded loop, the record.

A ``Toolbox`` holds the company's servers a role may use. ``schemas`` lists
their tools in the OpenAI ``tools`` shape, each named ``<server>__<tool>`` so
two servers may both offer ``search``; a server that cannot be reached is
left out and named in ``unavailable``, and the task goes on without it.

``chat_with_tools`` runs the loop: ask the model, run every tool call it
makes, give it the results, ask again, at most ``max_rounds`` times; the last
request keeps the tools with ``tool_choice: "none"`` (``budget_end``), so the
loop always ends in an answer and the provider's cached prefix still holds. Each call is
recorded as an observation the backend made itself — which tool, with which
arguments, whether it erred, how long it took, the sha256 of what came back
— and the Verifier shows them (``tools_used``); a tool the company does not
list as read-only raises the delivery's risk tier, whatever its server's
annotation says (kept apart as ``server_annotations``, the server's claim).
A call's ``outcome`` says what the backend knows: ``completed``,
``not_run`` or ``unknown`` (sent, no answer: not retried, ``mcp_outcome``).
Safe calls of a round run side by side (``parallel_calls``) and the
servers' instructions go to the model as their claims (``mcp_instructions``).
What the model says it learned from a tool stays a claim. Tool results are masked for the server's own
secrets and fitted to ``result_max_chars`` before the model sees them: head
and tail, the whole text kept for ``results__read`` (``result_spill``). A
failed call's observation keeps the start of the error text it got
(``error``, secret-looking lines redacted), and the answer carries
``tool_loop``: the rounds used, the limit, whether it was reached,
``not_a_deliverable`` when the final answer is only a tool call typed out as
text, and ``repeat_chain`` when a call was repeated with the same arguments
(``repeat_guard``, a reminder appended to that call's result).

A server the operator does not allow (``mcp_config.start_refusal``: a stdio
command off ``MCP_STDIO_ALLOWED_COMMANDS``, a URL that is not public https)
is never started: ``load`` names it in ``unavailable`` with the reason. A
server keeps one connection for the tool loop (``mcp_sessions``: from
discovery to the loop's end, a bounded reconnect budget). Every start of a
stdio server (its discovery connection and each reconnect) is audited before
it happens through ``audit``; without a way to audit, a stdio server is not
started.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from config import settings
from database import engine as default_engine
from sqlmodel import Session

from services.contracts.tool_calls import (
    summarize,  # noqa: F401 - re-exported
    written_as_text,
)
from services.evidence.context_read import redact_secrets
from services.tools import (
    budget_end,
    mcp_client,
    mcp_config,
    mcp_instructions,
    mcp_outcome,
    mcp_sessions,
    parallel_calls,
    repeat_guard,
    result_spill,
    tool_history,
)
from services.tools.tool_names import (  # noqa: F401 - re-exported
    TOOL_ALIASES,
    TOOL_NAME_SEP,
    call_name,
    resolve_tool_name,
    unknown_tool_note,
)

logger = logging.getLogger("fabrique-task-worker")

ROUNDS_EXHAUSTED_NOTE = (
    "The tool budget for this task is spent; answer now with the complete "
    "deliverable from what you already know."
)
# How many rounds before the end the budget note warns that it is closing.
ROUNDS_CLOSING = 2


def round_note(round_no: int, rounds: int) -> str:
    """The line the last tool result of a round ends with: where the model is
    in its tool budget. Without it the model never knew it had one, read on
    until the budget was spent and answered from compressed memory (every
    run of sprints 2 to 5 used all 15 rounds)."""
    left = rounds - round_no
    if left <= 0:
        return (
            f"{tool_history.ROUND_NOTE}{round_no} of {rounds}: this was the last one; "
            "answer now with the complete deliverable.]"
        )
    if left <= ROUNDS_CLOSING:
        return (
            f"{tool_history.ROUND_NOTE}{round_no} of {rounds}: {left} left. Read only what "
            "the answer still needs, then give the complete deliverable.]"
        )
    return (
        f"{tool_history.ROUND_NOTE}{round_no} of {rounds}. When you have what you need, "
        "stop calling tools and give the complete deliverable.]"
    )


# How much of a failed call's text its observation keeps as ``error``.
ERROR_EXCERPT_CHARS = 300
TOOL_CALL_AS_TEXT = "the model's last answer was a tool call written as text"
BUDGET_SPENT = "the tool budget had run out"


def error_excerpt(text: str) -> str:
    """The start of a failed call's text, secret-looking lines redacted: what
    the backend produced or received, kept on the observation as ``error``."""
    redacted = redact_secrets("tool error", str(text or ""))
    return redacted.strip()[:ERROR_EXCERPT_CHARS]


def loop_record(
    result: dict[str, Any],
    used: int,
    rounds: int,
    exhausted: bool,
    repeat_chain: dict[str, Any] | None = None,
    calls_after_budget: list[str] | None = None,
) -> dict[str, Any]:
    """*result* with ``tool_loop``: the rounds the loop ran with tool calls,
    its limit and whether the limit was reached (the backend's own count),
    and ``not_a_deliverable`` when the final answer is only a tool call typed
    out as text (``tool_calls.written_as_text``), which the worker treats as
    an empty answer (``loop.answers.llm_failure``); ``repeat_chain`` when
    the guard counted a repeated call (``repeat_guard.RepeatGuard.record``);
    ``calls_after_budget``: calls made despite ``tool_choice: "none"``, not run."""
    record: dict[str, Any] = {
        "rounds_used": used,
        "rounds_max": rounds,
        "rounds_exhausted": exhausted,
    }
    if repeat_chain:
        record["repeat_chain"] = repeat_chain
    try:
        content = result["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        content = None
    if isinstance(content, str) and written_as_text(content):
        record["not_a_deliverable"] = (
            f"{TOOL_CALL_AS_TEXT}; {BUDGET_SPENT}" if exhausted else TOOL_CALL_AS_TEXT
        )
    if calls_after_budget:
        record["calls_after_budget"] = calls_after_budget
        if not (isinstance(content, str) and content.strip()):
            record["not_a_deliverable"] = budget_end.CALL_AFTER_BUDGET
    if isinstance(result, dict):
        result["tool_loop"] = record
    return result


def _sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


class Toolbox:
    """The MCP tools one task may call."""

    def __init__(
        self,
        specs: list[dict[str, Any]],
        *,
        tool_timeout: float | None = None,
        connect_timeout: float | None = None,
        result_max_chars: int | None = None,
        unavailable: dict[str, str] | None = None,
        audit: Callable[[dict[str, Any], str], None] | None = None,
    ) -> None:
        self.specs = {spec["name"]: spec for spec in specs}
        self._audit = audit
        self.tool_timeout = tool_timeout or settings.MCP_TOOL_TIMEOUT_SECONDS
        self.connect_timeout = connect_timeout or settings.MCP_CONNECT_TIMEOUT_SECONDS
        self.result_max_chars = result_max_chars or settings.MCP_RESULT_MAX_CHARS
        self.tools: dict[str, dict[str, Any]] = {}
        self.unavailable: dict[str, str] = dict(unavailable or {})
        self.reconnect_budget = settings.MCP_RECONNECT_BUDGET
        self._loop: mcp_client.Loop | None = None
        self._sessions: mcp_sessions.Connections | None = None
        self._lock = threading.Lock()  # Calls of a round may come from a pool.
        self._discovered = False
        # Each server's instructions from its initialisation (``instructions``).
        self.server_instructions: dict[str, str] = {}

    @classmethod
    def load(
        cls, company_id: int | None, role: str | None, *, engine: Any = None
    ) -> Toolbox | None:
        """The toolbox for a role in a company, or ``None`` when it has no servers."""
        if company_id is None:
            return None
        engine = engine or default_engine
        actor = f"agent:{role or 'unknown'}"
        specs: list[dict[str, Any]] = []
        refused: dict[str, str] = {}
        try:
            with Session(engine) as session:
                for row in mcp_config.servers_for_role(session, company_id, role):
                    reason = mcp_config.start_refusal(row)
                    if reason:
                        refused[row.name] = reason[:300]
                        logger.warning(
                            "MCP server %s not started: %s", row.name, reason
                        )
                        # The refused start is in the audit trail, as the
                        # tools endpoint records it.
                        with Session(engine) as audit_session:
                            mcp_config.audit_start(
                                audit_session,
                                row,
                                company_id,
                                actor,
                                "discovery",
                                refused=reason,
                            )
                        continue
                    specs.append(mcp_config.connection_spec(row))
        except Exception as exc:  # noqa: BLE001 - A broken configuration never blocks the task.
            logger.warning(
                "MCP servers unavailable for company=%s: %s", company_id, exc
            )
            return None
        if not specs:
            return None

        def audit(spec: dict[str, Any], purpose: str) -> None:
            with Session(engine) as session:
                mcp_config.audit_start(session, spec, company_id, actor, purpose)

        return cls(specs, unavailable=refused, audit=audit)

    def _starting(self, spec: dict[str, Any], purpose: str) -> None:
        """Audit a stdio server's start before it happens; refuse without an audit."""
        if spec.get("transport") != "stdio":
            return
        if self._audit is None:
            raise mcp_client.McpPolicyError(
                "a stdio server is started only when its start can be audited"
            )
        self._audit(spec, purpose)

    def _connections(self) -> tuple[mcp_client.Loop, mcp_sessions.Connections]:
        """The private loop and the open connections, made on first use."""
        with self._lock:
            if self._loop is None:
                self._loop = mcp_client.Loop()
            if self._sessions is None:
                self._sessions = mcp_sessions.Connections(
                    connect_timeout=self.connect_timeout,
                    reconnect_budget=self.reconnect_budget,
                    on_start=self._starting,
                )
            return self._loop, self._sessions

    def discover(self) -> None:
        if self._discovered:
            return
        self._discovered = True
        loop, sessions = self._connections()
        for name, spec in self.specs.items():
            try:
                # The connection stays open for the calls (``mcp_sessions``).
                tools = loop.run(sessions.list_tools(spec), self.connect_timeout * 2)
            except Exception as exc:  # noqa: BLE001 - The server is left out and named.
                reason = (
                    f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                )
                self.unavailable[name] = reason[:300]
                logger.warning("MCP server %s unavailable: %s", name, reason)
                continue
            read_only = {str(t) for t in spec.get("read_only_tools") or []}
            for tool in tools:
                self.tools[f"{name}{TOOL_NAME_SEP}{tool['name']}"] = {
                    **tool,
                    "server": name,
                    # La Fabrique's classification: the company's list only.
                    "read_only": tool["name"] in read_only,
                    # What the server says of its tool: a claim, kept apart.
                    "server_annotations": {
                        "read_only_hint": bool(tool.get("read_only")),
                        "destructive_hint": bool(tool.get("destructive")),
                    },
                }
        self.server_instructions = dict(sessions.instructions)

    def concurrency_safe(self, full_name: str) -> bool:
        """Whether a call of *full_name* may run beside other safe calls: only
        a tool the company lists as read-only (``parallel_calls``)."""
        return bool((self.tools.get(full_name) or {}).get("read_only"))

    def instructions(self) -> tuple[str | None, list[dict[str, Any]]]:
        """The servers' instructions as a system-prompt block, and the record."""
        self.discover()
        return mcp_instructions.section(
            {
                k: v
                for k, v in self.server_instructions.items()
                if k not in self.unavailable
            },
            settings.MCP_INSTRUCTIONS_MAX_CHARS,
            {name: self._secret_values(name) for name in self.server_instructions},
        )

    def schemas(self) -> list[dict[str, Any]]:
        """The tools in the OpenAI ``tools`` shape, in a stable order."""
        self.discover()
        return [
            {
                "type": "function",
                "function": {
                    "name": full_name,
                    "description": tool["description"][:1024],
                    "parameters": tool["input_schema"],
                },
            }
            for full_name, tool in sorted(self.tools.items())
        ]

    def _secret_values(self, server: str) -> list[str]:
        spec = self.specs.get(server) or {}
        values = [
            *(spec.get("env") or {}).values(),
            *(spec.get("headers") or {}).values(),
        ]
        return [v for v in values if isinstance(v, str) and len(v) >= 6]

    def call(
        self, tool_call: dict[str, Any], round_no: int
    ) -> tuple[dict[str, Any], str]:
        """Run one call. Returns the observation to record and the text for the model."""
        function = tool_call.get("function") or {}
        full_name = str(function.get("name") or "")
        raw_arguments = function.get("arguments")
        try:
            arguments = (
                json.loads(raw_arguments)
                if isinstance(raw_arguments, str)
                else raw_arguments
            ) or {}
            if not isinstance(arguments, dict):
                raise TypeError("arguments must be an object")
        except (ValueError, TypeError) as exc:
            arguments = {"_raw": str(raw_arguments)[:500]}
            observation = self._observation(full_name, arguments, round_no, True, 0, "")
            observation.update(
                reason=f"malformed arguments: {exc}", outcome=mcp_outcome.NOT_RUN
            )
            return observation, f"Error: malformed arguments ({exc})."
        requested = full_name
        full_name = resolve_tool_name(full_name, self.tools)
        tool = self.tools.get(full_name)
        if tool is None:
            observation = self._observation(full_name, arguments, round_no, True, 0, "")
            observation.update(
                reason="unknown tool",
                requested=requested[:200],
                outcome=mcp_outcome.NOT_RUN,
            )
            return observation, unknown_tool_note(requested, self.tools)
        started = time.monotonic()
        try:
            loop, sessions = self._connections()
            result = loop.run(
                sessions.call_tool(
                    self.specs[tool["server"]],
                    tool["name"],
                    arguments,
                    self.tool_timeout,
                ),
                self.tool_timeout + self.connect_timeout,
            )
        except Exception as exc:  # noqa: BLE001 - The failure is the result the model sees.
            # Past the wait: the request may have been sent (``mcp_outcome``).
            result = mcp_outcome.failed(exc)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        text = result["text"]
        for value in self._secret_values(tool["server"]):
            text = text.replace(value, "***")
        observation = self._observation(
            full_name, arguments, round_no, result["is_error"], elapsed_ms, text
        )
        observation["outcome"] = result["outcome"]
        observation["read_only"] = bool(tool.get("read_only"))
        if observation["read_only"]:
            observation["read_only_source"] = "company list"
        observation["server_annotations"] = dict(tool.get("server_annotations") or {})
        return observation, result_spill.fit(text, self.result_max_chars, observation)

    def _observation(
        self,
        full_name: str,
        arguments: dict[str, Any],
        round_no: int,
        is_error: bool,
        elapsed_ms: int,
        text: str,
    ) -> dict[str, Any]:
        server, _, tool = full_name.partition(TOOL_NAME_SEP)
        return {
            "server": server,
            "tool": tool,
            "arguments": json.loads(json.dumps(arguments, default=str))
            if arguments
            else {},
            "round": round_no,
            "is_error": bool(is_error),
            "duration_ms": elapsed_ms,
            "result_sha256": _sha256(text),
            "result_chars": len(text),
            "truncated": False,
        }

    def release(self) -> None:
        """Close the servers' connections (the end of a tool loop); a later
        call opens new ones with a fresh reconnect budget."""
        with self._lock:
            loop, sessions, self._sessions = self._loop, self._sessions, None
        if loop is not None and sessions is not None:
            try:
                loop.run(sessions.close(), mcp_sessions.CLOSE_TIMEOUT_SECONDS * 2)
            except TimeoutError:  # Closing never fails the task.
                logger.warning("MCP connections not closed in time")

    def close(self) -> None:
        self.release()
        if self._loop is not None:
            self._loop.close()
            self._loop = None


def tool_calls_of(result: dict[str, Any]) -> list[dict[str, Any]]:
    """The tool calls in a proxy answer, or ``[]``."""
    try:
        calls = result["choices"][0]["message"].get("tool_calls") or []
    except (KeyError, IndexError, TypeError, AttributeError):
        return []
    return [c for c in calls if isinstance(c, dict)]


def _result_budget(toolbox: Any) -> int:
    """The result budget a ``results__read`` reply stays within: the box's
    (a combined box's workspace's, set per model by ``apply_limits``)."""
    for box in (toolbox, getattr(toolbox, "workspace", None)):
        if isinstance(getattr(box, "result_max_chars", None), int):
            return box.result_max_chars
    return settings.MCP_RESULT_MAX_CHARS


def chat_with_tools(
    client: Any,
    messages: list[dict[str, Any]],
    model: str,
    role: str,
    toolbox: Any,
    *,
    max_rounds: int | None = None,
    on_round: Callable[[dict[str, Any], list[dict[str, Any]]], None] | None = None,
    bu_id: int | None = None,
    exhausted_note: str = ROUNDS_EXHAUSTED_NOTE,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The model's final answer and the observations of every tool call it made.

    Without a toolbox (or with one that found no tools) this is one plain
    ``client.chat`` call, as before. ``on_round`` sees each intermediate
    answer with the calls it made, so every round is recorded as a turn.
    ``exhausted_note`` asks for the answer once the rounds are spent (QA's
    review asks for its verdict, not a deliverable).
    """
    mcp_box = _mcp_box(toolbox)
    try:
        schemas = toolbox.schemas() if toolbox is not None else []
        billing = {"bu_id": bu_id} if bu_id else {}
        if not schemas:
            return client.chat(messages=messages, model=model, role=role, **billing), []
        if result_spill.enabled():  # Offered from the first round: a stable prefix.
            schemas = [*schemas, result_spill.READ_SCHEMA]
        rounds = (
            max_rounds
            or getattr(toolbox, "max_rounds", None)
            or settings.MCP_MAX_TOOL_ROUNDS
        )
        # The servers' instructions, after the rules (``mcp_instructions``).
        block, published = mcp_box.instructions() if mcp_box else (None, [])
        with result_spill.run_scope():
            result, observations = _rounds(
                client,
                mcp_instructions.publish(messages, block),
                model,
                role,
                toolbox,
                schemas,
                rounds,
                on_round,
                billing,
                exhausted_note,
            )
        if published and isinstance(result.get("tool_loop"), dict):
            result["tool_loop"]["mcp_instructions"] = published
        return result, observations
    finally:
        if mcp_box is not None:  # One connection per server per loop.
            mcp_box.release()


def _mcp_box(toolbox: Any) -> Toolbox | None:
    """The MCP toolbox in *toolbox* (itself, or a combined box's), if any."""
    for box in (toolbox, getattr(toolbox, "mcp", None)):
        if isinstance(box, Toolbox):
            return box
    return None


def _rounds(
    client: Any,
    messages: list[dict[str, Any]],
    model: str,
    role: str,
    toolbox: Any,
    schemas: list[dict[str, Any]],
    rounds: int,
    on_round: Callable[[dict[str, Any], list[dict[str, Any]]], None] | None,
    billing: dict[str, Any],
    exhausted_note: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The rounds of ``chat_with_tools``, inside its ``result_spill.run_scope``."""
    observations: list[dict[str, Any]] = []
    history = list(messages)
    # (index in history, round, observation) of each tool result, so the old
    # ones go to the model as one line (``services/tool_history.py``).
    results: list[tuple[int, int, dict[str, Any]]] = []
    keep, budget = settings.TOOL_HISTORY_KEEP_ROUNDS, settings.TOOL_HISTORY_MAX_CHARS
    watermark = settings.TOOL_HISTORY_COMPACT_AT_CHARS  # Issue #933.
    read_max = _result_budget(toolbox)
    guard = repeat_guard.RepeatGuard()
    for round_no in range(1, rounds + 1):
        tool_history.compress(history, results, round_no, keep, budget, watermark)
        result = client.chat(
            messages=history, model=model, role=role, tools=schemas, **billing
        )
        calls = tool_calls_of(result)
        if not calls or result.get("error"):
            return loop_record(
                result, round_no - 1, rounds, False, guard.record()
            ), observations
        if on_round is not None:
            on_round(result, calls)
        history.append(result["choices"][0]["message"])

        def run_one(call: dict[str, Any], round_no: int = round_no):
            if result_spill.is_read(call):
                return result_spill.read_call(call, round_no, read_max)
            return toolbox.call(call, round_no)

        # Safe calls side by side, the results in the model's order.
        ran = parallel_calls.run_round(toolbox, calls, run_one)
        for index, (call, (observation, text)) in enumerate(
            zip(calls, ran, strict=True), 1
        ):
            if observation.get("is_error") and "error" not in observation:
                observation["error"] = error_excerpt(text)
            count, reminder = guard.observe(
                call, bool(observation.get("is_error")), round_no
            )
            if count >= 2:
                observation["repeat_count"] = count
            if reminder:  # On this, the newest message; older ones stay as sent.
                text = f"{text}\n\n[{reminder}]"
            observations.append(observation)
            results.append((len(history), round_no, observation))
            if index == len(calls):  # Appended once, never changed after.
                text = f"{text}{round_note(round_no, rounds)}"
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id") or f"call_{len(observations)}",
                    "content": text,
                }
            )
    tool_history.compress(history, results, rounds + 1, keep, budget, watermark)
    history.append({"role": "user", "content": exhausted_note})
    final = client.chat(  # Same prefix, no calls (``budget_end``, issue #938).
        messages=history, model=model, role=role, tools=schemas,
        tool_choice=budget_end.TOOL_CHOICE_NONE, **billing,
    )  # fmt: skip
    ignored = budget_end.drop_calls(final)
    return loop_record(
        final, rounds, rounds, True, guard.record(), ignored
    ), observations
