"""Host-mode commands (issue #900): a scrubbed environment, a process tree of
their own killed at the timeout and once the shell exits, and every live tree
killed when the daemon is told to stop."""

from __future__ import annotations

import os
import secrets
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import exit_cleanup
import host_process
import pytest
import shell_exec

PY = sys.executable
# Names and values built at run time: no credential-shaped literal in the source.
BUS_VAR = "NATS_" + "PASS" + "WORD"
SERVICE_NAME = "SERVICE_API_" + "KEY"


def _fake_value() -> str:
    return secrets.token_hex(8)
DAEMON_DIR = Path(__file__).resolve().parents[1]
posix_only = pytest.mark.skipif(os.name == "nt", reason="process groups and POSIX shell syntax")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():  # A zombie nobody reaped (PID 1 in a container) is dead.
        try:
            return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False
    return True


def _gone(pid: int, within: float = 5.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


@pytest.fixture(autouse=True)
def _tracking():
    """Each test starts with nothing tracked and the daemon not stopping."""
    exit_cleanup._live.clear()
    exit_cleanup._closing = False
    exit_cleanup._removed.clear()
    yield
    host_process.kill_all()
    exit_cleanup._closing = False
    exit_cleanup._removed.clear()


# --- the environment ---------------------------------------------------------


def _child_env(tmp_path) -> dict[str, str]:
    script = "import json, os; print(json.dumps(dict(os.environ)))"
    result = shell_exec.execute_shell_command(f'"{PY}" -c "{script}"', str(tmp_path))
    assert result["success"], result
    import json

    return json.loads(result["stdout"])


def test_the_daemon_s_credentials_never_reach_a_host_command(tmp_path, monkeypatch):
    monkeypatch.setenv("NATS_USER", "daemon")
    monkeypatch.setenv(BUS_VAR, _fake_value())
    monkeypatch.setenv("NATS_CREDS_FILE", "/home/x/daemon.creds")
    monkeypatch.setenv("FABRIQUE_SANDBOX_REQUIRED", "")
    monkeypatch.setenv("FORGE_POLICY_MAX", "publish")
    monkeypatch.setenv(SERVICE_NAME, _fake_value())
    monkeypatch.setenv("github_" + "token", _fake_value())
    monkeypatch.setenv("MIRROR_URL", f"https://someone:{_fake_value()}@mirror.example/simple")
    monkeypatch.setenv("PROJECT_MODE", "dev")
    monkeypatch.delenv(host_process.ALLOW_ENV, raising=False)

    env = _child_env(tmp_path)

    for name in ("NATS_USER", BUS_VAR, "NATS_CREDS_FILE", "FABRIQUE_SANDBOX_REQUIRED",
                 "FORGE_POLICY_MAX", SERVICE_NAME, "github_" + "token", "MIRROR_URL"):
        assert name not in env, name
    assert env["PROJECT_MODE"] == "dev"
    assert env["HOME"] and env["PATH"]


def test_the_allow_list_passes_a_project_s_variable_never_the_daemon_s(tmp_path, monkeypatch):
    value = _fake_value()
    monkeypatch.setenv(SERVICE_NAME, value)
    monkeypatch.setenv(BUS_VAR, _fake_value())
    monkeypatch.setenv(host_process.ALLOW_ENV, f"{SERVICE_NAME.lower()}, {BUS_VAR}")

    env = _child_env(tmp_path)

    assert env[SERVICE_NAME] == value
    assert BUS_VAR not in env
    assert host_process.ALLOW_ENV not in env


def test_the_application_check_s_environment_is_scrubbed_too(monkeypatch):
    monkeypatch.setenv(BUS_VAR, _fake_value())
    assert BUS_VAR not in shell_exec.build_command_env()


# --- the process tree --------------------------------------------------------


@posix_only
def test_a_command_that_backgrounds_a_process_returns_and_takes_it_along(tmp_path):
    pid_file = tmp_path / "pid"
    started = time.monotonic()

    result = shell_exec.execute_shell_command(
        f"sleep 60 & echo $! > {pid_file}; echo done", str(tmp_path), timeout=30,
    )

    assert result["success"] and result["stdout"].strip() == "done"
    assert "timed_out" not in result
    assert time.monotonic() - started < 15  # Not held until the timeout by the open pipe.
    assert _gone(int(pid_file.read_text()))


@posix_only
def test_a_timeout_kills_the_whole_tree(tmp_path):
    pid_file = tmp_path / "pid"

    result = shell_exec.execute_shell_command(
        f"echo before; sleep 60 & echo $! > {pid_file}; wait", str(tmp_path), timeout=1,
    )

    assert result["timed_out"] is True and result["success"] is False
    assert result["timeout_seconds"] == 1 and "exit_code" not in result
    assert result["stdout"].strip() == "before"
    assert _gone(int(pid_file.read_text()))
    assert exit_cleanup._live == {}


@posix_only
def test_a_stopping_daemon_kills_its_live_trees_and_starts_no_other(tmp_path):
    process, job = host_process.start(["sh", "-c", "sleep 60"], str(tmp_path), None)

    assert host_process.kill_all() == 1
    process.wait(timeout=5)
    with pytest.raises(OSError, match="stopping"):
        host_process.start(["true"], str(tmp_path), None)


@posix_only
def test_sigterm_kills_the_tree_of_a_run_in_flight(tmp_path):
    pid_file = tmp_path / "pid"
    script = textwrap.dedent(f"""
        import sys, threading, time
        sys.path.insert(0, {str(DAEMON_DIR)!r})
        import host_process
        host_process.install_exit_handlers()
        cmd = "sleep 60 & echo $! > {pid_file}; wait"
        threading.Thread(target=host_process.run, args=(["sh", "-c", cmd], 120), daemon=False).start()
        while True:
            time.sleep(0.1)
    """)
    daemon = subprocess.Popen([PY, "-c", script])
    try:
        deadline = time.monotonic() + 10
        while not (pid_file.exists() and pid_file.read_text().strip()):
            assert time.monotonic() < deadline, "the run never started"
            time.sleep(0.05)
        child = int(pid_file.read_text())
        daemon.send_signal(signal.SIGTERM)
        assert daemon.wait(timeout=10) == 128 + signal.SIGTERM
        assert _gone(child)
    finally:
        if daemon.poll() is None:
            daemon.kill()


def test_withheld_names_are_compared_upper_cased():
    allowed = host_process.allowed_names({host_process.ALLOW_ENV: "my_token,fabrique_x"})
    assert allowed == frozenset({"MY_TOKEN"})
    assert host_process.withheld("nats_password", "x", allowed)
    assert not host_process.withheld("My_Token", "x", allowed)
    assert host_process.withheld("Other_Secret", "x", allowed)
    assert not host_process.withheld("LANG", "C.UTF-8", allowed)


def test_git_s_configuration_in_the_environment_is_withheld_or_passed_whole(monkeypatch):
    environ = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
               "GIT_CONFIG_VALUE_0": "Authorization: " + _fake_value(), "LANG": "C"}
    assert host_process.scrubbed_env(environ) == {"LANG": "C"}
    passed = host_process.scrubbed_env({**environ, host_process.ALLOW_ENV: "GIT_CONFIG_COUNT"})
    assert set(passed) == {"GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "LANG"}
