"""A delivery's daemon commands: the workspace's one entry point for the loop.

After the daemon wrote a task's files, the loop has the daemon run, in the
company's sandbox, what the Verifier then judges (``loop/delivery_checks.py``,
``loop/delivery_suites.py``). This module composes each of those requests and
returns what the daemon replied, as observations (ADR 0012, ADR 0018):

- ``install_dependencies``: the install when a manifest changed
  (``dependency_install.py``);
- ``run_tests``: the project's test command through ``workspace.execute``,
  kept as ``evidence["test_run"]`` and ``evidence["ci"]``
  (``workspace_daemon.record_test_run``), with its whole output read back and
  hashed (``run_logs.py``);
- ``folders_to_run``, ``sandbox_box`` and ``run_in_folder``: the suites of the
  folders the delivery wrote in and the every-delivery commands, each as
  ``cd <folder> && <command>`` (``stack_roots.py``, ``folder_commands.py``);
- ``check_app``: the application started in the sandbox and probed
  (``workspace.app.check``, ``vscode-daemon/app_run.py``), bounded by the
  daemon's own phases;
- ``plant_faults``: whether the tests notice small faults in the delivered
  code (``workspace.faults``);
- ``browser_image``: the browser sandbox image of the Playwright release the
  project pins, from the daemon's fresh snapshot (``browser_images.py``).

The loop chooses the command (the acceptance tests' verbose flag, QA's browser
smoke tests as the e2e command) and reads the output against the criteria;
nothing here judges a reply.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from config import settings

from services.workspace import (
    browser_images,
    daemon_liveness,
    dependency_install,
    folder_commands,
    run_logs,
    sandbox,
    stack_image,
    stack_roots,
    workspace_daemon,
)
from services.workspace.project_profile import Context

logger = logging.getLogger(__name__)

# The application check's bounded phases beyond the ready and e2e bounds, as
# ``vscode-daemon/app_run.py`` sets them: ``docker run -d`` (LAUNCH_SECONDS,
# 120 s, a cold image is pulled), the last inspect and probe and the teardown
# (logs, removal), each a runtime call of RUNTIME_CALL_SECONDS (30 s).
APP_OVERHEAD_SECONDS = 120.0 + 4 * 30.0
# The browser probe before a browser e2e command (vscode-daemon/browser_probe.py,
# PROBE_SECONDS) and the full log's upload after the run.
BROWSER_PROBE_SECONDS = 90.0
# The security probe once the application listens (vscode-daemon/security_probe.py,
# PROBE_SECONDS: its own 40 s bound and the in-container margin).
SECURITY_PROBE_SECONDS = 60.0
FULL_LOG_UPLOAD_SECONDS = 60.0
# The faults planted in a delivery (``plant_faults``): the daemon's bound for
# all their runs, and the start and removal of the containers around it.
FAULTS_SUBJECT = "workspace.faults"
FAULTS_SECONDS = 300
FAULTS_MARGIN_SECONDS = 90.0
REPLY_MARGIN_SECONDS = dependency_install.REPLY_MARGIN_SECONDS

# The fields of the application check's reply the checks read.
_APP_FIELDS = (
    "started",
    "listening",
    "ready_seconds",
    "ready_timeout_seconds",
    "exit_code",
    "probe",
    "e2e",
    "log",
    "stopped",
    "sandbox",
    "refused",
    "browser_probe",
    "security_probe",
)


async def prepare_stack_image(ctx: Context) -> None:
    """Have the daemon build the project's sandbox image before the install
    and the tests, when the company's sandbox runs in it; the reply goes on
    the evidence as ``stack_image`` (``stack_image.prepare``)."""
    try:
        box = await asyncio.to_thread(
            sandbox.request_for_sprint, ctx.sprint, ctx.engine
        )
    except sandbox.PolicyUnavailable:
        return  # Each command records the reason itself.
    built = await stack_image.prepare(ctx.nats, ctx.evidence["workspace_root"], box)
    if built is not None:
        ctx.evidence["stack_image"] = built


async def install_dependencies(ctx: Context) -> None:
    """Install the dependencies when a manifest the delivery wrote changed;
    the reply goes on the evidence (``dependency_install.install_if_needed``)."""
    await dependency_install.install_if_needed(ctx)


async def run_tests(ctx: Context, command: str) -> str | None:
    """Run *command*, the project's tests, through the daemon in the company's
    sandbox; ``evidence["test_run"]`` and ``evidence["ci"]`` record the reply
    and its full log. Returns the output received, or ``None`` when nothing
    ran (no sandbox policy, a silent daemon: ``test_run`` says why).

    With ``evidence["test_report"]`` set to ``"junit"`` (a sprint's
    integration, ``release/suite_baseline``) the daemon is asked for pytest's
    JUnit report at a path it names (``vscode-daemon/junit_report.py``), and
    what it read back is kept, unparsed, as ``evidence["test_report_reply"]``."""
    evidence = ctx.evidence
    report = evidence.get("test_report")
    try:
        box = await asyncio.to_thread(
            sandbox.request_for_sprint, ctx.sprint, ctx.engine
        )
    except sandbox.PolicyUnavailable as e:
        # Never run agent code under a guessed sandbox: the tests stay unverified.
        evidence["test_run"] = {"command": command, "reason": str(e)}
        return None
    full_log = run_logs.request_spec(ctx.nats)
    try:
        result = await ctx.nats.request(
            "workspace.execute",
            {
                "command": command,
                "workspace_root": evidence["workspace_root"],
                "sprint_id": ctx.sprint["id"],
                # Agent-written code: run as the company's sandbox says.
                "sandbox": box,
                # A real suite takes minutes; the daemon's default is 120 s.
                "timeout_seconds": sandbox.test_seconds(),
                **run_logs.request_field(full_log),
                **({"test_report": {"format": report}} if report else {}),
            },
            timeout=sandbox.test_wait()
            + (FULL_LOG_UPLOAD_SECONDS if full_log.get("bucket") else 0),
        )
    except Exception as e:  # noqa: BLE001 - A silent daemon leaves the tests unverified.
        evidence["test_run"] = {
            "command": command,
            "reason": f"the workspace daemon did not reply ({type(e).__name__})",
        }
        return None
    workspace_daemon.record_test_run(evidence, command, result)
    evidence["test_run"]["full_log"] = await run_logs.observe(
        ctx.nats, full_log, result
    )
    reply = result if isinstance(result, dict) else {}
    if report:
        evidence["test_report_reply"] = reply.get("test_report")
    return f"{reply.get('stdout') or ''}{reply.get('stderr') or ''}"


async def folders_to_run(
    ctx: Context, root_command: str | None
) -> tuple[list[dict[str, Any]], str]:
    """The folders whose suites the delivery runs, and why
    (``stack_roots.selected``): the files are the daemon's report of what it
    wrote, never the agent's list."""
    return stack_roots.selected(
        await ctx.folders(),
        stack_roots.changed_paths(ctx.evidence),
        bool(root_command),
    )


