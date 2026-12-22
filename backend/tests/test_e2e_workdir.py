"""A reused e2e work folder starts empty, and step 9's order check reads titles.

A local run with ``E2E_WORKDIR`` set to a folder an earlier run had used kept
that run's project files. The greeting's prompt then listed
``src/add_greeting_counter.py`` in its repository map, and step 9's check
"QA wrote the acceptance tests first" dropped every prompt line that said
``counter`` anywhere: each prompt is one line of the fake model's log, so the
greeting's own prompt went too, the line number came back empty and ``test``
failed with "integer expression expected" although the order was right.

These tests hold run.sh to removing the run's own folders before it uses them,
and run the check's two line-number pipelines against a prompt log shaped like
that run's.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUN_SH = REPO / "scripts" / "e2e" / "run.sh"
DELIVERY_STEPS = REPO / "scripts" / "e2e" / "delivery_steps.sh"
CHECK = "QA wrote the acceptance tests first, one per criterion, named after it"


def test_a_reused_workdir_starts_without_the_last_runs_files():
    text = RUN_SH.read_text()
    wipe = re.search(r'^rm -rf ((?:"\$WORK/\w+" ?)+)', text, re.MULTILINE)
    assert wipe, "run.sh must remove its own folders inside E2E_WORKDIR"
    for folder in ("project", "web", "snapshots", "audit"):
        assert f'"$WORK/{folder}"' in wipe.group(1), folder
    assert wipe.start() < text.index('mkdir -p "$WORK/project"')
    assert wipe.start() < text.index("vscode-daemon/daemon.py")


def _order_pipelines() -> list[str]:
    text = DELIVERY_STEPS.read_text()
    line = next(line for line in text.splitlines() if CHECK in line)
    pipelines = re.findall(r'"\$\((grep -n [^)]*?\$PROMPTS[^)]*)\)"', line)
    assert len(pipelines) == 2, pipelines
    return pipelines


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_the_order_check_finds_the_greeting_whose_prompt_names_the_counter(tmp_path):
    prompts = tmp_path / "fake_llm.prompts.log"
    repo_map = "src/add_greeting.py src/add_greeting_counter.py tests/test_req_2.py"
    prompts.write_text(
        "\n".join(
            [
                "You are the PO. Plan a sprint.",
                f"## Task: Acceptance tests for REQ-1: Greet by name  {repo_map}",
                f"## Task: Add greeting  greet(name) with its tests.  {repo_map}",
                f"## Task: Add greeting counter  A counter with its test.  {repo_map}",
            ]
        )
        + "\n"
    )
    found = [
        subprocess.run(
            ["bash", "-c", pipeline],
            env={"PROMPTS": str(prompts), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for pipeline in _order_pipelines()
    ]
    assert found == ["2", "3"]
