#!/usr/bin/env python3
"""The record of one self-hosting run in container mode (issue #701).

The owner action ``self_host_container_run`` (or the harness with
``--container-mode``) runs a sprint of La Fabrique on itself. This script
turns that run into a file a person can commit and anyone can check later:
the run's ids and what the platform observed, re-read through the API by the
recorder, never copied from a report, an agent's message or the run's own
summary (``docs/POSITIONING.md``, rules 1 and 2).

``record`` reads, with an API token of the self-hosting company:

- the company's sandbox setting (``GET /v1/companies/{id}/sandbox``): what was
  *asked*, configuration;
- the sprint's status and integration state (``GET /v1/sprints``, archived
  sprints included, once the integration no longer reads ``integrating``, at
  most ``--settle-timeout`` seconds; ``integration_settled`` says whether it
  did), its latest integration's status and commit
  (``GET /v1/sprints/{id}/integration``) and how many tasks ended in each
  status (``GET /v1/sprints/{id}/board``; counts only, never a title, which an
  agent wrote);
- the sprint's agent run ids, all of them or no record (a page that reaches
  the route's limit may hide older runs: ``sandbox_mode.Incomplete``, exit 1),
  and every sandbox the daemon reported in its replies to each run's commands
  (``sandbox_mode.replies_of``: the root test run's and each folder command's),
  kept apart from the setting: ``container_mode`` is true only when there is
  at least one reply and every reply reported an isolated container.

With ``--owner-action-run FILE`` (the owner action's run as
``GET /v1/owner_actions/self_host_container_run/runs/{id}?company_id=…``
returns it to a signed-in Owner; the route refuses API tokens), the record
keeps the run's id, status, exit status, the category of its reason and the
tokens the platform observed, and compares the run's own observations with
the re-read: a company, sprint, agent run list or observed mode that differs
is listed under ``disagreements``. With ``--harness-report FILE`` (the
harness's ``--report``) it fills the company and sprint ids when they are not
given, and compares the same fields. The snapshot's commits come from either
(the daemon's reply to the checkout, or the harness's own git call), never a
path: a path on the owner's computer names her.

The record's ``digest`` is the sha256 of its canonical JSON without that
field, computed here; ``verify`` computes it again, checks the schema down to
each reply, computes the sandbox summary again from the recorded replies
(never taking the stored one on its word), and with ``--require-container``
refuses a record without replies, with a reply that is not an isolated
container, or that disagrees with its run.

Exit status of ``record``: 0 written, container mode, consistent; 5 written,
not container mode; 6 written, with disagreements; 1 an API error or a
sprint whose runs fill the API's page (nothing written); 2 a usage error. Of ``verify``: 0 sound; 1 a record is not sound;
5 sound but refused by ``--require-container``.

Taken from Codex cloud's practice of citing what the sandboxed run did rather
than what was asked of it, and from this repository's RSI cycle records
(``scripts/rsi/cycle_record.py``: a schema, a validator and a committed
file); design only, no code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))
import sandbox_mode

UTC = timezone.utc  # noqa: UP017 - datetime.UTC is 3.11+, and python3 may be older

SCHEMA_VERSION = 1
KIND = "self_host_container_run"
RUNS_DIR = "scripts/self_host/runs"  # where a person commits the records, by convention
EXIT_NOT_CONTAINER = sandbox_mode.EXIT_NOT_CONTAINER  # 5
EXIT_DISAGREES = 6
SETTLE_SECONDS = 600  # how long record waits for the sprint's integration to settle
SHA = re.compile(r"^[0-9a-f]{40}$")
# A reason is kept by its category ("sprint_not_completed", "api_error"):
# the text after it can carry a path or a server's message.
REASON_CATEGORY = re.compile(r"^[a-z_]{1,64}")
REQUIRED = {
    "schema_version": int,
    "kind": str,
    "recorded_at": str,
    "company_id": int,
    "sprint_id": int,
    "sprint": dict,
    "agent_run_ids": list,
    "sandbox": dict,
    "container_mode": bool,
    "disagreements": list,
    "digest": str,
}
# What the record keeps of each reply (``sandbox_mode.replies_of``).
REPLY_FIELDS = (
    "run_id",
    "verification_id",
    "source",
    "kind",
    "folder",
    "mode",
    "isolated",
    "image_id",
)
# The sandbox summary's fields that ``verify`` computes again from the replies.
SUMMARY_FIELDS = (
    "observed",
    "observed_by",
    "container_mode",
    "replies",
    "modes",
    "images",
)


# ----------------------------------------------------------------- observing


def _sprint(api: Any, company_id: int, sprint_id: int) -> dict[str, Any]:
    sprint = next(
        (
            s
            # Archived sprints too: the list leaves them out by default.
            for s in api.get(
                f"/v1/sprints?company_id={company_id}&include_archived=true"
            )
            if s.get("id") == sprint_id
        ),
        None,
    )
    if sprint is None:
        raise LookupError(f"company {company_id} has no sprint {sprint_id}")
    return sprint


def settled_sprint(
    api: Any,
    company_id: int,
    sprint_id: int,
    timeout: float = SETTLE_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[dict[str, Any], bool]:
    """The sprint once its integration no longer reads ``integrating`` (a
    completed sprint reads ``none`` for a moment before its job is written),
    and whether it settled within *timeout*, as the harness's review step
    waits (``self_host._settled_integration``)."""
    start = clock()
    while True:
        sprint = _sprint(api, company_id, sprint_id)
        state = sprint.get("integration_state") or "none"
        waited = clock() - start
        busy = state == "integrating" or (
            state == "none"
            and sprint.get("status") == "completed"
            and waited < min(60, timeout)
        )
        if not busy:
            return sprint, True
        if waited >= timeout:
            return sprint, False
        sleep(3)


def observe(api: Any, company_id: int, sprint_id: int, **settle: Any) -> dict[str, Any]:
    """What the platform's API says of the run, read by the recorder once the
    sprint's integration has settled (*settle*: ``settled_sprint``'s options)."""
    sprint, settled = settled_sprint(api, company_id, sprint_id, **settle)
    board = api.get(f"/v1/sprints/{sprint_id}/board")
    tasks: dict[str, int] = {}
    for column in (board.get("columns") or {}).values():
        for item in column:
            status = str(item.get("status") or "unknown")
            tasks[status] = tasks.get(status, 0) + 1
    latest = (api.get(f"/v1/sprints/{sprint_id}/integration") or {}).get("latest") or {}
    asked = (api.get(f"/v1/companies/{company_id}/sandbox") or {}).get("mode")
    # Every run of the sprint or none: a full page raises Incomplete (fail closed).
    runs = sandbox_mode.sprint_runs(api, company_id, sprint_id)
    replies, looked_at = sandbox_mode.observe(api, company_id, sprint_id, runs=runs)
    kept = [
        {k: r.get(k) for k in REPLY_FIELDS}
        for r in sorted(
            replies, key=lambda r: (r["run_id"], r.get("verification_id") or 0)
        )
    ]
    sandbox = sandbox_mode.summarize(asked, kept, looked_at)
    commit = latest.get("commit")
    return {
        "company_id": company_id,
        "sprint_id": sprint_id,
        "sprint": {
            "status": sprint.get("status"),
            "integration_state": sprint.get("integration_state"),
            "integration_settled": settled,
            "integration": {
                "id": latest.get("id"),
                "status": latest.get("status"),
                "commit": commit
                if isinstance(commit, str) and SHA.match(commit)
                else None,
            },
            "tasks": dict(sorted(tasks.items())),
        },
        "agent_run_ids": sorted(int(r["id"]) for r in runs),
        "sandbox": sandbox,
        "container_mode": bool(sandbox["container_mode"]),
    }


def _sha(value: Any) -> str | None:
    return value if isinstance(value, str) and SHA.match(value) else None


def _checkout(section: Any) -> dict[str, Any] | None:
    """The snapshot's commits from a checkout section, never its path."""
    if not isinstance(section, dict):
        return None
    files = section.get("files")
    return {
        "head": _sha(section.get("head")),
        "source_head": _sha(section.get("source_head")),
        "files": files if isinstance(files, int) else None,
    }


