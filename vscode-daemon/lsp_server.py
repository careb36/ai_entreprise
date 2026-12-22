"""Language servers the daemon starts and owns, for code navigation (issue #893).

Off unless the person running the daemon names a server per language in
``FABRIQUE_LSP_SERVERS`` (a JSON object). Only that setting chooses what
runs: never a request, a project file or an agent. A language's server must
be one of the executables allow-listed below (``LANGUAGES``), already
installed on this machine: the daemon never downloads or installs one. It
runs with fixed arguments (``--stdio``), without a shell, from the project
folder, with an environment kept to a few named variables (``SAFE_ENV``: no
token, key or NATS credential of the daemon's reaches it) and a ``PATH``
without relative entries or entries inside the project. The executable
itself may not live inside the project, and the person's own deny list
(``FABRIQUE_COMMAND_DENY``) applies to it as to every command.

The server runs on the host, outside the sandbox a test runs in: a language
server needs the toolchain the person installed, which a test container does
not have. It is used read-only: the client advertises no edit, code action or
command capability, a server's ``workspace/applyEdit`` and every request the
client does not know are refused, and nothing the server says is written to
disk. ``FABRIQUE_LSP_CONFINE=bwrap`` (Linux) runs it under bubblewrap with
the whole file system read-only, no network and its own process namespace;
with ``FABRIQUE_SANDBOX_REQUIRED`` set (the person refuses the host for agent
code), the daemon serves no language server unless it is confined that way.
``typescript-language-server`` would otherwise run the TypeScript the project
installed in its ``node_modules``: the daemon needs ``tsserver_path``, a
TypeScript outside the project, passes it as ``tsserver.path`` and turns off
automatic typings acquisition (which runs npm).

Bounds: ``FABRIQUE_LSP_MAX_SERVERS`` processes at once (the least recently
used idle one is stopped to make room; when all are busy the lookup says so),
a start-up deadline for ``initialize``, a deadline per request (then
``$/cancelRequest`` and, past a short grace, the process is stopped), an idle
time after which a server is shut down, and a bound on each message
(``lsp_wire``). One query at a time per server.

The process handling follows DeepSeek Harness's ``packages/lsp/lsp-stdio``
(``src/instance.ts``, ``src/connection.ts``, ``src/index.ts``; MIT,
Copyright (c) 2026 DeepSeek): the ``initialize`` handshake with
``processId`` and the workspace folder, the transient ``didOpen`` /
request / ``didClose`` per query, the answers to the server's own requests,
cancel then tear down on a deadline, and a bounded shutdown. Translated to
Python with threads; the configuration, allow-list, confinement and pool
bounds are La Fabrique's.
"""

from __future__ import annotations

import atexit
import itertools
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import command_policy
import lsp_wire

logger = logging.getLogger("fabrique-daemon.lsp")

CONFIG_ENV = "FABRIQUE_LSP_SERVERS"
CONFINE_ENV = "FABRIQUE_LSP_CONFINE"
LANGUAGES: Dict[str, Dict[str, Any]] = {
    "python": {
        "servers": ("pyright-langserver", "basedpyright-langserver"),
        "extensions": {".py": "python", ".pyi": "python"},
    },
    "typescript": {
        "servers": ("typescript-language-server",),
        "extensions": {
            ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "typescriptreact",
            ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascriptreact",
        },
    },
}
ARGS = ("--stdio",)
SAFE_ENV = (
    "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP", "USER", "LOGNAME",
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
)
# (name, default, low, high): seconds, except the server count.
BOUNDS = {
    "max_servers": ("FABRIQUE_LSP_MAX_SERVERS", 4, 1, 16),
    "start_seconds": ("FABRIQUE_LSP_START_SECONDS", 30, 1, 120),
    "request_seconds": ("FABRIQUE_LSP_REQUEST_SECONDS", 10, 1, 60),
    "idle_seconds": ("FABRIQUE_LSP_IDLE_SECONDS", 300, 5, 3600),
}
CANCEL_GRACE_SECONDS = 2.0
SHUTDOWN_SECONDS = 3.0
MAX_CONFIG_ITEMS = 100
CLIENT_CAPABILITIES = {
    "general": {"positionEncodings": ["utf-16"]},
    "workspace": {"workspaceFolders": True, "configuration": True, "applyEdit": False},
    "textDocument": {
        "synchronization": {"dynamicRegistration": False},
        "hover": {"contentFormat": ["markdown", "plaintext"]},
        "definition": {"linkSupport": True},
        "references": {},
    },
}
_NOOP_REQUESTS = ("window/workDoneProgress/create", "client/registerCapability", "client/unregisterCapability")