def changed_paths(evidence: dict[str, Any]) -> list[str] | None:
    """The files the daemon saw the delivery write, or ``None`` without a
    report (``stack_roots.changed_paths``)."""
    return stack_roots.changed_paths(evidence)


def folder_of(path: str, folders: list[dict[str, Any]]) -> str | None:
    """The deepest folder holding *path*, or ``None`` (``stack_roots.folder_of``)."""
    return stack_roots.folder_of(path, folders)


async def hash_files(ctx: Context, paths: list[str]) -> dict[str, str]:
    """The sha256 the daemon reads from disk for each present file
    (``workspace.hash``), in the delivery's folder; a file it did not
    report present is left out."""
    reply = await workspace_daemon.daemon_request(
        ctx.nats,
        "workspace.hash",
        {"workspace_root": ctx.evidence.get("workspace_root"), "paths": paths},
        settings.WORKSPACE_WRITE_TIMEOUT_SECONDS,
    )
    return {
        f["path"]: f["sha256"]
        for f in reply.get("files") or []
        if isinstance(f, dict) and f.get("status") == "present" and f.get("sha256")
    }


async def commit_paths(ctx: Context, paths: list[str], message: str) -> dict[str, Any]:
    """Commit *paths* as they are on disk on the delivery's task branch
    (``workspace.git.commit``, ``vscode-daemon/git_commit.py``): the daemon's
    reply, or ``{"error": ...}``."""
    git = ctx.evidence.get("git") or {}
    return await workspace_daemon.daemon_request(
        ctx.nats,
        "workspace.git.commit",
        {
            "workspace_root": git.get("repository"),
            "branch": git.get("branch"),
            "paths": paths,
            "message": message,
        },
        settings.WORKSPACE_WRITE_TIMEOUT_SECONDS,
    )


async def sandbox_box(ctx: Context) -> tuple[dict[str, Any] | None, str | None]:
    """The company's sandbox for the delivery's commands, or ``None`` and why."""
    return await folder_commands.sandbox_box(ctx)


async def run_in_folder(
    ctx: Context,
    kind: str,
    folder: str | None,
    command: str,
    box: dict[str, Any] | None,
    unavailable: str | None,
) -> tuple[dict[str, Any], str]:
    """Run *command* in *folder* through the daemon: the record kept in
    ``evidence["command_runs"]`` and the output received
    (``folder_commands.execute``)."""
    return await folder_commands.execute(ctx, kind, folder, command, box, unavailable)


