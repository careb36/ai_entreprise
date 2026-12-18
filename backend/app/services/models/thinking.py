"""Whether a model call reasons before it answers: one explicit decision per call.

DeepSeek's models think by default: a request that omits ``thinking`` (and
``reasoning_effort``) runs in thinking mode, writes its chain of thought to
``reasoning_content`` and counts it against the call's budget
(https://api-docs.deepseek.com/guides/thinking_mode,
https://api-docs.deepseek.com/api/create-chat-completion, read 2026-11-20:
``max_tokens`` defaults to 8K without thinking and 64K with it). A call capped
at a few thousand tokens can spend all of them reasoning and come back with
an empty answer, which is what the planner, the QA review and the engram
extraction got once the default team moved to DeepSeek (issues #739, #748).

So no call is left to the provider's default. Every call sends
``thinking: {"type": "enabled" | "disabled"}``, decided here:

- a **structured** call (its answer is parsed: JSON, a verdict word, a one
  token probe) runs with thinking **off**, whatever its role;
- a **free-form** call runs with thinking **on** for the roles whose answer
  is a plan, a design or a deliverable (``REASONING_ROLES``) and **off** for
  the rest; with thinking on, ``REASONING_RESERVE_TOKENS`` is added to the
  call's ``max_tokens`` so the reasoning cannot eat the answer's budget;
- ``LLM_THINKING`` (``auto``, the default; ``on``; ``off``) lets an operator
  force every call one way. Forcing ``on`` keeps the proxy's safety net: a
  structured call whose reasoning exhausted the budget is retried once with
  thinking off (``llm-proxy/providers.py``).

The proxy forwards the field to DeepSeek only; Gemini, Qwen, Nebius and a
company's own connection never see it.

**Reasoning effort** (issue #891). DeepSeek's chat completions take
``reasoning_effort``: ``low``, ``high`` or ``max`` (``none`` turns thinking
off), ``high`` by default; ``thinking.type``, when given, decides the mode
(https://api-docs.deepseek.com/api/create-chat-completion, read 2026-12-18).
A thinking call carries an effort only when one is configured:

- ``LLM_REASONING_EFFORT_BY_ROLE`` (JSON, ``{"<role>": "<effort>"}``) for a
  role, else ``LLM_REASONING_EFFORT``: ``""`` (the default) sends no effort,
  so a request is byte-identical to one without this setting; ``auto`` uses
  ``DEFAULT_ROLE_EFFORTS``; ``low``, ``high`` or ``max`` applies to every
  thinking call. An unreadable value is ignored, never guessed;
- a call with thinking off never carries one;
- the reserve follows the effort: ``low`` half of
  ``LLM_THINKING_RESERVE_TOKENS``, ``high`` all of it, ``max`` double, as
  DeepSeek's own default ``max_tokens`` doubles (64K to 128K) for ``max``.

The levels and their guidance come from DeepSeek Harness
(``packages/llm/llm-deepseek/src/model-info.ts``, MIT): ``low`` "for routine
or latency-sensitive tasks", ``high`` "the default balance", ``max`` "for the
hardest quality-first tasks". The proxy reports the effort it sent and the
turn's audit row keeps it, so its cost is measured, not assumed.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from config import Settings, settings

logger = logging.getLogger(__name__)

ENABLED = "enabled"
DISABLED = "disabled"

# The roles whose free-form answer is worth reasoning for: the plans, the
# designs and the deliverables. Their calls still go off when structured.
REASONING_ROLES = frozenset(
    {
        "po",
        "architect",
        "secops",
        "developer",
        "backenddeveloper",
        "frontenddeveloper",
        "devops",
        "dataengineer",
        "designer",
    }
)
# The roles every call of which is parsed (the engram extraction reads JSON).
STRUCTURED_ROLES = frozenset({"engramprocessor"})

# Tokens added to a thinking call's ``max_tokens`` for the reasoning, so a
# role's answer budget stays its own. DeepSeek's own default leaves 56K of the
# 64K for it; 16K keeps a call within the 300 s upstream budget at the speeds
# observed, and an exhausted one comes back as a named error, never empty.
DEFAULT_REASONING_RESERVE_TOKENS: int = Settings.model_fields[
    "LLM_THINKING_RESERVE_TOKENS"
].default

# DeepSeek's effort levels (``none`` is thinking off, decided by ``thinking``).
LOW, HIGH, MAX = "low", "high", "max"
EFFORTS = (LOW, HIGH, MAX)
AUTO = "auto"
# ``LLM_REASONING_EFFORT=auto``: the plans and designs, made once a sprint by
# DeepSeek Pro, where a mistake costs the whole sprint, at ``max``; the
# security review at ``high``; the Flash coding and design roles, many calls
# a task under the 300 s upstream budget, at ``low``. Roles with thinking off
# (QA, ScrumMaster, TechWriter, the Reviewer) carry no effort.
DEFAULT_ROLE_EFFORTS = {
    "po": MAX,
    "architect": MAX,
    "secops": HIGH,
    "developer": LOW,
    "backenddeveloper": LOW,
    "frontenddeveloper": LOW,
    "devops": LOW,
    "dataengineer": LOW,
    "designer": LOW,
}
# The reserve per effort, as a share of ``LLM_THINKING_RESERVE_TOKENS``.
_RESERVE_SHARE = {LOW: 0.5, HIGH: 1.0, MAX: 2.0}

_ON = {"on", "true", "1", "yes", ENABLED}
_OFF = {"off", "false", "0", "no", DISABLED}


def _key(role: str | None) -> str:
    return "".join(ch for ch in (role or "").lower() if ch not in " -_")


def override() -> str | None:
    """``ENABLED`` or ``DISABLED`` when ``LLM_THINKING`` forces one, else ``None``."""
    value = str(settings.LLM_THINKING or "auto").strip().lower()
    if value in _ON:
        return ENABLED
    if value in _OFF:
        return DISABLED
    return None


def reasoning_reserve() -> int:
    """``LLM_THINKING_RESERVE_TOKENS``, or the default when unset or not a positive count."""
    value = settings.LLM_THINKING_RESERVE_TOKENS
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return DEFAULT_REASONING_RESERVE_TOKENS


def mode_for(role: str | None, *, structured: bool) -> str:
    """``ENABLED`` or ``DISABLED`` for one call of *role*."""
    forced = override()
    if forced:
        return forced
    if structured or _key(role) in STRUCTURED_ROLES:
        return DISABLED
    return ENABLED if _key(role) in REASONING_ROLES else DISABLED


def _effort(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in EFFORTS else None


def _by_role() -> dict[str, str]:
    """``LLM_REASONING_EFFORT_BY_ROLE`` keyed by role, its unreadable entries dropped."""
    raw = str(settings.LLM_REASONING_EFFORT_BY_ROLE or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("LLM_REASONING_EFFORT_BY_ROLE is not JSON; ignored")
        return {}
    if not isinstance(parsed, dict):
        logger.warning("LLM_REASONING_EFFORT_BY_ROLE is not an object; ignored")
        return {}
    out = {}
    for role, value in parsed.items():
        effort = _effort(value)
        if effort:
            out[_key(str(role))] = effort
        else:
            logger.warning(
                "reasoning effort %r for %r is not one of %s; ignored",
                value,
                role,
                EFFORTS,
            )
    return out


def effort_for(role: str | None, mode: str) -> str | None:
    """The ``reasoning_effort`` a call of *role* carries; ``None`` sends none."""
    if mode != ENABLED:
        return None
    own = _by_role().get(_key(role))
    if own:
        return own
    value = str(settings.LLM_REASONING_EFFORT or "").strip().lower()
    if value == AUTO:
        return DEFAULT_ROLE_EFFORTS.get(_key(role))
    return _effort(value)


def max_tokens_for(
    mode: str, max_tokens: int | None, effort: str | None = None
) -> int | None:
    """The cap to send: the answer's own, plus the reasoning reserve when thinking,
    sized by *effort* (the whole reserve without one).

    ``None`` stays ``None``: the provider's own default (64K with thinking) applies.
    """
    if not max_tokens:
        return max_tokens
    if mode != ENABLED:
        return int(max_tokens)
    share = _RESERVE_SHARE.get(effort or HIGH, 1.0)
    return int(max_tokens) + int(reasoning_reserve() * share)


def request_fields(
    role: str | None, *, structured: bool, max_tokens: int | None
) -> dict[str, Any]:
    """The fields a chat request carries for this policy: ``thinking``, when
    configured ``reasoning_effort``, and, when capped, ``max_tokens``."""
    mode = mode_for(role, structured=structured)
    effort = effort_for(role, mode)
    fields: dict[str, Any] = {"thinking": {"type": mode}}
    if effort:
        fields["reasoning_effort"] = effort
    capped = max_tokens_for(mode, max_tokens, effort)
    if capped:
        fields["max_tokens"] = capped
    return fields