class Unavailable(Exception):
    """No answer from a language server; ``state`` and the message say why."""

    def __init__(self, state: str, message: str):
        super().__init__(message)
        self.state = state
        self.message = message


def _bound(name: str) -> float:
    env, default, low, high = BOUNDS[name]
    try:
        value = float(os.getenv(env, default))
    except ValueError:
        value = default
    return min(max(value, low), high)


def _search_path() -> str:
    """The daemon's PATH (with the user's usual tool folders), absolute entries only."""
    import shell_exec  # Its PATH finds node under nvm and Homebrew.

    raw = shell_exec.build_command_env().get("PATH", "")
    return os.pathsep.join(p for p in raw.split(os.pathsep) if p and os.path.isabs(p))


def _executable_name(path: str) -> str:
    name = Path(path).name
    if os.name == "nt":
        for suffix in (".cmd", ".exe", ".bat", ".ps1"):
            if name.lower().endswith(suffix):
                return name[: -len(suffix)]
    return name


def settings() -> Dict[str, Any]:
    """``{"servers": {language: spec}, "problems": [...], "confine": ...}`` from
    this machine's settings, read again on each call."""
    out: Dict[str, Any] = {"servers": {}, "problems": [], "confine": None}
    raw = os.getenv(CONFIG_ENV, "").strip()
    if not raw:
        return out
    confine = os.getenv(CONFINE_ENV, "").strip().lower() or "none"
    if confine not in ("none", "bwrap"):
        out["problems"].append(f"{CONFINE_ENV} must be none or bwrap")
        return out
    if confine == "bwrap" and (not sys.platform.startswith("linux") or not shutil.which("bwrap")):
        out["problems"].append("bubblewrap is not on this machine")
        return out
    if os.getenv("FABRIQUE_SANDBOX_REQUIRED", "").strip().lower() not in ("", "host") and confine != "bwrap":
        out["problems"].append(f"FABRIQUE_SANDBOX_REQUIRED is set: a language server needs {CONFINE_ENV}=bwrap")
        return out
    out["confine"] = confine
    try:
        config = json.loads(raw)
    except ValueError:
        out["problems"].append(f"{CONFIG_ENV} is not JSON")
        return out
    if not isinstance(config, dict):
        out["problems"].append(f"{CONFIG_ENV} must be an object of languages")
        return out
    search = _search_path()
    deny = command_policy.local_deny()
    for language, entry in sorted(config.items()):
        spec = _spec(language, entry, search, deny)
        if isinstance(spec, str):
            out["problems"].append(spec)
        else:
            out["servers"][language] = spec
    return out


def _spec(language: str, entry: Any, search: str, deny: List[str]) -> Any:
    known = LANGUAGES.get(language)
    if known is None:
        return f"{language}: not a language the daemon serves ({', '.join(sorted(LANGUAGES))})"
    entry = {"command": entry} if isinstance(entry, str) else entry
    command = entry.get("command") if isinstance(entry, dict) else None
    if not isinstance(command, str) or not command.strip() or any(c.isspace() for c in command.strip()):
        return f"{language}: command must be one executable, absolute or on PATH, with no arguments"
    command = command.strip()
    if not os.path.isabs(command) and (os.sep in command or "/" in command):
        return f"{language}: command must be absolute or a bare name on PATH"
    resolved = command if os.path.isabs(command) else shutil.which(command, path=search)
    if not resolved or not os.path.isfile(resolved) or not os.access(resolved, os.X_OK):
        return f"{language}: {command} is not an installed executable"
    if _executable_name(resolved) not in known["servers"]:
        return f"{language}: {_executable_name(resolved)} is not an allowed server ({', '.join(known['servers'])})"
    if deny:
        allowed, reason = command_policy.check_command(shlex.join([resolved, *ARGS]), "deny", deny=deny)
        if not allowed:
            return f"{language}: refused by {command_policy.LOCAL_DENY_ENV}: {reason}"
    spec: Dict[str, Any] = {"language": language, "command": resolved, "name": _executable_name(resolved)}
    if spec["name"] == "typescript-language-server":
        tsserver = entry.get("tsserver_path") if isinstance(entry, dict) else None
        if not isinstance(tsserver, str) or not os.path.isabs(tsserver) or not os.path.exists(tsserver):
            return f"{language}: typescript-language-server needs tsserver_path, an installed TypeScript outside the project"
        spec["tsserver_path"] = tsserver
    return spec


