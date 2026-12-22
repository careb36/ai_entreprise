"""What the person who runs this daemon lets it do on their computer (issue #953).

Three limits, set only in this machine's environment, held here before any
handler runs, whatever the backend asks:

- **The project roots** (``FABRIQUE_PROJECT_ROOTS``, folders separated as in
  ``PATH``). Every ``workspace_root``, and the folder ``workspace.browse`` and
  ``workspace.inspect`` read, must be under one of them once symlinks are
  resolved. Unset, the root is the person's home folder, where people clone
  their projects, plus the folders this machine's own ``WORKSPACE_ROOT`` and
  ``FABRIQUE_SELF_HOST_ROOT`` name. Under any root a hidden folder is refused
  (settings, keys and the daemon's state live there), except a task's or
  sprint's worktree of an allowed project; so is La Fabrique's own checkout,
  and a folder that contains it. A folder the operator lists by name is
  allowed whatever it is. The home folder itself is never a project unless
  listed. The self-hosting handlers take no path (``self_host_checkout``).
- **Host mode.** A command with no isolation runs only where
  ``FABRIQUE_SANDBOX_REQUIRED=host`` says that nothing more is required.
  ``container`` and ``bwrap`` raise a host request to that mode, as before
  (``sandbox.normalize``); unset, or any other value, refuses it.
- **Variables for the sandbox.** Of the names a request lists in
  ``sandbox.env``, only those in ``FABRIQUE_SANDBOX_ENV_ALLOW`` are passed;
  none when it is unset, and never the daemon's own (``NATS_*``,
  ``FABRIQUE_*``, ``host_process.DAEMON_NAMES``). The others are listed in the
  reply's ``sandbox.env_refused``.

The daemon announces the limits in ``workspace.status`` (``status``), so the
interface can say why something is refused. The defaults follow NIST SP
800-53 AC-6 (least privilege) and CM-7 (least functionality): what is not
stated is not allowed, and the refusal names the setting that allows it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple, Optional

import host_process

logger = logging.getLogger("fabrique-daemon")

ROOTS_ENV = "FABRIQUE_PROJECT_ROOTS"
SANDBOX_ENV = "FABRIQUE_SANDBOX_REQUIRED"
ENV_ALLOW_ENV = "FABRIQUE_SANDBOX_ENV_ALLOW"
ISOLATED = ("container", "bwrap")
WORKTREES_DIR = "fabrique-worktrees"  # git_workspace.WORKTREES_DIR
# Subjects whose ``path`` is a folder of this machine, not one inside a project.
FOLDER_SUBJECTS = ("workspace.browse", "workspace.inspect")
# Subjects the daemon serves in its default folder when the request names none.
DEFAULTED_SUBJECTS = ("workspace.generate", "workspace.execute")
DEFAULT_WORKSPACE = "~/factory-workspaces"
COMMAND_SUBJECTS = ("workspace.execute", "workspace.app.check", "workspace.faults")
# Replies that report a failure in their own shape (PROTOCOL.md §4).
OK_ERROR_SUBJECTS = ("workspace.console.prepare", "workspace.console.collect", "workspace.git.prepare")
# Per-user application data, kept in folders the platform does not mark hidden.
HOME_DATA = {"darwin": "library", "win32": "appdata"}


class Root(NamedTuple):
    path: Path
    listed: bool  # Named by the operator: the folder itself may be a project.


def _resolved(raw: str) -> Optional[Path]:
    """*raw* with ``~`` expanded and symlinks resolved."""
    try:
        return Path(os.path.expanduser(raw)).resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _same(a: Path, b: Path) -> bool:
    """One folder, whatever the spelling (a case-insensitive disk, a bind mount)."""
    if a == b:
        return True
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def _below(path: Path, folder: Path) -> Optional[tuple[str, ...]]:
    """The parts of *path* under *folder* (empty: the folder itself), else ``None``."""
    for depth, ancestor in enumerate((path, *path.parents)):
        if _same(ancestor, folder):
            return path.parts[len(path.parts) - depth:]
    return None


def roots() -> list[Root]:
    raw = os.getenv(ROOTS_ENV, "")
    if raw.strip():
        found = []
        for entry in filter(None, (e.strip() for e in raw.split(os.pathsep))):
            folder = _resolved(entry) if os.path.isabs(os.path.expanduser(entry)) else None
            if folder is not None:
                found.append(Root(folder, True))
        return found  # Nothing usable: nothing is allowed.
    found = []
    home = _resolved("~")
    if home is not None and home.is_absolute() and home.parent != home:
        found.append(Root(home, False))
    for name in ("WORKSPACE_ROOT", "FABRIQUE_SELF_HOST_ROOT"):
        folder = _resolved(os.environ[name]) if os.getenv(name, "").strip() else None
        if folder is not None:
            found.append(Root(folder, True))
    return found


def problems() -> list[str]:
    """What is wrong with ``FABRIQUE_PROJECT_ROOTS``, for the log and the status."""
    entries = [e.strip() for e in os.getenv(ROOTS_ENV, "").split(os.pathsep) if e.strip()]
    out = [f"{ROOTS_ENV}: {e} is not an absolute path" for e in entries if not os.path.isabs(os.path.expanduser(e))]
    if not roots():
        out.append(f"no folder is allowed: set {ROOTS_ENV}")
    return out


def own_checkouts() -> list[Path]:
    """La Fabrique's own code on this machine: the checkout this daemon runs
    from, and the self-hosting source when one is named."""
    here = Path(__file__).resolve().parents[1]
    found = [here] if (here / "vscode-daemon" / "daemon.py").is_file() else []
    source = os.getenv("FABRIQUE_SELF_HOST_SOURCE", "").strip()
    folder = _resolved(source) if source else None
    return [*found, *([folder] if folder is not None else [])]


def _hidden(parts: tuple[str, ...]) -> bool:
    return any(part.startswith(".") for part in parts)


def _project_parts(parts: tuple[str, ...]) -> tuple[str, ...]:
    """*parts* without a worktree's place in its repository
    (``<project>/.git/…/fabrique-worktrees/<name>``): the project's own parts."""
    if ".git" in parts:
        at = parts.index(".git")
        inside = parts[at + 1:]
        if len(inside) >= 2 and inside[-2] == WORKTREES_DIR and not _hidden(inside):
            return parts[:at]
    return parts


