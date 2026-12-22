"""Faults planted in a delivery's code (issue #981): what the daemon breaks
(``vscode-daemon/planted_faults.py``), that the project on disk is never
changed, and what the loop asks for (``loop/delivery_faults``). The runs in
bubblewrap are real and skipped where it does not work. The Verifier's reading
of the reply is in ``test_acceptance_plan.py``.
"""

import asyncio
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

DAEMON = Path(__file__).resolve().parents[2] / "vscode-daemon"
if str(DAEMON) not in sys.path:
    sys.path.insert(0, str(DAEMON))

import planted_faults
import sandbox
from config import settings
from services.loop import delivery_faults
from services.workspace import daemon_liveness, delivery_commands

CART = """def total(items, code=None):
    s = sum(items)
    if code == "TEN" and s > 10:
        return s - 10
    return s
"""
GOOD = """import unittest
from shop.cart import total


class Cart(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([20], "TEN"), 10)
        self.assertEqual(total([20]), 20)
        self.assertEqual(total([10], "TEN"), 10)
"""
EMPTY = GOOD.split("        self.assert")[0] + "        total([20], 'TEN')\n"


def _bwrap_works() -> bool:
    path = shutil.which("bwrap")
    if not path or not Path("/usr/bin/python3").exists():
        return False
    probe = [path, "--ro-bind", "/", "/", "--unshare-all", "true"]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


real_sandbox = pytest.mark.skipif(not _bwrap_works(), reason="bubblewrap cannot run")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _resolve(root, relative):
    base = Path(root).resolve()
    target = (base / relative).resolve()
    return target if target.is_relative_to(base) else None


@pytest.fixture
def project(tmp_path):
    for folder in ("shop", "tests"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "__init__.py").write_text("")
    (tmp_path / "shop/cart.py").write_text(CART)
    (tmp_path / "tests/test_cart.py").write_text(GOOD)
    return tmp_path


def _request(project, **extra):
    return {
        "workspace_root": str(project),
        "command": "/usr/bin/python3 -m unittest discover -s tests -t .",
        "sandbox": {"mode": "bwrap"},
        "files": [{"path": "shop/cart.py", "sha256": _sha(CART), "lines": [[1, 5]]}],
        **extra,
    }


def _tree(root):
    return {p: p.read_bytes() for p in Path(root).rglob("*") if p.is_file()}


# --- what is broken ----------------------------------------------------------


def test_one_token_changes_at_a_time_and_only_on_the_lines_named():
    faults = planted_faults.faults_of(CART, [(3, 4)])
    changes = [(f["line"], f["before"], f["after"]) for f in faults]
    assert changes == [
        (3, "==", "!="),
        (3, "and", "or"),
        (3, ">", ">="),
        (3, "10", "11"),
        (4, "-", "+"),
        (4, "10", "11"),
    ]
    for fault in faults:
        before, after = CART.splitlines(), fault["text"].splitlines()
        assert [
            n for n, (a, b) in enumerate(zip(before, after, strict=True), 1) if a != b
        ] == [fault["line"]]


def test_a_star_or_a_sign_that_is_no_operation_is_left_alone():
    text = "from os import *\ndef f(a, *b, **c):\n    return g(-1, *b, x=a)\n"
    assert [f["before"] for f in planted_faults.faults_of(text, [(1, 9)])] == ["1"]
    assert planted_faults.faults_of("def broken(:\n", [(1, 1)]) == []
    assert planted_faults.faults_of("x = 'open\n", [(1, 1)]) == []


def test_the_faults_chosen_are_spread_and_always_the_same():
    found = [{"line": n} for n in range(100)]
    chosen = [f["line"] for f in planted_faults.spread(found, 4)]
    assert chosen == [12, 37, 62, 87]
    assert planted_faults.spread(found[:3], 4) == found[:3]


# --- the runs ----------------------------------------------------------------


