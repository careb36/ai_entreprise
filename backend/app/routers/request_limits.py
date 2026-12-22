"""How long the long requests may take here, for the browser that waits on them.

``GET /v1/capabilities`` carries these as ``request_limits`` (seconds). A
browser that gives up before the server does reports a failure while the work
goes on, and is billed, so each figure is the server's own worst case, computed
from the settings the work reads, plus a margin. The figures are ceilings, not
estimates: a plan usually takes under a minute.

The interface's defaults, used until the capabilities are read, are in
``frontend/src/services/api/timeLimits.ts``: what ``test_capabilities.py``
expects at the default settings, so a change there names both.
"""

import math

from config import settings
from llm_proxy_client import read_timeout_seconds
from services.planning.spec_author import DRAFT_TIMEOUT_SECONDS
from services.planning.sprint_context import LISTING_TIMEOUT_SECONDS
from services.release.base_sync import SYNC_TIMEOUT_SECONDS
from services.tools import developer_tools, repo_map
from services.workspace.workspace_daemon import INSPECT_TIMEOUT_SECONDS

# The backend's own work and the network, beyond the waits counted below.
MARGIN_SECONDS = 60
# Starting a sprint calls no model and no daemon: database work only.
START_SPRINT_SECONDS = 120


def _tool_round() -> float:
    """One round of reads: the slowest tool's wait, with the 5 s its caller adds."""
    return max(
        developer_tools.SEARCH_TIMEOUT_SECONDS, settings.RESEARCH_TIMEOUT_SECONDS
    ) + float(5)


def _plan() -> float:
    """The folder's listing, the PO's reading rounds, the answer once they are
    spent and the one repeat after an unusable answer (``planning_reads``)."""
    rounds = max(0, settings.PLANNING_TOOL_ROUNDS)
    calls = rounds + 2 if rounds else 1
    return (
        LISTING_TIMEOUT_SECONDS
        + calls * read_timeout_seconds()
        + rounds * _tool_round()
    )


def _draft(reading_rounds: int) -> float:
    """An author's rounds (reads or research, the larger) and the final answer."""
    rounds = max(0, reading_rounds, settings.RESEARCH_TOOL_ROUNDS)
    return (rounds + 1) * DRAFT_TIMEOUT_SECONDS + rounds * _tool_round()


def _discover_team() -> float:
    """The folder's snapshot, then one model call; an unreachable proxy is
    asked again ``LLM_PROXY_MAX_RETRIES`` times, waiting longer each time."""
    retries = max(0, settings.LLM_PROXY_MAX_RETRIES)
    waits = settings.LLM_PROXY_RETRY_BACKOFF_SEC * retries * (retries + 1) / 2
    return INSPECT_TIMEOUT_SECONDS + (retries + 1) * read_timeout_seconds() + waits


def _create_company() -> float:
    """The base's fast-forward, the folder's snapshot and Sprint 0's plan."""
    return SYNC_TIMEOUT_SECONDS + INSPECT_TIMEOUT_SECONDS + read_timeout_seconds()


def request_limits() -> dict[str, int]:
    """Seconds to wait for each long request, never less than its worst case."""
    worst = {
        "plan_sprint": _plan(),
        "draft_specification": _draft(settings.PLANNING_TOOL_ROUNDS),
        "draft_architecture": _draft(settings.ARCHITECT_TOOL_ROUNDS)
        + repo_map.LIST_TIMEOUT_SECONDS
        + repo_map.MAP_TIMEOUT_SECONDS,
        "discover_team": _discover_team(),
        "create_company": _create_company(),
    }
    limits = {name: math.ceil(value) + MARGIN_SECONDS for name, value in worst.items()}
    return {**limits, "start_sprint": START_SPRINT_SECONDS}