async def plant_faults(ctx: Context, request: dict[str, Any]) -> dict[str, Any]:
    """Have the daemon plant faults in the delivered code and run the tests
    against each (``workspace.faults``, ``vscode-daemon/planted_faults.py``):
    its reply, or ``{"reason": ...}`` when nothing was measured. Only a daemon
    that announces the subject is asked."""
    if daemon_liveness.announces(FAULTS_SUBJECT) is not True:
        return {"reason": "the workspace daemon does not announce it"}
    box, unavailable = await folder_commands.sandbox_box(ctx)
    if box is None:
        return {"reason": unavailable or "no sandbox"}
    try:
        return await workspace_daemon.daemon_request(
            ctx.nats,
            FAULTS_SUBJECT,
            {
                "workspace_root": ctx.evidence.get("workspace_root"),
                "sandbox": box,
                "timeout_seconds": sandbox.test_seconds(),
                "total_seconds": FAULTS_SECONDS,
                **request,
            },
            FAULTS_SECONDS + FAULTS_MARGIN_SECONDS,
        )
    except (workspace_daemon.DaemonUnavailable, workspace_daemon.DaemonError) as e:
        logger.warning("No fault planted in the delivery: %s", e)
        return {"reason": str(e)[:300] or type(e).__name__}


async def browser_image(ctx: Context) -> dict[str, Any] | None:
    """The image a browser e2e command runs in, chosen from the Playwright
    release the project pins (``browser_images.select``); ``None`` when
    ``DELIVERY_BROWSER_IMAGES`` lists none. The version is read from a
    snapshot the daemon takes now, after the install (which may have written
    the lockfile), never from what the producer reported."""
    images, refused = browser_images.parse(settings.DELIVERY_BROWSER_IMAGES)
    if not images and not refused:
        return None
    pin = None
    try:
        project = await workspace_daemon.inspect_project(
            ctx.nats, ctx.evidence.get("workspace_root") or "", snapshot=True
        )
        snapshot = project.get("snapshot") if isinstance(project, dict) else None
        pin = snapshot.get("playwright") if isinstance(snapshot, dict) else None
    except Exception:  # noqa: BLE001 - No observation: the version is unknown.
        pin = None
    return browser_images.select(pin, settings.DELIVERY_BROWSER_IMAGE, images, refused)


def unverifiable_e2e(command: str, choice: dict[str, Any]) -> dict[str, Any]:
    """``app_run["e2e"]`` for a browser suite not run: no image is known to
    match the project's Playwright (``browser_images.unverifiable_e2e``)."""
    return browser_images.unverifiable_e2e(command, choice)


def app_record(reply: Any) -> dict[str, Any]:
    """The application check's reply, kept with only the fields the checks read."""
    reply = reply if isinstance(reply, dict) else {}
    record = {k: reply[k] for k in _APP_FIELDS if k in reply}
    if reply.get("error"):
        record["reason"] = reply["error"]
    return record


async def check_app(
    ctx: Context,
    profile: dict[str, Any],
    box: dict[str, Any],
    e2e: str | None,
    browser: bool,
) -> tuple[dict[str, Any], bool]:
    """Start the application with *profile*'s command in *box*, probe it, run
    *e2e* when given (after a browser probe when *browser*) and stop it.

    Returns the record for ``evidence["app_run"]`` and whether the daemon
    replied: its kept fields, the probes asked for and the full log; without
    a reply, only ``reason``."""
    ready = float(settings.DELIVERY_APP_READY_TIMEOUT_SECONDS)
    e2e_timeout = float(settings.DELIVERY_E2E_TIMEOUT_SECONDS)
    full_log = run_logs.request_spec(ctx.nats)
    try:
        reply = await ctx.nats.request(
            "workspace.app.check",
            {
                "workspace_root": ctx.evidence["workspace_root"],
                "start_command": profile.get("start"),
                "port": int(profile["port"]),
                "probe_path": profile.get("probe_path") or "/",
                "e2e_command": e2e,
                "ready_timeout_seconds": ready,
                "e2e_timeout_seconds": e2e_timeout,
                "sandbox": box,
                "sprint_id": ctx.sprint.get("id"),
                "security_probe": True,
                **({"browser_probe": True} if browser else {}),
                **run_logs.request_field(full_log),
            },
            timeout=ready
            + (e2e_timeout if e2e else 0)
            + APP_OVERHEAD_SECONDS
            + SECURITY_PROBE_SECONDS
            + (BROWSER_PROBE_SECONDS if browser else 0)
            + (FULL_LOG_UPLOAD_SECONDS if full_log.get("bucket") else 0)
            + REPLY_MARGIN_SECONDS,
        )
    except Exception as e:  # noqa: BLE001 - A silent daemon leaves it unverified.
        return {
            "reason": f"the workspace daemon did not reply ({type(e).__name__})"
        }, False
    record = app_record(reply)
    # Asked for on every check: a reply without it is not observed, never clean.
    record["security_probe_requested"] = True
    if browser:
        record["browser_probe_requested"] = True
    record["full_log"] = await run_logs.observe(
        ctx.nats, full_log, reply, "workspace.app.check"
    )
    return record, True