def _allowed_by(root: Root, path: Path, browsing: bool) -> bool:
    parts = _below(path, root.path)
    if parts is None:
        return False
    if not parts:
        return root.listed or browsing
    project = _project_parts(parts)
    if not project:
        return root.listed  # A worktree of the root itself.
    if _hidden(project):
        return False
    if not root.listed and project[0].casefold() == HOME_DATA.get(sys.platform):
        return False
    for own in own_checkouts():
        if _below(root.path, own) is not None:
            continue  # The operator listed it, or a folder inside it.
        if _below(path, own) is not None or (not browsing and _below(own, path) is not None):
            return False
    return True


def allowed(path: Path, browsing: bool = False) -> bool:
    """Whether the resolved *path* may be a project, or, *browsing*, be listed."""
    return any(_allowed_by(root, path, browsing) for root in roots())


def refusal(raw: str, browsing: bool = False) -> Optional[str]:
    """Why the folder *raw* is refused on this computer, or ``None``."""
    # As sent and stripped: some handlers strip it, some do not.
    paths = [_resolved(spelling) for spelling in dict.fromkeys((raw.strip(), raw))]
    if raw.strip() and all(path is not None and allowed(path, browsing) for path in paths):
        return None
    listed = ", ".join(str(root.path) for root in roots()) or "none"
    return (
        f"{paths[0] or raw} is not a project folder this daemon may use on {platform.node() or 'this computer'}. "
        f"It works under: {listed}; never in hidden folders or La Fabrique's own code. "
        f"Whoever runs the daemon sets the folders with {ROOTS_ENV}."
    )


# -- host mode and the sandbox's variables ----------------------------------


def _floor() -> str:
    return os.getenv(SANDBOX_ENV, "").strip().lower()


def host_allowed() -> bool:
    return _floor() == "host"


def host_refusal(sandbox: Any) -> Optional[str]:
    """Why a command that would run on the host is refused, or ``None``."""
    raw = sandbox if isinstance(sandbox, dict) else {}
    if str(raw.get("mode") or "host").strip().lower() != "host" or _floor() in ISOLATED or host_allowed():
        return None
    return (
        "sandbox unavailable: host mode is off on this daemon. Choose the container mode, "
        f"or whoever runs the daemon allows it with {SANDBOX_ENV}=host"
    )


def env_allowed() -> frozenset[str]:
    """The names ``FABRIQUE_SANDBOX_ENV_ALLOW`` lists, the daemon's own left out."""
    names = (n.strip() for n in os.getenv(ENV_ALLOW_ENV, "").split(","))
    return frozenset(n for n in names if n and not host_process.daemon_own(n.upper()))


def limit_env(sandbox: dict[str, Any]) -> dict[str, Any]:
    """*sandbox* with only the variables the operator lets through, the others
    under ``env_refused``: the daemon's word, never the request's."""
    names = sandbox.get("env")
    asked = {str(n).strip() for n in names if isinstance(n, str) and n.strip()} if isinstance(names, list) else set()
    let_through = env_allowed()
    kept = {k: v for k, v in sandbox.items() if k != "env_refused"}
    if not asked:
        return {**kept, "env": []}
    refused = sorted(asked - let_through)
    if refused:
        logger.warning("Variables not passed to the sandbox (%s): %s", ENV_ALLOW_ENV, ", ".join(refused))
    return {**kept, "env": sorted(asked & let_through), **({"env_refused": refused} if refused else {})}


# -- every request ----------------------------------------------------------


