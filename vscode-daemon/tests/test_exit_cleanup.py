"""When the daemon stops, nothing it started keeps running, and it stops
promptly (issue #927): containers and runtime clients on every way out, the
drain, and what a request cut short is told.

No container runtime here: ``runtime`` is a stand-in whose "container" is a
detached process that outlives its client, as a real one does."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import app_run
import daemon_stop
import exit_cleanup
import host_process
import pytest
import sandbox
import stack_image
from mini_broker import MiniBroker
from test_host_process import _alive, _gone

PY = sys.executable
DAEMON_DIR = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX signals and process groups")

RUNTIME = """#!{py}
import os, subprocess, sys, time
state, args = {state!r}, sys.argv[1:]
with open(os.path.join(state, "calls"), "a") as log:
    log.write(" ".join(args[:3]) + "\\n")
def pid_of(name):
    return os.path.join(state, name)
if args[0] == "run":
    name = args[args.index("--name") + 1]
    kept = subprocess.Popen(["sleep", "300"], start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if "--cidfile" in args:
        with open(args[args.index("--cidfile") + 1], "w") as cid:
            cid.write(name)
    with open(pid_of(name) + ".tmp", "w") as out:
        out.write(str(kept.pid))
    os.rename(pid_of(name) + ".tmp", pid_of(name) + ".pid")
    if "-d" not in args:
        time.sleep(300)
elif args[:2] == ["rm", "-f"]:
    try:
        os.kill(int(open(pid_of(args[2]) + ".pid").read()), 9)
    except (OSError, ValueError):
        sys.exit(1)
elif args[0] == "inspect":
    print("true 0")
elif args[0] == "exec":
    sys.exit(1)
elif args[0] == "build":
    subprocess.Popen(["sleep", "300"])
    open(pid_of("building"), "w").close()
    time.sleep(300)
elif args[:2] == ["image", "inspect"]:
    sys.exit(1)
"""


@pytest.fixture(autouse=True)
def _tracking():
    def reset():
        exit_cleanup._live.clear()
        exit_cleanup._containers.clear()
        exit_cleanup._closing = False
        exit_cleanup._removed.clear()

    reset()
    yield
    exit_cleanup.kill_all()
    reset()


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    """The stand-in's folder; every container still alive is killed after."""
    state = tmp_path / "runtime"
    state.mkdir()
    program = state / "docker"
    program.write_text(RUNTIME.format(py=PY, state=str(state)))
    program.chmod(0o755)
    monkeypatch.setenv("FABRIQUE_SANDBOX_RUNTIME", str(program))
    yield state
    for file in state.glob("*.pid"):
        try:
            os.kill(int(file.read_text()), signal.SIGKILL)
        except ProcessLookupError:
            pass


def _until(ready, what: str, seconds: float = 15):
    deadline = time.monotonic() + seconds
    while True:
        found = ready()
        if found:
            return found
        assert time.monotonic() < deadline, what
        time.sleep(0.05)


def _container(state: Path) -> int:
    return int(_until(lambda: list(state.glob("*.pid")), "no container started")[0].read_text())


def _daemon(body: str, ending: str = "while True: time.sleep(0.1)") -> subprocess.Popen:
    """A process with the daemon's exit handlers running *body* in a worker thread."""
    script = textwrap.dedent("""
        import sys, threading, time
        sys.path.insert(0, {folder!r})
        import app_run, host_process, program_run, sandbox
        host_process.install_exit_handlers()
        def work():
            try:
                print("result", {body}, flush=True)
            except Exception as exc:
                print(type(exc).__name__, exc, flush=True)
        threading.Thread(target=work).start()
        {ending}
    """).format(folder=str(DAEMON_DIR), body=body, ending=ending)
    return subprocess.Popen([PY, "-c", script], stdout=subprocess.PIPE, text=True)


def _sandboxed(folder: Path, mode: str) -> str:
    return f"sandbox.run_sandboxed('sleep 300', {str(folder)!r}, {{'mode': {mode!r}}}, 200)"


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT", "SIGHUP"])
def test_a_signal_removes_the_container_of_a_run_in_flight(tmp_path, runtime, name):
    daemon = _daemon(_sandboxed(tmp_path, "container"))
    try:
        container = _container(runtime)
        assert _alive(container)
        began = time.monotonic()
        daemon.send_signal(getattr(signal, name))
        out, _ = daemon.communicate(timeout=20)
        assert time.monotonic() - began < 10
        assert _gone(container)
        # Never the killed client's exit code as if it were the command's.
        assert "Stopping" in out and "result" not in out
    finally:
        daemon.kill()


def test_a_normal_exit_removes_the_container_too(tmp_path, runtime):
    """``daemon.main`` ends without a signal: ``Stop.finish`` calls ``kill_all``."""
    ending = "\n".join((
        "import glob", f"while not glob.glob({str(runtime)!r} + '/*.pid'): time.sleep(0.05)", "host_process.kill_all()",
    ))
    daemon = _daemon(_sandboxed(tmp_path, "container"), ending)
    try:
        out, _ = daemon.communicate(timeout=20)
        assert daemon.returncode == 0 and "Stopping" in out
        assert _gone(_container(runtime))
    finally:
        daemon.kill()


def test_a_signal_removes_the_application_check_s_container(tmp_path, runtime):
    request = {"workspace_root": str(tmp_path), "start_command": "serve", "port": 65001,
               "ready_timeout_seconds": 200, "sandbox": {"mode": "container"}}
    daemon = _daemon(f"app_run.check_application({request!r})")
    try:
        container = _container(runtime)
        daemon.send_signal(signal.SIGTERM)
        out, _ = daemon.communicate(timeout=20)
        assert _gone(container)
        assert "the daemon is stopping" in out and "'listening'" not in out
    finally:
        daemon.kill()


def test_a_signal_ends_a_bubblewrap_run(tmp_path):
    """For real: bubblewrap itself, where this machine lets it make namespaces."""
    bwrap = shutil.which("bwrap")
    if not bwrap or subprocess.run(
        [bwrap, "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True, check=False,
    ).returncode:
        pytest.skip("bubblewrap cannot run here")
    work = tmp_path / "work"
    work.mkdir()
    # A length no other process has, to find it from outside its PID namespace.
    seconds = str(300 + time.time_ns() % 10**6 / 10**6)
    daemon = _daemon(f"sandbox.run_sandboxed('sleep {seconds} & sleep {seconds}', {str(work)!r}, {{'mode': 'bwrap'}}, 200)")

    def sleepers() -> list[int]:
        found = []
        for entry in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                if entry.read_bytes().split(b"\0")[:2] == [b"sleep", seconds.encode()]:
                    found.append(int(entry.parent.name))
            except OSError:
                continue
        return found

    try:
        inside = _until(lambda: len(sleepers()) == 2 and sleepers(), "the run never started")
        daemon.send_signal(signal.SIGTERM)
        out, _ = daemon.communicate(timeout=20)
        assert all(_gone(pid) for pid in inside)
        assert "Stopping" in out
    finally:
        daemon.kill()


def test_a_stopping_daemon_ends_an_image_build_with_what_it_started(tmp_path, runtime):
    import threading

    replies = []
    worker = threading.Thread(target=lambda: replies.append(stack_image.ensure(str(runtime / "docker"), str(tmp_path))))
    worker.start()
    _until((runtime / "building").exists, "the build never started")
    assert exit_cleanup.kill_all() == 1
    worker.join(timeout=10)  # Not held by the pipe the build's child inherited.
    assert not worker.is_alive()
    assert replies[0]["image"] is None and "stopping" in replies[0]["error"]


def test_a_finished_run_leaves_nothing_registered_and_a_stopping_daemon_starts_nothing(tmp_path, runtime):
    assert sandbox.run_bounded([PY, "-c", "print(1)"], 30)["exit_code"] == 0
    assert host_process.run([PY, "-c", "print(1)"], 30)["exit_code"] == 0
    launch = sandbox.ContainerLaunch(str(runtime / "docker"), "fabrique-run-x")
    assert exit_cleanup._containers == {"fabrique-run-x": str(runtime / "docker")}
    launch.close()
    assert (exit_cleanup._live, exit_cleanup._containers) == ({}, {})

    assert exit_cleanup.kill_all() == 0
    with pytest.raises(sandbox.SandboxUnavailable, match="stopping"):
        sandbox.run_bounded([PY, "-c", "print(1)"], 30)
    with pytest.raises(sandbox.SandboxUnavailable, match="stopping"):
        sandbox.ContainerLaunch(str(runtime / "docker"), "fabrique-run-y")


def test_a_runtime_that_does_not_answer_does_not_hold_the_exit(tmp_path, monkeypatch):
    stuck = tmp_path / "docker"
    stuck.write_text("#!/bin/sh\nexec sleep 300\n")
    stuck.chmod(0o755)
    monkeypatch.setattr(exit_cleanup, "REMOVE_SECONDS", 0.3)
    exit_cleanup.container(str(stuck), "a")
    exit_cleanup.container(str(stuck), "b")
    began = time.monotonic()
    assert exit_cleanup.kill_all() == 2
    assert time.monotonic() - began < 5


def test_a_run_goes_on_only_once_its_container_is_removed(tmp_path):
    """The checks after a sandboxed run never race the container they follow."""
    import threading

    slow = tmp_path / "docker"
    slow.write_text(f"#!/bin/sh\nsleep 0.5\ntouch {tmp_path}/removed\n")
    slow.chmod(0o755)
    exit_cleanup.container(str(slow), "a")
    stopping = threading.Thread(target=exit_cleanup.kill_all)
    stopping.start()
    _until(lambda: not exit_cleanup._containers, "never taken")
    assert exit_cleanup.release("a") is False
    assert (tmp_path / "removed").exists()
    stopping.join()


def test_the_application_check_reports_no_exit_code_when_the_daemon_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(app_run, "port_in_use", lambda port: exit_cleanup.kill_all() < 0)
    result = app_run.check_application({"workspace_root": str(tmp_path), "start_command": "sleep 300", "port": 65002})
    assert "stopping" in result["error"] and "exit_code" not in result


# --- the bus -----------------------------------------------------------------


@pytest.fixture
def running(tmp_path):
    """The real ``daemon.py``, consuming queued deliveries from the mini broker."""
    broker = MiniBroker()
    work = tmp_path / "work"
    work.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NATS_", "FABRIQUE_"))}
    env.update(NATS_URL=broker.url, HOME=str(tmp_path), WORKSPACE_ROOT=str(work),
               FABRIQUE_PROJECT_ROOTS=str(work), FABRIQUE_SANDBOX_REQUIRED="host")
    log = (tmp_path / "log").open("w+")
    daemon = subprocess.Popen([PY, str(DAEMON_DIR / "daemon.py")], env=env, stdout=log, stderr=log)
    try:
        _until(lambda: broker.fetches >= 2, "the daemon never fetched", 30)
        yield broker, daemon, work, tmp_path / "log"
    finally:
        daemon.kill()
        daemon.wait()
        broker.close()
        log.close()


def _stopped(daemon: subprocess.Popen, signum: int) -> float:
    began = time.monotonic()
    daemon.send_signal(signum)
    daemon.wait(timeout=25)  # nats-py's own drain gives up after 30.
    return time.monotonic() - began


def test_an_idle_daemon_leaves_the_bus_at_once(running):
    _, daemon, _, log = running
    assert _stopped(daemon, signal.SIGTERM) < 10
    assert daemon.returncode == 128 + signal.SIGTERM
    assert "Left NATS" in log.read_text() and "draining connection timed out" not in log.read_text()


def test_a_run_in_flight_is_ended_and_its_request_answered(running):
    broker, daemon, work, _ = running
    broker.request("workspace.execute", {"command": "echo $$ > pid; sleep 300", "workspace_root": str(work),
                                         "sandbox": {"mode": "host"}})
    pid = int(_until(lambda: (work / "pid").exists() and (work / "pid").read_text().strip(), "the run never started"))
    assert _stopped(daemon, signal.SIGTERM) < 10
    assert _gone(pid)
    replies = [json.loads(body) for subject, body in list(broker.published.queue) if subject == "test.reply"]
    assert len(replies) == 1
    assert "stopping" in replies[0]["error"] and "exit_code" not in replies[0]


class _Bus:
    """A connection whose drain takes *seconds*, as with a request in flight."""

    is_connected, is_closed = True, False

    def __init__(self, log: list, seconds: float = 0.0) -> None:
        self.log, self.seconds = log, seconds

    async def drain(self) -> None:
        self.log.append("draining")
        await asyncio.sleep(self.seconds)
        self.is_closed = True

    async def close(self) -> None:
        self.log.append("closed")
        self.is_closed = True


def _finish(bus: _Bus, delivery: float) -> None:
    """``Stop.finish`` with a queued delivery that needs *delivery* more seconds."""
    async def consume(stop, held):
        async with stop.delivering:
            held.set()
            await asyncio.sleep(delivery)
            bus.log.append("reported")
        await asyncio.sleep(300)

    async def run() -> None:
        stop, held = daemon_stop.Stop(), asyncio.Event()
        consumer, heartbeat = asyncio.ensure_future(consume(stop, held)), asyncio.ensure_future(asyncio.sleep(300))
        await held.wait()
        await stop.finish(bus, consumer, heartbeat)
        assert consumer.done() and heartbeat.done()

    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    try:
        asyncio.run(run())
    finally:
        for signum, handler in before.items():
            signal.signal(signum, handler)


def test_a_queued_delivery_being_written_reports_before_the_bus_is_left():
    bus = _Bus([])
    _finish(bus, delivery=0.3)
    assert bus.log == ["reported", "draining"]


def test_what_never_ends_does_not_hold_the_exit(monkeypatch):
    monkeypatch.setattr(daemon_stop, "STOP_SECONDS", 0.3)
    bus = _Bus([], seconds=300)
    began = time.monotonic()
    _finish(bus, delivery=300)
    assert bus.log == ["draining", "closed"] and time.monotonic() - began < 10


def test_a_task_that_drops_its_first_cancellation_is_cancelled_again():
    async def stubborn():
        try:
            await asyncio.sleep(300)
        except asyncio.CancelledError:
            await asyncio.sleep(300)

    async def run() -> bool:
        task = asyncio.ensure_future(stubborn())
        await asyncio.sleep(0)
        await daemon_stop._ended(task)
        return task.cancelled()

    assert asyncio.run(run())


def test_a_broker_that_went_away_does_not_hold_the_exit(running):
    broker, daemon, _, _ = running
    broker.close()
    assert _stopped(daemon, signal.SIGINT) < 10
    assert daemon.returncode == 0