def owner_action(run: dict[str, Any]) -> dict[str, Any]:
    """What the record keeps of the owner action's run."""
    seen = run.get("observations") or {}
    reason = run.get("reason")
    category = REASON_CATEGORY.match(reason) if isinstance(reason, str) else None
    tokens = seen.get("tokens_observed")
    return {
        "run_id": run.get("id"),
        "action": run.get("action"),
        "status": run.get("status"),
        "exit_status": run.get("exit_status"),
        "reason": category.group(0) if category else None,
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "tokens_observed": tokens if isinstance(tokens, int) else None,
    }


def _claimed(source: str, data: dict[str, Any]) -> dict[str, Any]:
    """The ids and mode a run's own report gives, to compare with the re-read."""
    if source == "owner_action":
        seen = data.get("observations") or {}
        return {
            "company_id": seen.get("company_id"),
            "sprint_id": seen.get("sprint_id"),
            "agent_run_ids": seen.get("agent_run_ids"),
            "observed": (seen.get("sandbox") or {}).get("observed"),
        }
    return {
        "company_id": (data.get("company") or {}).get("id"),
        "sprint_id": (data.get("sandbox") or {}).get("sprint_id")
        or (data.get("wait") or {}).get("sprint_id")
        or (data.get("issue") or {}).get("sprint_id"),
        "agent_run_ids": None,  # the harness's report does not list them
        "observed": (data.get("sandbox") or {}).get("observed"),
    }


