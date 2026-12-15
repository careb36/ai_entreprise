"""The one command for every check (``scripts/check.sh``).

The script is bash; these tests parse it with ``bash -n`` and run its modes
with ``CHECK_DRY_RUN=1``, which prints the steps a mode would run and runs
none of them: ``quick`` picks its steps from the changed files
(``CHECK_FILES`` stands in for git here), ``full`` lists everything CI runs,
and an unknown mode is refused.

Its rule step ``container hardening`` runs ``scripts/check_containers.py``
(issue #842, SECURITY.md §6.3). The last section tests those rules on small
examples and holds the Dockerfiles this suite's CI filter covers to them:
every base image by digest, and a final ``USER`` that is a numeric, non-zero
UID (CIS Docker Benchmark 4.1).
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check.sh"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")

RULE_STEPS = [
    "backend dependency rule",
    "frontend layer rule",
    "file sizes",
    "configuration in one place",
    "changelog fragments",
    "container hardening",
]


def _run(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "CHECK_DRY_RUN": "1", **env}
    environment.pop("CHECK_BASE", None)
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _steps(output: str) -> list[str]:
    return [
        line.split("]", 1)[1].split(":", 1)[0].strip()
        for line in output.splitlines()
        if line.startswith("[dry-run]")
    ]


def test_the_script_parses():
    result = subprocess.run(
        ["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_an_unknown_or_missing_mode_is_refused():
    for args in (("everything",), ()):
        result = _run(*args)
        assert result.returncode == 2
        assert "check.sh quick" in result.stderr


def test_help_names_both_modes():
    result = _run("--help")
    assert result.returncode == 0
    assert "check.sh quick" in result.stdout and "check.sh full" in result.stdout


def test_quick_with_nothing_changed_runs_only_the_rule_checks():
    result = _run("quick", CHECK_FILES="")
    assert result.returncode == 0, result.stderr
    assert _steps(result.stdout) == RULE_STEPS


def test_quick_runs_the_backend_steps_for_a_backend_change():
    result = _run(
        "quick", CHECK_FILES="backend/app/main.py backend/tests/test_check_script.py"
    )
    assert result.returncode == 0, result.stderr
    steps = _steps(result.stdout)
    assert steps == [
        "backend affected tests",
        "ruff check (changed)",
        "ruff format (changed)",
        *RULE_STEPS,
    ]
    assert "affected_tests.py --files backend/app/main.py" in result.stdout
    assert "--run -- -n 0" in result.stdout
    assert "check app/main.py tests/test_check_script.py" in result.stdout


def test_quick_runs_the_frontend_steps_for_a_frontend_change():
    result = _run("quick", CHECK_FILES="frontend/src/App.tsx frontend/package.json")
    assert result.returncode == 0, result.stderr
    steps = _steps(result.stdout)
    assert steps == ["frontend changed tests", "eslint (changed)", "tsc", *RULE_STEPS]
    assert "npm run test:changed" in result.stdout
    assert "npx eslint src/App.tsx\n" in result.stdout


def test_quick_lints_the_workflows_when_one_changed():
    result = _run("quick", CHECK_FILES=".github/workflows/e2e.yml")
    steps = _steps(result.stdout) + [
        line for line in result.stdout.splitlines() if "actionlint: skipped" in line
    ]
    assert any("actionlint" in step for step in steps)


def test_full_lists_everything_ci_runs_with_the_workers_asked_for():
    result = _run("full", CHECK_BACKEND_WORKERS="2")
    assert result.returncode == 0, result.stderr
    steps = _steps(result.stdout)
    for step in (
        "backend tests (-n 2)",
        "ruff check",
        "ruff format",
        "llm-proxy tests",
        "tsc",
        "eslint",
        "frontend tests",
        "frontend build",
        *RULE_STEPS,
    ):
        assert step in steps, (step, steps)
    assert "-n 2 --dist loadgroup" in result.stdout


# --- container hardening (scripts/check_containers.py) ---------------------------

_spec = importlib.util.spec_from_file_location(
    "check_containers", REPO / "scripts" / "check_containers.py"
)
assert _spec and _spec.loader
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

DIGEST = "sha256:" + "a" * 64
UID = 10001


@pytest.mark.parametrize(
    "path",
    [
        REPO / "backend" / "Dockerfile",
        REPO / "backend" / "janitor" / "Dockerfile",
        REPO / "llm-proxy" / "Dockerfile",
        REPO / "vscode-daemon" / "Dockerfile",
    ],
    ids=lambda p: str(p.relative_to(REPO)),
)
def test_each_service_image_is_pinned_and_runs_as_a_fixed_non_root_uid(path):
    text = path.read_text()
    assert check.dockerfile_findings(path.name, text) == []
    assert re.findall(r"^USER (\S+)$", text, re.MULTILINE)[-1] == f"{UID}:{UID}"


def test_the_backend_image_owns_only_the_audit_log_folder():
    text = (REPO / "backend" / "Dockerfile").read_text()
    # The code stays root-owned: no chown of /app itself.
    assert f"chown -R {UID}:{UID} /app/.factory" in text
    assert not re.search(r"chown\b[^\n]*\s/app(\s|$)", text)
    # The user is set after the last COPY, so nothing copied later is the app's.
    lines = text.splitlines()
    last_copy = max(i for i, line in enumerate(lines) if line.startswith("COPY"))
    assert lines.index(f"USER {UID}:{UID}") > last_copy


def test_the_proxy_loads_its_model_as_the_runtime_user():
    lines = (REPO / "llm-proxy" / "Dockerfile").read_text().splitlines()
    user = lines.index(f"USER {UID}:{UID}")
    load = next(i for i, line in enumerate(lines) if "ensure_loaded" in line)
    assert user < load


@pytest.mark.parametrize(
    ("dockerfile", "finding"),
    [
        (f"FROM python:3.12-slim@{DIGEST}\nCMD x\n", "runs as root"),
        (f"FROM python:3.12-slim@{DIGEST}\nUSER 0\n", "is root"),
        (f"FROM python:3.12-slim@{DIGEST}\nUSER app\n", "not a numeric UID"),
        ("FROM python:3.12-slim\nUSER 10001\n", "not pinned by digest"),
        # A later stage starts as root again.
        (f"FROM a@{DIGEST}\nUSER 1\nFROM b@{DIGEST}\nCMD x\n", "runs as root"),
    ],
)
def test_a_dockerfile_that_breaks_a_rule_is_named(dockerfile, finding):
    findings = check.dockerfile_findings("Dockerfile", dockerfile)
    assert len(findings) == 1 and finding in findings[0], findings


def test_a_build_stage_is_not_mistaken_for_an_image():
    text = (
        f"FROM python:3.12-slim@{DIGEST} AS build\nRUN x\n"
        f"FROM build\nUSER {UID}:{UID}\n"
    )
    assert check.dockerfile_findings("Dockerfile", text) == []


def _deployment(image="ghcr.io/o/r/backend:1.2.3", **ctx) -> dict:
    container_ctx = {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
        **ctx,
    }
    return {
        "kind": "Deployment",
        "metadata": {"name": "backend"},
        "spec": {
            "template": {
                "spec": {
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": UID,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                    "containers": [
                        {
                            "name": "backend",
                            "image": image,
                            "securityContext": container_ctx,
                            "resources": {"limits": {"cpu": "1", "memory": "1Gi"}},
                        }
                    ],
                }
            }
        },
    }


DENY = {
    "kind": "NetworkPolicy",
    "spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
}


def test_a_restricted_workload_with_a_default_deny_policy_passes():
    docs = [("x.yaml", _deployment()), ("np.yaml", DENY)]
    assert check.manifests_findings(docs) == []
    pinned = _deployment(image=f"ghcr.io/o/r/backend:1.2.3@{DIGEST}")
    assert check.workload_findings("x.yaml", pinned) == []


@pytest.mark.parametrize(
    ("change", "finding"),
    [
        ({"image": "fabrique-backend:latest"}, "not a version tag or digest"),
        ({"image": "fabrique-backend"}, "not a version tag or digest"),
        ({"readOnlyRootFilesystem": False}, "readOnlyRootFilesystem"),
        ({"allowPrivilegeEscalation": True}, "allowPrivilegeEscalation"),
        ({"capabilities": {"drop": ["NET_RAW"]}}, "drop ALL"),
        ({"privileged": True}, "privileged"),
        ({"runAsNonRoot": False}, "runAsNonRoot"),
        ({"runAsUser": 0}, "runAsUser"),
        ({"seccompProfile": {"type": "Unconfined"}}, "seccompProfile"),
    ],
)
def test_a_workload_that_breaks_a_rule_is_named(change, finding):
    image = change.pop("image", "ghcr.io/o/r/backend:1.2.3")
    findings = check.workload_findings("x.yaml", _deployment(image=image, **change))
    assert len(findings) == 1 and finding in findings[0], findings


def test_without_a_default_deny_policy_the_folder_is_named():
    allow_some = {**DENY, "spec": {**DENY["spec"], "ingress": [{}]}}
    findings = check.manifests_findings([("x.yaml", _deployment()), ("np", allow_some)])
    assert findings == [
        f"{check.K8S_DIR}: no default-deny NetworkPolicy for ingress and egress"
    ]


def test_limits_and_host_namespaces_are_checked():
    doc = _deployment()
    pod = doc["spec"]["template"]["spec"]
    pod["containers"][0]["resources"] = {}
    pod["hostNetwork"] = True
    pod["volumes"] = [{"name": "docker", "hostPath": {"path": "/var/run/docker.sock"}}]
    findings = check.workload_findings("x.yaml", doc)
    assert len(findings) == 3, findings