def _refused_reply(subject: str, data: dict[str, Any], message: str) -> dict[str, Any]:
    """*message* in the shape the backend reads a failure of *subject* in."""
    if subject == "workspace.generate":
        return {"ok": False, "workspace_root": data.get("workspace_root"), "files": [], "error": message}
    if subject == "workspace.execute":
        return {"success": False, "error": message}
    if subject == "workspace.app.check":
        return {"error": message}
    if subject in OK_ERROR_SUBJECTS:
        return {"ok": False, "error": message}
    return {"error": {"status": 403, "message": message}}


def check(subject: str, data: dict[str, Any]) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    """``(request, None)``, the request as the operator allows it, or
    ``(request, reply)`` with the refusal to answer instead of serving it."""
    field = "path" if subject in FOLDER_SUBJECTS else "workspace_root"
    folder = data.get(field)
    if subject in FOLDER_SUBJECTS and isinstance(folder, str) and folder.strip():
        if not Path(os.path.expanduser(folder.strip())).is_absolute():
            return data, None  # The handler refuses it, as malformed.
    if not folder and subject in DEFAULTED_SUBJECTS:
        folder = os.getenv("WORKSPACE_ROOT") or DEFAULT_WORKSPACE  # What ``daemon.py`` uses.
    if isinstance(folder, str) and folder:
        why = refusal(folder, browsing=subject == "workspace.browse")
        if why:
            logger.warning("Refused %s: %s", subject, why)
            return data, _refused_reply(subject, data, why)
        if data.get(field) and folder.startswith("~"):
            data = {**data, field: os.path.expanduser(folder)}  # The folder judged is the one used.
    elif subject == "workspace.browse":
        first = _first_folder()
        if first is None:
            return data, _refused_reply(subject, data, f"This daemon may use no folder: whoever runs it sets {ROOTS_ENV}.")
        data = {**data, "path": first}
    if subject in COMMAND_SUBJECTS:
        why = host_refusal(data.get("sandbox"))
        if why:
            return data, _refused_reply(subject, data, why)
        if isinstance(data.get("sandbox"), dict):
            data = {**data, "sandbox": limit_env(data["sandbox"])}
    return data, None


def _first_folder() -> Optional[str]:
    """Where the folder picker opens: the home folder, or the first root when
    the home folder may not be listed."""
    home = _resolved("~")
    if home is not None and allowed(home, browsing=True):
        return str(home)
    return next((str(root.path) for root in roots()), None)


def limit_listing(listing: dict[str, Any]) -> dict[str, Any]:
    """A ``workspace.browse`` listing with only the folders that may be opened."""
    def shown(raw: Any) -> bool:
        path = _resolved(raw) if isinstance(raw, str) else None
        return path is not None and allowed(path, browsing=True)

    return {
        **listing,
        "parent": listing["parent"] if shown(listing["parent"]) else None,
        "entries": [e for e in listing["entries"] if shown(e["path"])],
        "shortcuts": [s for s in listing["shortcuts"] if shown(s["path"])],
        "roots": [{"name": str(r.path), "path": str(r.path)} for r in roots()],
    }


def guarded(nc: Any, subject: str, callback: Any) -> Any:
    """*callback* of *subject* behind ``check``: ``daemon.subscriptions`` wraps
    every subject with it, so a new handler is held to the limits too."""
    async def limited(msg: Any) -> None:
        try:
            data = json.loads(msg.data.decode() or "{}")
        except (ValueError, UnicodeDecodeError):
            data = None
        # Nothing to act on, or a sprint kickoff story, which is never answered.
        if not isinstance(data, dict) or (subject == "workspace.generate" and not data.get("files")):
            return await callback(msg)
        checked, reply = await asyncio.to_thread(check, subject, data)
        if reply is not None:
            if msg.reply:
                await nc.publish(msg.reply, json.dumps(reply).encode())
            return None
        if checked is not data:
            msg = SimpleNamespace(subject=msg.subject, reply=msg.reply, data=json.dumps(checked).encode())
        return await callback(msg)

    return limited


def status() -> dict[str, Any]:
    """The limits, for ``workspace.status``: folders and names, never a value."""
    return {
        "project_roots": {
            "configured": bool(os.getenv(ROOTS_ENV, "").strip()),
            "roots": [str(root.path) for root in roots()],
            "problems": problems(),
        },
        "host_mode": {"allowed": host_allowed(), "required": _floor() if _floor() in ISOLATED else None},
        "sandbox_variables": {"allowed": sorted(env_allowed())},
    }


def report_at_start() -> None:
    now = status()
    logger.info("Project folders (%s): %s", ROOTS_ENV if now["project_roots"]["configured"] else "default",
                os.pathsep.join(now["project_roots"]["roots"]) or "none")
    for problem in now["project_roots"]["problems"]:
        logger.warning(problem)
    if now["host_mode"]["allowed"]:
        logger.warning("Host mode is on: commands the backend sends may run without isolation (%s=host)", SANDBOX_ENV)
    elif now["host_mode"]["required"] is None:
        logger.info("Host mode is off: commands run in a container or bubblewrap, or are refused (%s)", SANDBOX_ENV)
