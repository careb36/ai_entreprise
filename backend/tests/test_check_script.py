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

Its rule step ``silent excepts`` runs ``scripts/check_silent_excepts.py``
(issue #901): a file's count of S110 and BLE001 sites, ``noqa`` included,
never grows past its baseline entry. ``type errors`` runs
``scripts/check_types.py`` (issue #968), which holds mypy's errors per file
and code to a baseline in the same way. The end of this file tests both, and
runs the second on the repository.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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
    "silent excepts",
    "type errors",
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


# --- the compose file (scripts/check_containers.py, issue #951) ------------------

COMPOSE = yaml.safe_load((REPO / "docker-compose.yml").read_text())
LOOPBACK = "${BIND_ADDRESS:-127.0.0.1}"
APP = "${APP_BIND_ADDRESS:-${BIND_ADDRESS:-127.0.0.1}}"


def _service(**spec) -> list[str]:
    return check.compose_findings("compose", {"services": {"x": spec}})


def test_the_compose_file_publishes_on_loopback_and_has_no_default_credential():
    assert check.compose_findings("docker-compose.yml", COMPOSE) == []


def test_each_port_follows_the_variable_that_opens_it():
    hosts = {
        name: {str(p).rsplit(":", 2)[0] for p in spec.get("ports", [])}
        for name, spec in COMPOSE["services"].items()
        if spec.get("ports")
    }
    # Opening the app to another device opens these two and nothing else.
    assert {n for n, h in hosts.items() if h == {APP}} == {"backend", "frontend"}
    assert hosts.pop("nats") == {"${NATS_BIND:-127.0.0.1}"}
    rest = {n: h for n, h in hosts.items() if n not in {"backend", "frontend"}}
    assert set(rest) == {"jaeger", "postgres", "neo4j", "llm-proxy"}
    assert all(h == {LOOPBACK} for h in rest.values()), rest


@pytest.mark.parametrize(
    "port",
    [
        "5432:5432",
        "5432",
        5432,
        "0.0.0.0:5432:5432",
        "${BIND_ADDRESS}:5432:5432",
        "${BIND_ADDRESS:-0.0.0.0}:5432:5432",
        "[::]:5432:5432",
        {"target": 5432, "published": "5432"},
    ],
)
def test_a_port_open_by_default_is_named(port):
    findings = _service(ports=[port])
    assert len(findings) == 1 and "not published on loopback" in findings[0]


@pytest.mark.parametrize(
    "port",
    [
        f"{LOOPBACK}:5432:5432",
        f"{APP}:8000:8000",
        "127.0.0.1::5100",
        "[::1]:5432:5432/tcp",
        {"target": 5432, "published": "5432", "host_ip": LOOPBACK},
    ],
)
def test_a_port_on_loopback_passes(port):
    assert _service(ports=[port]) == []


def test_host_networking_is_named():
    assert "network_mode host" in _service(network_mode="host")[0]


@pytest.mark.parametrize(
    ("variable", "value", "ok"),
    [
        ("NEO4J_AUTH", "${NEO4J_AUTH:-neo4j/something}", False),
        ("POSTGRES_PASSWORD", "${POSTGRES_PASSWORD:-something}", False),
        ("POSTGRES_PASSWORD", "${POSTGRES_PASSWORD:?set it in .env}", True),
        ("SMTP_PASSWORD", "${SMTP_PASSWORD:-}", True),
        ("LLM_THINKING_RESERVE_TOKENS", "${LLM_THINKING_RESERVE_TOKENS:-16384}", True),
    ],
)
def test_a_default_credential_is_named(variable, value, ok):
    findings = _service(environment={variable: value})
    assert (findings == []) is ok, findings
    assert _service(environment=[f"{variable}={value}"]) == findings


def test_an_unset_neo4j_password_is_refused_by_the_image_not_by_compose():
    """Compose reads every variable even with ``--scale neo4j=0``, so a ``:?``
    there would stop a stack that runs without the graph."""
    value = COMPOSE["services"]["neo4j"]["environment"]["NEO4J_AUTH"]
    assert ":?" not in value
    # The image takes `<user>/<password>` or `none`; it exits on anything else.
    fallback = check.unset(value)
    assert fallback == "NEO4J_PASSWORD is not set in .env" and "/" not in fallback
    assert ":?" in COMPOSE["services"]["postgres"]["environment"]["POSTGRES_PASSWORD"]


# --- what runs comes back and says how it is (issue #962) -----------------------

LONG_LIVED = {
    "restart": "unless-stopped",
    "logging": {"options": {"max-size": "10m", "max-file": "3"}},
    "healthcheck": {"test": ["CMD", "wget", "-q", "http://127.0.0.1/health"]},
}


@pytest.mark.parametrize(
    ("change", "finding"),
    [
        ({}, None),
        ({"restart": "always"}, None),
        ({"restart": None}, "no restart policy"),
        ({"restart": "no"}, "no restart policy"),
        ({"healthcheck": None}, "no healthcheck"),
        ({"healthcheck": {"disable": True}}, "no healthcheck"),
        ({"healthcheck": {"test": ["NONE"]}}, "no healthcheck"),
        ({"healthcheck": {"test": ["CMD", "nats-server", "-v"]}}, "prints a version"),
        ({"logging": None}, "max-size"),
        ({"logging": {"options": {"max-size": "10m"}}}, "max-size"),
    ],
)
def test_a_compose_service_that_would_stay_down_unseen_is_named(change, finding):
    findings = check.service_findings("x", {**LONG_LIVED, **change})
    assert len(findings) == (1 if finding else 0), findings
    assert finding is None or finding in findings[0]


def test_a_one_shot_service_needs_only_the_log_limits():
    spec = {"logging": LONG_LIVED["logging"]}
    assert check.service_findings("x", spec, one_shot=True) == []
    assert len(check.service_findings("x", {}, one_shot=True)) == 1


def test_a_long_lived_workload_needs_its_three_probes():
    doc = _deployment()
    container = doc["spec"]["template"]["spec"]["containers"][0]
    assert len(check.probe_findings("x.yaml", doc)) == 3
    container.update({p: {"httpGet": {}} for p in check.PROBES})
    assert check.probe_findings("x.yaml", doc) == []
    del container["readinessProbe"]
    assert "no readinessProbe" in check.probe_findings("x.yaml", doc)[0]
    assert check.probe_findings("x.yaml", {**doc, "kind": "Job"}) == []


# --- silent excepts (scripts/check_silent_excepts.py) --------------------------

_silent_spec = importlib.util.spec_from_file_location(
    "check_silent_excepts", REPO / "scripts" / "check_silent_excepts.py"
)
assert _silent_spec and _silent_spec.loader
silent = importlib.util.module_from_spec(_silent_spec)
_silent_spec.loader.exec_module(silent)


def test_sites_are_counted_per_repository_path():
    found = [
        {"filename": str(REPO / "backend/app/a.py"), "code": "BLE001"},
        {"filename": str(REPO / "backend/app/a.py"), "code": "S110"},
        {"filename": "vscode-daemon/b.py", "code": "BLE001"},
    ]
    assert silent.counts(found, REPO) == {
        "backend/app/a.py": 2,
        "vscode-daemon/b.py": 1,
    }


def test_a_file_may_shrink_but_never_grow_and_a_new_one_may_not_start():
    baseline = {"a.py": 2, "b.py": 1}
    assert silent.problems({"a.py": 2, "b.py": 0}, baseline) == []
    grown = silent.problems({"a.py": 3, "c.py": 1}, baseline)
    assert [line.split(":")[0] for line in grown] == ["a.py", "c.py"]


def test_update_lowers_and_drops_entries_and_never_raises_one():
    baseline = {"a.py": 3, "b.py": 1, "c.py": 2}
    found = {"a.py": 1, "c.py": 5, "d.py": 4}
    assert silent.lowered(found, baseline) == {"a.py": 1, "c.py": 2}


# --- type errors (scripts/check_types.py) --------------------------------------

_types_spec = importlib.util.spec_from_file_location(
    "check_types", REPO / "scripts" / "check_types.py"
)
assert _types_spec and _types_spec.loader
types = importlib.util.module_from_spec(_types_spec)
_types_spec.loader.exec_module(types)

MYPY_OUTPUT = """\
app/a.py:3: error: Missing return statement  [return]
app/a.py:9: error: Missing return statement  [return]
app/a.py:9: note: a note is not an error
app/b.py:1: error: Unexpected keyword argument "headers" for "publish" of "NATSClient"  [call-arg]
app/m.py:5: error: Unexpected keyword argument "table" for "__init_subclass__" of "object"  [call-arg]
app/m.py:6: error: "int" has no attribute "in_"  [attr-defined]
app/m.py:7: error: Item "None" of "int | None" has no attribute "desc"  [union-attr]
app/m.py:8: error: Argument 1 to "f" has incompatible type "int | None"; expected "int"  [arg-type]
"""


def test_type_errors_are_counted_by_file_and_code_without_the_orm_noise():
    assert types.counts(types.errors(MYPY_OUTPUT)) == {
        "backend/app/a.py": {"return": 2},
        "backend/app/b.py": {"call-arg": 1},
    }


def test_a_count_of_type_errors_never_grows_and_a_new_code_may_not_start():
    baseline = {"a.py": {"return": 2}, "b.py": {"misc": 1}}
    assert types.problems({"a.py": {"return": 1}}, baseline) == []
    assert types.problems(
        {"a.py": {"return": 3, "index": 1}, "c.py": {"misc": 1}}, baseline
    ) == [("a.py", "return", 3, 2), ("a.py", "index", 1, 0), ("c.py", "misc", 1, 0)]


def test_update_lowers_type_error_entries_and_never_raises_one():
    baseline = {"a.py": {"return": 3, "misc": 1}, "b.py": {"misc": 1}}
    found = {"a.py": {"return": 5}, "c.py": {"misc": 4}}
    assert types.lowered(found, baseline) == {"a.py": {"return": 3}}


def test_a_mypy_that_did_not_check_the_code_is_not_a_pass(monkeypatch, capsys):
    broken = [sys.executable, "-c", "raise SystemExit('no such option')"]
    monkeypatch.setattr(types, "mypy_command", lambda: broken)
    assert types.main([]) == 2
    assert "no such option" in capsys.readouterr().err


def test_the_backend_has_no_type_error_over_the_baseline(monkeypatch, capsys):
    """The check itself, with the mypy of this environment."""
    installed = [sys.executable, "-m", "mypy"]
    if not types._is_pinned(installed):
        pytest.skip(f"mypy {types.MYPY_VERSION} is not installed here")
    monkeypatch.setattr(types, "mypy_command", lambda: installed)
    status = types.main([])
    assert status == 0, capsys.readouterr().out