def compare(observed: dict[str, Any], source: str, data: dict[str, Any]) -> list[str]:
    """Where the run's own report differs from what the recorder re-read."""
    claimed = _claimed(source, data)
    now = {
        "company_id": observed["company_id"],
        "sprint_id": observed["sprint_id"],
        "agent_run_ids": observed["agent_run_ids"],
        "observed": observed["sandbox"]["observed"],
    }
    out = []
    for key, value in claimed.items():
        if value is None:
            continue
        if key == "agent_run_ids":
            value = sorted(value)
        if value != now[key]:
            out.append(
                f"{source}.{key}: the run says {value!r}, the platform now says {now[key]!r}"
            )
    return out


# ------------------------------------------------------------------ the file


def digest(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "digest"}
    canonical = json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build(
    observed: dict[str, Any],
    *,
    recorded_at: datetime,
    owner_run: dict[str, Any] | None = None,
    harness_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    disagreements: list[str] = []
    checkout = None
    if owner_run is not None:
        disagreements += compare(observed, "owner_action", owner_run)
        checkout = _checkout((owner_run.get("observations") or {}).get("checkout"))
    if harness_report is not None:
        disagreements += compare(observed, "harness_report", harness_report)
        checkout = checkout or _checkout(harness_report.get("checkout"))
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "recorded_at": recorded_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "observed_by": "the platform's API, re-read by scripts/self_host/run_record.py",
        **observed,
        "owner_action": owner_action(owner_run) if owner_run is not None else None,
        "checkout": checkout,
        "disagreements": disagreements,
    }
    record["digest"] = digest(record)
    return record