def enabled() -> bool:
    """Whether at least one language server is configured and usable (the ``lsp`` feature)."""
    return bool(settings()["servers"])


def report_at_start() -> None:
    """Log what the daemon will serve: each usable server, a warning when one
    runs on the host unconfined (the weaker opt-in), and each problem."""
    config = settings()
    for language, spec in sorted(config["servers"].items()):
        logger.info("Language server for %s: %s (confine %s).", language, spec["command"], config["confine"])
    if config["servers"] and config["confine"] == "none":
        logger.warning("Language servers run on the host with your privileges; set %s=bwrap to confine them (Linux).", CONFINE_ENV)
    for problem in config["problems"]:
        logger.warning("Language server not used: %s", problem)


def server_for(config: Dict[str, Any], relative: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """The configured server for a file and its language id, by its extension."""
    suffix = Path(relative).suffix.lower()
    for language, spec in config["servers"].items():
        language_id = LANGUAGES[language]["extensions"].get(suffix)
        if language_id:
            return spec, language_id
    return None, None


def _inside(root: Path, path: str) -> bool:
    try:
        Path(os.path.realpath(path)).relative_to(root)
    except ValueError:
        return False
    return True


def _environment(root: Path, confine: str) -> Dict[str, str]:
    env = {name: os.environ[name] for name in SAFE_ENV if name in os.environ}
    env["PATH"] = os.pathsep.join(p for p in _search_path().split(os.pathsep) if not _inside(root, p))
    if confine == "bwrap":
        env["HOME"] = "/tmp"
    return env


class Instance:
    """One server process for one project folder: started, asked, stopped."""

    def __init__(self, spec: Dict[str, Any], root: Path, confine: str):
        self.spec, self.root, self.confine = spec, root, confine
        for path in (spec["command"], spec.get("tsserver_path")):
            if path and _inside(root, path):
                raise Unavailable("refused", "the language server or its TypeScript lies inside the project")
        argv = [spec["command"], *ARGS]
        if confine == "bwrap":
            argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                    "--unshare-all", "--die-with-parent", "--chdir", str(root), "--", *argv]
        kwargs: Dict[str, Any] = {"start_new_session": True} if os.name != "nt" else {
            "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
        try:
            self.process = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=str(root), env=_environment(root, confine), **kwargs)
        except OSError as exc:
            raise Unavailable("unavailable", f"could not start {spec['name']}: {exc.strerror or exc}") from None
        logger.info("Started %s (pid %s, confine %s) for %s.", spec["name"], self.process.pid, confine, root)
        self.lock = threading.Lock()  # One query at a time.
        self._write = threading.Lock()
        self._ids = itertools.count(1)
        self._pending: Dict[int, List[Any]] = {}
        self.dead = False
        self.failure: Optional[str] = None
        self.caps: Optional[Dict[str, Any]] = None
        self.last_used = time.monotonic()
        threading.Thread(target=self._read, name=f"lsp-{spec['language']}", daemon=True).start()

    def _send(self, message: Dict[str, Any]) -> None:
        message["jsonrpc"] = "2.0"
        try:
            with self._write:
                self.process.stdin.write(lsp_wire.encode(message))
                self.process.stdin.flush()
        except (OSError, ValueError):
            self._fail("the language server closed its input")
            raise Unavailable("unavailable", self.failure or "the language server stopped") from None

    def _fail(self, reason: str) -> None:
        if not self.dead:
            self.dead, self.failure = True, reason
        for waiter in list(self._pending.values()):
            waiter[0].set()

    def _read(self) -> None:
        decoder = lsp_wire.Decoder()
        stream = self.process.stdout
        try:
            while True:
                chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    break
                for message in decoder.push(chunk):
                    self._dispatch(message)
        except lsp_wire.LspError as exc:
            self._fail(exc.message)
            self.stop(graceful=False)
        except (OSError, ValueError):
            pass
        self._fail("the language server exited")

    def _dispatch(self, message: Any) -> None:
        if not isinstance(message, dict):
            return
        if "method" in message and "id" in message:
            self._answer(message["id"], message["method"], message.get("params"))
        elif "id" in message and "method" not in message:
            waiter = self._pending.get(message["id"]) if isinstance(message["id"], int) else None
            if waiter is not None:
                waiter[1] = message
                waiter[0].set()

    def _answer(self, request_id: Any, method: Any, params: Any) -> None:
        """The server's own requests: configuration and bookkeeping answered
        empty, every edit or other request refused."""
        reply: Dict[str, Any] = {"id": request_id}
        if method == "workspace/configuration":
            items = params.get("items") if isinstance(params, dict) else None
            reply["result"] = [None] * min(len(items) if isinstance(items, list) else 0, MAX_CONFIG_ITEMS)
        elif method == "workspace/workspaceFolders":
            reply["result"] = [{"uri": self.root.as_uri(), "name": "workspace"}]
        elif method in _NOOP_REQUESTS:
            reply["result"] = None
        elif method == "workspace/applyEdit":
            reply["error"] = {"code": -32803, "message": "this client is read-only"}
        else:
            reply["error"] = {"code": -32601, "message": "not supported by this client"}
        try:
            self._send(reply)
        except Unavailable:
            pass

    def request(self, method: str, params: Any, timeout: float) -> Any:
        if self.dead:
            raise Unavailable("unavailable", self.failure or "the language server stopped")
        request_id = next(self._ids)
        waiter: List[Any] = [threading.Event(), None]
        self._pending[request_id] = waiter
        try:
            self._send({"id": request_id, "method": method, "params": params})
            if not waiter[0].wait(timeout):
                self._send({"method": "$/cancelRequest", "params": {"id": request_id}})
                if not waiter[0].wait(CANCEL_GRACE_SECONDS):
                    self.stop(graceful=False)
                    raise Unavailable("timeout", f"{method} took longer than {timeout:g} s")
        finally:
            self._pending.pop(request_id, None)
        answer = waiter[1]
        if answer is None:
            raise Unavailable("unavailable", self.failure or "the language server stopped")
        if isinstance(answer.get("error"), dict):
            raise Unavailable("server_error", str(answer["error"].get("message") or "an error")[:200])
        return answer.get("result")

    def notify(self, method: str, params: Any) -> None:
        self._send({"method": method, "params": params})

    def start(self, timeout: float) -> Dict[str, Any]:
        """The ``initialize`` handshake, once; the server's capabilities."""
        if self.caps is None:
            initialization: Dict[str, Any] = {}
            if self.spec.get("tsserver_path"):
                initialization = {"tsserver": {"path": self.spec["tsserver_path"]},
                                  "disableAutomaticTypingAcquisition": True}
            try:
                result = self.request("initialize", {
                    "processId": None if self.confine == "bwrap" else os.getpid(),
                    "rootUri": self.root.as_uri(),
                    "workspaceFolders": [{"uri": self.root.as_uri(), "name": "workspace"}],
                    "capabilities": CLIENT_CAPABILITIES,
                    "initializationOptions": initialization,
                }, timeout)
                self.caps = lsp_wire.capabilities(result)
            except lsp_wire.LspError as exc:
                self.stop(graceful=False)
                raise Unavailable("error", exc.message) from None
            except Unavailable:
                self.stop(graceful=False)
                raise
            self.notify("initialized", {})
        return self.caps

    def query(self, kind: str, uri: str, language_id: str, text: str, position: Dict[str, int], timeout: float) -> Any:
        """One transient open, the request, the close. The caller holds ``lock``."""
        caps = self.start(_bound("start_seconds"))
        if not lsp_wire.supports(caps, kind):
            raise Unavailable("unsupported", f"{self.spec['name']} does not answer {kind}")
        if not lsp_wire.transient_open(caps):
            raise Unavailable("unsupported", f"{self.spec['name']} does not accept didOpen and didClose")
        self.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": language_id, "version": 1, "text": text}})
        try:
            params: Dict[str, Any] = {"textDocument": {"uri": uri}, "position": position}
            if kind == "references":
                params["context"] = {"includeDeclaration": True}
            return self.request(lsp_wire.METHODS[kind], params, timeout)
        finally:
            if not self.dead:
                try:
                    self.notify("textDocument/didClose", {"textDocument": {"uri": uri}})
                except Unavailable:
                    pass
            self.last_used = time.monotonic()

    def stop(self, graceful: bool = True) -> None:
        """``shutdown`` and ``exit`` within a bound (when the server still
        answers), then the process tree killed."""
        if graceful and not self.dead and self.caps is not None and self.process.poll() is None:
            try:
                self.request("shutdown", None, SHUTDOWN_SECONDS)
                self.notify("exit", None)
                self.process.wait(SHUTDOWN_SECONDS)
            except (Unavailable, subprocess.TimeoutExpired):
                pass
        self.dead = True
        if self.process.poll() is None:
            logger.info("Stopping %s (pid %s).", self.spec["name"], self.process.pid)
            import sandbox  # kill_tree: the process group (POSIX) or tree (Windows).

            sandbox.kill_tree(self.process)
            try:
                self.process.wait(SHUTDOWN_SECONDS)
            except subprocess.TimeoutExpired:
                pass
        self._fail("the language server was stopped")