@real_sandbox
def test_good_tests_notice_the_faults_and_the_project_is_untouched(project):
    before = _tree(project)
    reply = planted_faults.plant(_request(project), _resolve)
    ends = [(f["line"], f["after"], f["exit_code"]) for f in reply["faults"]]
    # ``> 11`` changes nothing these tests can see: a share below 1 is normal.
    assert ends == [
        (3, "!=", 1), (3, "or", 1), (3, ">=", 1), (3, "11", 0), (4, "+", 1), (4, "11", 1),
    ]  # fmt: skip
    assert reply["control"] == {"exit_code": 0}
    assert (reply["possible"], reply["not_run"], reply["skipped"]) == (6, 0, [])
    assert reply["sandbox"]["mode"] == "bwrap"
    assert _tree(project) == before


@real_sandbox
def test_a_test_that_asserts_nothing_notices_none(project):
    (project / "tests/test_cart.py").write_text(EMPTY)
    reply = planted_faults.plant(_request(project, max_faults=3), _resolve)
    assert [f["exit_code"] for f in reply["faults"]] == [0, 0, 0]


@real_sandbox
def test_nothing_is_planted_when_the_tests_fail_on_their_own(project):
    (project / "tests/test_cart.py").write_text(GOOD.replace("20]), 20", "20]), 21"))
    reply = planted_faults.plant(_request(project), _resolve)
    assert (reply["control"], reply["faults"]) == ({"exit_code": 1}, [])


def test_the_host_is_refused_and_so_is_a_command_the_policy_denies(
    project, monkeypatch
):
    def never(*_args, **_kwargs):
        raise AssertionError("nothing may run")

    monkeypatch.setattr(sandbox, "run_sandboxed", never)
    monkeypatch.delenv("FABRIQUE_SANDBOX_REQUIRED", raising=False)
    host = planted_faults.plant(_request(project, sandbox={"mode": "host"}), _resolve)
    assert "never on the host" in host["error"]
    monkeypatch.setenv("FABRIQUE_COMMAND_DENY", "/usr/bin/python3")
    denied = planted_faults.plant(_request(project), _resolve)
    assert "FABRIQUE_COMMAND_DENY" in denied["error"]


def test_only_the_delivered_python_is_broken(project, monkeypatch):
    monkeypatch.setattr(sandbox, "run_sandboxed", lambda *a, **k: 1 / 0)
    (project / "notes.md").write_text("1 < 2")
    files = [
        {"path": "shop/cart.py", "sha256": _sha("other"), "lines": [[1, 5]]},
        {"path": "notes.md", "sha256": _sha("1 < 2"), "lines": [[1, 1]]},
        {"path": "../outside.py", "sha256": _sha(""), "lines": [[1, 1]]},
    ]
    reply = planted_faults.plant(_request(project, files=files), _resolve)
    assert reply["faults"] == []
    assert [s["reason"] for s in reply["skipped"]] == [
        "not the delivered content",
        "not Python",
        "not a file of the project",
    ]


def test_the_time_is_bounded_and_what_did_not_run_is_counted(project, monkeypatch):
    now = [0.0]

    def slow(_command, _cwd, _box, _seconds, over=()):
        now[0] += 40.0
        return {"exit_code": 1 if over else 0, "sandbox": {"mode": "bwrap"}}

    monkeypatch.setattr(planted_faults.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(sandbox, "run_sandboxed", slow)
    reply = planted_faults.plant(_request(project, total_seconds=130), _resolve)
    assert (len(reply["faults"]), reply["not_run"]) == (2, 4)


def test_a_fault_is_mounted_read_only_in_a_container():
    seen = {}

    def bounded(argv, *_args, **_kwargs):
        seen["argv"] = argv
        raise RuntimeError("enough")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sandbox, "container_runtime", lambda: "docker")
        patch.setattr(sandbox.sandbox_image, "pinned", lambda _r, box: (box, None))
        patch.setattr(sandbox, "run_bounded", bounded)
        with pytest.raises(RuntimeError, match="enough"):
            sandbox.run_sandboxed(
                "true",
                ".",
                {"mode": "container"},
                5,
                over=[("/t/f.py", "/workspace/a.py")],
            )
    argv = seen["argv"]
    assert argv[argv.index("/t/f.py:/workspace/a.py:ro") - 1] == "-v"