def validate(record: Any) -> list[str]:
    """What is wrong with *record* (empty when it is sound)."""
    if not isinstance(record, dict):
        return ["the record is not a JSON object"]
    problems = [
        f"{key}: missing or not {kind.__name__}"
        for key, kind in REQUIRED.items()
        if not isinstance(record.get(key), kind)
        or (kind is int and isinstance(record.get(key), bool))
    ]
    if problems:
        return problems
    if record["schema_version"] != SCHEMA_VERSION:
        problems.append(
            f"schema_version: {record['schema_version']}, this reader knows {SCHEMA_VERSION}"
        )
    if record["kind"] != KIND:
        problems.append(f"kind: {record['kind']!r}, expected {KIND!r}")
    if not all(
        isinstance(i, int) and not isinstance(i, bool) for i in record["agent_run_ids"]
    ):
        problems.append("agent_run_ids: not a list of integers")
    else:
        problems += _sprint_problems(record["sprint"])
        problems += _sandbox_problems(record["sandbox"], record["agent_run_ids"])
    if record["container_mode"] is not record["sandbox"].get("container_mode"):
        problems.append("container_mode does not follow sandbox.container_mode")
    if record["digest"] != digest(record):
        problems.append("digest: does not match the record's content")
    return problems


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _str_or_none(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _sprint_problems(sprint: dict[str, Any]) -> list[str]:
    problems = []
    if not isinstance(sprint.get("status"), str):
        problems.append("sprint.status: missing or not str")
    if not _str_or_none(sprint.get("integration_state")):
        problems.append("sprint.integration_state: not str or null")
    if not isinstance(sprint.get("integration_settled"), bool):
        problems.append("sprint.integration_settled: missing or not bool")
    integration = sprint.get("integration")
    if not isinstance(integration, dict):
        problems.append("sprint.integration: missing or not dict")
    else:
        if not (integration.get("id") is None or _int(integration.get("id"))):
            problems.append("sprint.integration.id: not int or null")
        if not _str_or_none(integration.get("status")):
            problems.append("sprint.integration.status: not str or null")
        commit = integration.get("commit")
        if not (commit is None or (isinstance(commit, str) and SHA.match(commit))):
            problems.append("sprint.integration.commit: not a 40-hex sha or null")
    tasks = sprint.get("tasks")
    if not isinstance(tasks, dict) or not all(
        isinstance(k, str) and _int(v) and v >= 0 for k, v in tasks.items()
    ):
        problems.append("sprint.tasks: missing or not counts per status")
    return problems


def _reply_problems(i: int, reply: Any, run_ids: set[int]) -> list[str]:
    where = f"sandbox.runs[{i}]"
    if not isinstance(reply, dict):
        return [f"{where}: not an object"]
    problems = []
    if not _int(reply.get("run_id")) or reply["run_id"] not in run_ids:
        problems.append(f"{where}.run_id: not one of agent_run_ids")
    if not (reply.get("verification_id") is None or _int(reply.get("verification_id"))):
        problems.append(f"{where}.verification_id: not int or null")
    if reply.get("source") not in ("test_run", "command_runs"):
        problems.append(f"{where}.source: not test_run or command_runs")
    for key in ("kind", "folder", "image_id"):
        if not _str_or_none(reply.get(key)):
            problems.append(f"{where}.{key}: not str or null")
    if not isinstance(reply.get("mode"), str):
        problems.append(f"{where}.mode: missing or not str")
    if not isinstance(reply.get("isolated"), bool):
        problems.append(f"{where}.isolated: missing or not bool")
    return problems


def _sandbox_problems(sandbox: dict[str, Any], run_ids: list[int]) -> list[str]:
    """The replies' shape, and the summary computed again from them: a stored
    summary is never taken on its own word."""
    if not _str_or_none(sandbox.get("asked")):
        return ["sandbox.asked: not str or null"]
    replies = sandbox.get("runs")
    if not isinstance(replies, list):
        return ["sandbox.runs: missing or not a list"]
    known = set(run_ids)
    problems = [p for i, r in enumerate(replies) for p in _reply_problems(i, r, known)]
    if sandbox.get("runs_looked_at") != len(run_ids):
        problems.append("sandbox.runs_looked_at: not the number of agent_run_ids")
    if problems:
        return problems
    again = sandbox_mode.summarize(sandbox["asked"], replies, len(run_ids))
    return [
        f"sandbox.{key}: {sandbox.get(key)!r}, the replies give {again[key]!r}"
        for key in SUMMARY_FIELDS
        if sandbox.get(key) != again[key]
    ]


def refusal(record: dict[str, Any]) -> str | None:
    """Why ``--require-container`` refuses a sound record, or ``None``:
    container mode needs at least one reply, and every reply an isolated
    container."""
    replies = record["sandbox"]["runs"]
    if not replies:
        return "not container mode: no reply of the daemon reported a sandbox"
    if not record["container_mode"] or not all(
        r["mode"] == "container" and r["isolated"] for r in replies
    ):
        return f"not container mode: the daemon reported {record['sandbox'].get('observed')!r}"
    if record["disagreements"]:
        return (
            f"{len(record['disagreements'])} disagreement(s) with the run's own report"
        )
    return None


# ------------------------------------------------------------------- the CLI


def _load(path: str | None) -> dict[str, Any] | None:
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None


def cmd_record(args: argparse.Namespace, api: Any) -> int:
    owner_run, report = _load(args.owner_action_run), _load(args.harness_report)
    company_id, sprint_id = args.company_id, args.sprint_id
    for source, data in (("owner_action", owner_run), ("harness_report", report)):
        if data is not None:
            claimed = _claimed(source, data)
            company_id = company_id or claimed["company_id"]
            sprint_id = sprint_id or claimed["sprint_id"]
    if not company_id or not sprint_id:
        print(
            "record: --company-id and --sprint-id are needed (or a file that names them)",
            file=sys.stderr,
        )
        return 2
    observed = observe(
        api, int(company_id), int(sprint_id), timeout=args.settle_timeout
    )
    record = build(
        observed,
        recorded_at=datetime.now(UTC),
        owner_run=owner_run,
        harness_report=report,
    )
    text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    print(text, end="")
    if record["disagreements"]:
        return EXIT_DISAGREES
    return 0 if record["container_mode"] else EXIT_NOT_CONTAINER


def cmd_verify(args: argparse.Namespace) -> int:
    unsound = refused = False
    for path in args.records:
        try:
            record = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"{path}: unreadable: {exc}")
            unsound = True
            continue
        problems = validate(record)
        if problems:
            print(f"{path}: not sound: " + "; ".join(problems))
            unsound = True
            continue
        why = refusal(record) if args.require_container else None
        if why:
            print(f"{path}: refused: {why}")
            refused = True
            continue
        print(
            f"{path}: sound; company {record['company_id']}, sprint {record['sprint_id']}, "
            f"{len(record['agent_run_ids'])} agent run(s), observed {record['sandbox'].get('observed')}"
        )
    return 1 if unsound else EXIT_NOT_CONTAINER if refused else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser(
        "record", help="re-read a run through the API and write its record"
    )
    rec.add_argument(
        "--api", default=os.environ.get("FABRIQUE_API", "http://127.0.0.1:8000")
    )
    rec.add_argument("--company-id", type=int, help="the self-hosting company")
    rec.add_argument("--sprint-id", type=int, help="the run's sprint")
    rec.add_argument(
        "--owner-action-run", help="the owner action's run, as its GET returns it"
    )
    rec.add_argument("--harness-report", help="the harness's --report")
    rec.add_argument(
        "--settle-timeout",
        type=float,
        default=SETTLE_SECONDS,
        help="seconds to wait for the sprint's integration to settle (then recorded as not settled)",
    )
    rec.add_argument(
        "--out",
        required=True,
        help=f"the record's file (by convention {RUNS_DIR}/<name>.json)",
    )
    ver = sub.add_parser(
        "verify", help="check records: schema, digest and, if asked, container mode"
    )
    ver.add_argument("records", nargs="+")
    ver.add_argument("--require-container", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "verify":
        return cmd_verify(args)
    from self_host import (  # the harness's client: FABRIQUE_API_TOKEN as a bearer token
        Api,
        ApiError,
    )

    try:
        return cmd_record(args, Api(args.api, os.environ.get("FABRIQUE_API_TOKEN")))
    except (ApiError, LookupError, sandbox_mode.Incomplete) as exc:
        print(f"record: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
