#!/usr/bin/env python3
"""
A ratchet on silent and blind excepts (issue #901).

CI runs Ruff's default rules only, so ``except Exception: pass`` (S110) and
an ``except Exception`` that neither re-raises nor logs the error (BLE001)
are held by nothing but the ``# noqa`` that each such site carries. A new one
with its ``noqa`` passes every check, and an error it swallows is a failure
nobody observes.

This check counts those sites per file with Ruff (``--select S110,BLE001
--ignore-noqa``, so a ``noqa`` does not hide a site) under the folders in
``ROOTS``, and holds each file to ``scripts/silent_except_baseline.json``:
a listed file's count may shrink but never grow, and a file not listed may
not start. ``--update`` lowers the counts and drops the files that reached
zero; it never raises one. Raising an entry is a hand edit a reviewer sees.

Ruff is ``CHECK_RUFF`` when set, else the ``ruff`` on PATH, else this
interpreter's ``python -m ruff``; CI pins its version (``ruff==0.17.1``).
Run from anywhere. Exit status 0 when every file keeps to the rule, 1 when
one does not, 2 when Ruff could not run.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "scripts" / "silent_except_baseline.json"
ROOTS = ("backend/app", "backend/tests", "vscode-daemon", "llm-proxy")
RULES = ("S110", "BLE001")
COMMENT = (
    "Sites of S110 (except: pass) and BLE001 (blind except) per file, noqa "
    "included (scripts/check_silent_excepts.py, issue #901). An entry may "
    "only shrink: lower it with --update."
)


def ruff_command() -> list[str]:
    configured = os.environ.get("CHECK_RUFF", "").strip()
    if configured:
        return shlex.split(configured)
    found = shutil.which("ruff")
    return [found] if found else [sys.executable, "-m", "ruff"]


def findings() -> list[dict]:
    """Ruff's findings of ``RULES`` under ``ROOTS``, ``noqa`` ignored."""
    command = [
        *ruff_command(),
        "check",
        *ROOTS,
        "--isolated",
        "--no-cache",
        "--select",
        ",".join(RULES),
        "--ignore-noqa",
        "--output-format",
        "json",
        "--exit-zero",
        "--quiet",
    ]
    result = subprocess.run(
        command, cwd=ROOT, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"exit {result.returncode}")
    return json.loads(result.stdout or "[]")


def counts(found: list[dict], root: Path = ROOT) -> dict[str, int]:
    """Sites per repository-relative POSIX path."""
    tally: Counter[str] = Counter()
    for finding in found:
        path = Path(finding["filename"])
        if path.is_absolute():
            path = path.relative_to(root)
        tally[path.as_posix()] += 1
    return dict(tally)


def problems(found: dict[str, int], baseline: dict[str, int]) -> list[str]:
    """Every file with more sites than its entry allows (none when not listed)."""
    out = []
    for path in sorted(found):
        allowed = baseline.get(path, 0)
        if found[path] > allowed:
            out.append(
                f"{path}: {found[path]} silent or blind excepts, "
                f"{allowed} allowed (handle or log the error, or re-raise)"
            )
    return out


def lowered(found: dict[str, int], baseline: dict[str, int]) -> dict[str, int]:
    """The baseline with each entry lowered to its count; never raised."""
    return {
        path: min(allowed, found.get(path, 0))
        for path, allowed in sorted(baseline.items())
        if found.get(path, 0) > 0
    }


def read_baseline() -> dict[str, int]:
    if not BASELINE.exists():
        return {}
    return dict(json.loads(BASELINE.read_text(encoding="utf-8"))["files"])


def write_baseline(files: dict[str, int]) -> None:
    body = {"$comment": COMMENT, "files": dict(sorted(files.items()))}
    BASELINE.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    try:
        found = counts(findings())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ruff could not run: {exc}", file=sys.stderr)
        return 2
    baseline = read_baseline()
    if "--update" in argv:
        new = lowered(found, baseline)
        if new != baseline:
            write_baseline(new)
            print(f"lowered {BASELINE.relative_to(ROOT)}")
        baseline = new
    failures = problems(found, baseline)
    for line in failures:
        print(line)
    total = sum(found.values())
    print(f"{total} silent or blind excepts; {len(failures)} file(s) over the baseline")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