# --- what the loop asks for --------------------------------------------------

DIFF = "@@ -1,2 +1,3 @@\n a\n+b\n+c\n-d\n@@ -9 +10,2 @@\n e\n+f\n"


def test_the_lines_are_the_ones_the_daemon_saw_written():
    assert delivery_faults.written_lines(DIFF) == [[2, 3], [11, 11]]


@pytest.mark.parametrize(
    ("command", "narrowed"),
    [
        ("python -m pytest -v", 'python -m pytest -v -x -k "req_1_1 or req_1_2"'),
        ("poetry run pytest", 'poetry run pytest -x -k "req_1_1 or req_1_2"'),
        ("npm test", None),
        ("pytest && ./check.sh", None),
    ],
)
def test_only_a_plain_pytest_run_is_narrowed_to_the_criteria(command, narrowed):
    assert delivery_faults.command_for(command, ["REQ-1.1", "REQ-1.2"]) == narrowed


def _write(path):
    return {"path": path, "status": "written", "sha256": "a" * 64, "diff": DIFF}


def _context(result="pass", kind=None, command="python -m pytest -v"):
    evidence = {
        "workspace_root": "/p",
        "acceptance": {"tested": ["REQ-1.1"], "kind": kind},
        "test_run": {"command": command, "criteria": {"REQ-1.1": result}},
        "workspace_writes": [
            _write(p) for p in ("shop/a.py", "tests/test_a.py", "x.md")
        ],
    }
    return SimpleNamespace(evidence=evidence, nats=object(), sprint={}, engine=None)


@pytest.fixture
def daemon(monkeypatch):
    asked = []

    async def request(_nats, subject, payload, _timeout):
        asked.append((subject, payload))
        return {"possible": 0, "faults": [], "not_run": 0, "skipped": []}

    async def box(_ctx):
        return {"mode": "container"}, None

    monkeypatch.setattr(settings, "DELIVERY_PLANTED_FAULTS", 5)
    monkeypatch.setattr(daemon_liveness, "announces", lambda *_a: True)
    monkeypatch.setattr(delivery_commands.folder_commands, "sandbox_box", box)
    monkeypatch.setattr(delivery_commands.workspace_daemon, "daemon_request", request)
    return asked


def test_the_daemon_is_asked_about_the_code_and_never_the_tests(daemon):
    ctx = _context()
    asyncio.run(delivery_faults.run(ctx))
    [(subject, payload)] = daemon
    assert subject == "workspace.faults"
    assert payload["max_faults"] == 5
    assert [f["path"] for f in payload["files"]] == ["shop/a.py"]
    assert ctx.evidence["planted_faults"]["criteria"] == ["REQ-1.1"]


@pytest.mark.parametrize(
    "ctx", [_context("fail"), _context(kind="acceptance_tests")], ids=["unmet", "QA"]
)
def test_nothing_is_asked_before_the_criteria_pass(daemon, ctx):
    asyncio.run(delivery_faults.run(ctx))
    assert daemon == [] and "planted_faults" not in ctx.evidence


def test_it_is_off_by_default_and_says_why_nothing_was_measured(daemon, monkeypatch):
    ctx = _context(command="npm test")
    asyncio.run(delivery_faults.run(ctx))
    assert "single pytest" in ctx.evidence["planted_faults"]["reason"]
    monkeypatch.setattr(daemon_liveness, "announces", lambda *_a: None)
    old = _context()
    asyncio.run(delivery_faults.run(old))
    assert "does not announce" in old.evidence["planted_faults"]["reason"]
    assert daemon == []

    assert type(settings).model_fields["DELIVERY_PLANTED_FAULTS"].default == 0
    monkeypatch.setattr(settings, "DELIVERY_PLANTED_FAULTS", 0)
    off = _context()
    asyncio.run(delivery_faults.run(off))
    assert "planted_faults" not in off.evidence