_POOL: Dict[Tuple[str, str], Instance] = {}
_POOL_LOCK = threading.Lock()
_REAPER: Dict[str, Any] = {"thread": None}


def _reap(now: float) -> List[Instance]:
    """Remove the dead and the idle from the pool (caller holds the lock); the idle to stop."""
    idle = _bound("idle_seconds")
    out = []
    for key, inst in list(_POOL.items()):
        if inst.dead or (now - inst.last_used > idle and not inst.lock.locked()):
            del _POOL[key]
            out.append(inst)
    return out


def _reaper() -> None:
    while True:
        time.sleep(min(30.0, _bound("idle_seconds") / 4))
        with _POOL_LOCK:
            stale = _reap(time.monotonic())
        for inst in stale:
            inst.stop()


def instance(spec: Dict[str, Any], root: Path, confine: str) -> Instance:
    """The running server for (language, project), started when needed, within
    ``FABRIQUE_LSP_MAX_SERVERS``."""
    key = (spec["language"], str(root))
    stale: List[Instance] = []
    try:
        with _POOL_LOCK:
            stale = _reap(time.monotonic())
            found = _POOL.get(key)
            if found is not None and found.spec["command"] == spec["command"]:
                found.last_used = time.monotonic()
                return found
            if found is not None:
                stale.append(_POOL.pop(key))
            if len(_POOL) >= _bound("max_servers"):
                idle = [(i.last_used, k) for k, i in _POOL.items() if not i.lock.locked()]
                if not idle:
                    raise Unavailable("busy", "every language server the daemon may run is busy")
                stale.append(_POOL.pop(min(idle)[1]))
            started = Instance(spec, root, confine)
            _POOL[key] = started
            if _REAPER["thread"] is None:
                _REAPER["thread"] = threading.Thread(target=_reaper, name="lsp-reaper", daemon=True)
                _REAPER["thread"].start()
            return started
    finally:
        for inst in stale:
            inst.stop()


def stop_all() -> None:
    """Every server stopped (the daemon's exit, and tests)."""
    with _POOL_LOCK:
        running = list(_POOL.values())
        _POOL.clear()
    for inst in running:
        inst.stop()


atexit.register(stop_all)
