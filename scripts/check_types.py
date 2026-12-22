#!/usr/bin/env python3
"""
A ratchet on the backend's type errors (issue #968).

CI ran ``mypy app ... || true``: a type error failed nothing. This check runs
a pinned mypy over ``backend/app``, counts its errors per file and error code,
and holds each count to ``scripts/type_error_baseline.json``: a listed count
may shrink but never grow, and a file or a code not listed may not start.
Counting by code, not by line, keeps an entry valid when code moves.
``--update`` lowers the counts and drops those that reached zero; it never
raises one. Raising an entry is a hand edit a reviewer sees.

What mypy is told, and why:

- ``backend/app`` is on its path. The application imports its own modules by
  their short names (``from services...``); without it mypy finds none of
  them, takes each for ``Any``, and checks no call between two modules.
- ``--no-site-packages``: the installed libraries are not read, so the result
  is the same in CI, in the project's virtualenv and without one, and a
  library's update cannot change it. What a library returns is ``Any``.
- ``--check-untyped-defs``: the body of a function without annotations is
  checked too. A call through a parameter without a type still is not: type it.

``NOISE`` leaves out what mypy reports on correct SQLModel code when it does
not know SQLModel: a table's class keyword, a column's operators, and an
``int | None`` primary key passed as an ``int``.

mypy is ``CHECK_MYPY`` when set, else the ``mypy`` on PATH or this
interpreter's when it is the pinned version, else ``uv tool run`` with that
version. Run from anywhere. Exit status 0 when every file keeps to the rule,
1 when one does not, 2 when mypy could not run.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
BASELINE = ROOT / "scripts" / "type_error_baseline.json"
MYPY_VERSION = "2.5.0"
OPTIONS = (
    "app",
    "--config-file=",
    "--explicit-package-bases",
    "--ignore-missing-imports",
    "--no-site-packages",
    "--check-untyped-defs",
    "--python-version=3.12",
    "--platform=linux",
    "--no-error-summary",
    "--hide-error-context",
    "--no-pretty",
    "--no-color-output",
)
NOISE = (
    r'^Unexpected keyword argument "table" for "__init_subclass__"',
    r'has no attribute "(in_|not_in|is_|is_not|asc|desc|like|ilike|contains|label)"$',
    r'"int \| None"; expected "int( \| str)?"$',
    r'^Invalid index type "int \| None" for "dict\[int, ',
)
_ERROR = re.compile(r"^(?P<path>[^:]+):\d+: error: (?P<text>.*?)(?:  \[(?P<code>[a-z-]+)\])?$")
_NOISE = re.compile("|".join(NOISE))
COMMENT = (
    "mypy's errors per file and error code under backend/app "
    "(scripts/check_types.py, issue #968). An entry may only shrink: lower it "
    "with --update."
)
Counts = dict[str, dict[str, int]]


def _is_pinned(command: list[str]) -> bool:
    try:
        said = subprocess.run(
            [*command, "--version"], capture_output=True, text=True, check=False
        )
    except OSError:
        return False
    return said.returncode == 0 and said.stdout.split()[1:2] == [MYPY_VERSION]


def mypy_command() -> list[str]:
    configured = os.environ.get("CHECK_MYPY", "").strip()
    if configured:
        return shlex.split(configured)
    found = shutil.which("mypy")
    for command in ([found] if found else None, [sys.executable, "-m", "mypy"]):
        if command and _is_pinned(command):
            return command
    uv = shutil.which("uv")
    if uv:
        return [uv, "tool", "run", "--quiet", "--from", f"mypy=={MYPY_VERSION}", "mypy"]
    raise RuntimeError(f'mypy {MYPY_VERSION} not found: pip install "mypy=={MYPY_VERSION}"')


def report() -> str:
    """mypy's output on ``backend/app``."""
    result = subprocess.run(
        [*mypy_command(), *OPTIONS],
        cwd=BACKEND,
        env={**os.environ, "MYPYPATH": "app"},
        capture_output=True,
        text=True,
        check=False,
    )
    # 1 is "errors found"; anything above is a run that did not check the code.
    if result.returncode not in (0, 1) or (result.returncode == 1 and not result.stdout):
        said = (result.stderr or result.stdout).strip()
        raise RuntimeError(said[-2000:] or f"exit {result.returncode}")
    return result.stdout


def errors(output: str) -> list[tuple[str, str, str]]:
    """``(file, code, line)`` of each error in mypy's *output* but ``NOISE``."""
    out = []
    for line in output.splitlines():
        match = _ERROR.match(line)
        if match and not _NOISE.search(match["text"]):
            path = f"backend/{Path(match['path']).as_posix()}"
            out.append((path, match["code"] or "misc", f"backend/{line}"))
    return out


def counts(found: list[tuple[str, str, str]]) -> Counts:
    tally = Counter((path, code) for path, code, _line in found)
    out: Counts = {}
    for (path, code), n in sorted(tally.items()):
        out.setdefault(path, {})[code] = n
    return out


def problems(found: Counts, baseline: Counts) -> list[tuple[str, str, int, int]]:
    """``(file, code, errors, allowed)`` of each count over its entry."""
    return [
        (path, code, n, baseline.get(path, {}).get(code, 0))
        for path, codes in found.items()
        for code, n in codes.items()
        if n > baseline.get(path, {}).get(code, 0)
    ]


def lowered(found: Counts, baseline: Counts) -> Counts:
    """The baseline with each entry lowered to its count; never raised."""
    out: Counts = {}
    for path, codes in baseline.items():
        for code, allowed in codes.items():
            n = min(allowed, found.get(path, {}).get(code, 0))
            if n:
                out.setdefault(path, {})[code] = n
    return out


def total(files: Counts) -> int:
    return sum(sum(codes.values()) for codes in files.values())


def read_baseline() -> Counts:
    if not BASELINE.exists():
        return {}
    return json.loads(BASELINE.read_text(encoding="utf-8"))["files"]


def write_baseline(files: Counts) -> None:
    body = {"$comment": COMMENT, "files": files}
    BASELINE.write_text(
        json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main(argv: list[str]) -> int:
    try:
        listed = errors(report())
    except (OSError, RuntimeError) as exc:
        print(f"mypy could not run: {exc}", file=sys.stderr)
        return 2
    found, baseline = counts(listed), read_baseline()
    if "--update" in argv:
        new = lowered(found, baseline)
        if new != baseline:
            write_baseline(new)
            print(f"lowered {BASELINE.relative_to(ROOT)}")
        baseline = new
    failures = problems(found, baseline)
    for path, code, n, allowed in failures:
        print(f"{path}: {n} [{code}] errors, {allowed} allowed; mypy reports:")
        for where, kind, line in listed:
            if (where, kind) == (path, code):
                print(f"  {line}")
    print(
        f"{total(found)} type errors, {total(baseline)} allowed; "
        f"{len(failures)} count(s) over the baseline"
    )
    if not failures and total(found) < total(baseline):
        print("fewer than the baseline allows: run with --update and commit it")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
