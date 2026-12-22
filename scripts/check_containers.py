#!/usr/bin/env python3
"""
Container and Kubernetes hardening, checked from the files (issue #842,
SECURITY.md §6).

Each service image's Dockerfile:

- names every base image by tag and digest (``image:tag@sha256:<64 hex>``),
  so a rebuild gets the bytes that were reviewed (NIST SP 800-190 §4.1);
- ends on a ``USER`` that is a numeric, non-zero UID (CIS Docker Benchmark
  4.1). Numeric, because Kubernetes can verify ``runAsNonRoot`` only against a
  number.

Each workload in ``deployment/k8s/`` meets the Pod Security Standards'
``restricted`` profile and the NSA/CISA Kubernetes Hardening Guidance:

- an image by version tag or digest, never ``:latest`` or no tag;
- ``runAsNonRoot``, a non-zero ``runAsUser``, the ``RuntimeDefault`` (or a
  ``Localhost``) seccomp profile;
- per container: no privilege escalation, not privileged, a read-only root
  filesystem, every capability dropped, CPU and memory limits;

and the folder holds a default-deny NetworkPolicy for ingress and egress.

And ``docker-compose.yml``, read with no variable set (issue #951):

- every published port names its host address, loopback by default (CIS Docker
  Benchmark 5.13), and no service uses the host's network;
- no credential has a default: unset, it is empty or stops with a message.

What runs for as long as the stack does also comes back and says how it is
(issue #962):

- each service of ``docker-compose.yml``, opt-in profiles included, has a
  restart policy, a healthcheck that is not a version check, and a size and
  file limit on its logs; one that runs once and ends is named in
  ``ONE_SHOT`` and needs only the log limits;
- each container of a Deployment, StatefulSet or DaemonSet has a startup, a
  liveness and a readiness probe.

Exit status 0 when every rule holds, 1 otherwise, with one line per finding.
Run from anywhere: paths are resolved from the repository root.
"""

from __future__ import annotations

import ipaddress
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILES = (
    "backend/Dockerfile",
    "backend/janitor/Dockerfile",
    "frontend/Dockerfile",
    "llm-proxy/Dockerfile",
    "vscode-daemon/Dockerfile",
)
K8S_DIR = "deployment/k8s"
COMPOSE = "docker-compose.yml"
POD_KINDS = {
    "Pod",
    "Deployment",
    "StatefulSet",
    "DaemonSet",
    "ReplicaSet",
    "Job",
    "CronJob",
}
# Compose services that run once and end: no restart policy or healthcheck.
ONE_SHOT: frozenset[str] = frozenset()
RESTARTS = {"unless-stopped", "always"}
LONG_LIVED_KINDS = {"Deployment", "StatefulSet", "DaemonSet"}
PROBES = ("startupProbe", "livenessProbe", "readinessProbe")

# A healthcheck that prints a version says nothing about the running service.
_VERSION_CHECK = re.compile(r"(^|\s)(-v|-V|--version|version)$")
_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
_VERSION_TAG = re.compile(
    r":v?\d+(\.\d+)*([-+.][0-9A-Za-z.-]+)?(@sha256:[0-9a-f]{64})?$"
)


def _instructions(text: str) -> list[tuple[str, str]]:
    """The Dockerfile's instructions as (KEYWORD, arguments), continuations joined."""
    joined = re.sub(r"\\\n", " ", text)
    out = []
    for line in joined.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        keyword, _, rest = line.partition(" ")
        out.append((keyword.upper(), rest.strip()))
    return out


def dockerfile_findings(name: str, text: str) -> list[str]:
    """What the Dockerfile *name* (its *text*) breaks of the image rules."""
    findings = []
    stages: set[str] = set()
    users = []
    for keyword, args in _instructions(text):
        if keyword == "FROM":
            parts = args.split()
            image = next((p for p in parts if not p.startswith("--")), "")
            if image.lower() in stages or image == "scratch":
                pass
            elif not _DIGEST.search(image):
                findings.append(f"{name}: base image {image!r} is not pinned by digest")
            if len(parts) >= 3 and parts[-2].upper() == "AS":
                stages.add(parts[-1].lower())
            users = []  # a new stage starts as root again
        elif keyword == "USER":
            users.append(args)
    if not users:
        findings.append(f"{name}: no USER, so the image runs as root")
    else:
        user = users[-1]
        uid = user.split(":", 1)[0]
        if not uid.isdigit():
            findings.append(f"{name}: USER {user!r} is not a numeric UID")
        elif int(uid) == 0:
            findings.append(f"{name}: USER {user!r} is root")
    return findings


def _image_findings(where: str, image: str) -> list[str]:
    if _DIGEST.search(image) or _VERSION_TAG.search(image.rsplit("/", 1)[-1]):
        return []
    return [f"{where}: image {image!r} is not a version tag or digest"]


def _pod_spec(doc: dict) -> dict | None:
    kind = doc.get("kind")
    if kind not in POD_KINDS:
        return None
    if kind == "Pod":
        return doc.get("spec") or {}
    if kind == "CronJob":
        return (
            ((doc.get("spec") or {}).get("jobTemplate") or {}).get("spec") or {}
        ).get("template", {}).get("spec") or {}
    return ((doc.get("spec") or {}).get("template") or {}).get("spec") or {}


def workload_findings(where: str, doc: dict) -> list[str]:
    """What the workload *doc* breaks of the restricted profile."""
    spec = _pod_spec(doc)
    if spec is None:
        return []
    name = f"{where} {doc.get('kind')}/{(doc.get('metadata') or {}).get('name')}"
    findings = []
    pod_ctx = spec.get("securityContext") or {}
    containers = [*(spec.get("initContainers") or []), *(spec.get("containers") or [])]
    if not containers:
        findings.append(f"{name}: no containers")
    for container in containers:
        cname = f"{name} container {container.get('name')}"
        ctx = container.get("securityContext") or {}

        def setting(key: str, ctx=ctx):
            return ctx.get(key, pod_ctx.get(key))

        findings += _image_findings(cname, str(container.get("image", "")))
        if setting("runAsNonRoot") is not True:
            findings.append(f"{cname}: runAsNonRoot is not true")
        if setting("runAsUser") in (None, 0):
            findings.append(f"{cname}: runAsUser is not a non-zero UID")
        seccomp = (setting("seccompProfile") or {}).get("type")
        if seccomp not in ("RuntimeDefault", "Localhost"):
            findings.append(f"{cname}: seccompProfile is not RuntimeDefault")
        if ctx.get("allowPrivilegeEscalation") is not False:
            findings.append(f"{cname}: allowPrivilegeEscalation is not false")
        if ctx.get("privileged") is True:
            findings.append(f"{cname}: privileged")
        if ctx.get("readOnlyRootFilesystem") is not True:
            findings.append(f"{cname}: readOnlyRootFilesystem is not true")
        if "ALL" not in ((ctx.get("capabilities") or {}).get("drop") or []):
            findings.append(f"{cname}: capabilities do not drop ALL")
        limits = (container.get("resources") or {}).get("limits") or {}
        if not {"cpu", "memory"} <= set(limits):
            findings.append(f"{cname}: no CPU and memory limits")
    for host in ("hostNetwork", "hostPID", "hostIPC"):
        if spec.get(host):
            findings.append(f"{name}: {host}")
    for volume in spec.get("volumes") or []:
        if "hostPath" in volume:
            findings.append(f"{name}: hostPath volume {volume.get('name')!r}")
    return findings


def _is_default_deny(doc: dict) -> bool:
    if doc.get("kind") != "NetworkPolicy":
        return False
    spec = doc.get("spec") or {}
    return (
        spec.get("podSelector") == {}
        and {"Ingress", "Egress"} <= set(spec.get("policyTypes") or [])
        and not spec.get("ingress")
        and not spec.get("egress")
    )


def manifests_findings(docs: list[tuple[str, dict]]) -> list[str]:
    """Every workload's findings, and whether a default-deny policy is there."""
    findings = []
    for where, doc in docs:
        findings += workload_findings(where, doc)
    if not any(_is_default_deny(doc) for _, doc in docs):
        findings.append(
            f"{K8S_DIR}: no default-deny NetworkPolicy for ingress and egress"
        )
    return findings


# One `${NAME}`, `${NAME:-default}`, `${NAME:+other}` or `${NAME:?message}` with
# nothing nested in it, so the innermost is replaced first.
_VARIABLE = re.compile(r"\$\{(\w+)(?:(:?[-+?])([^${}]*))?\}")
_CREDENTIAL = re.compile(r"(PASSWORD|_AUTH|SECRET|_TOKEN|_KEY)$")
# The text NEO4J_AUTH falls back to, which the image refuses.
_REFUSED = "is not set in .env"


def unset(value: object) -> str:
    """*value* as compose reads it when no variable is set."""
    text, before = str(value), None
    while text != before:
        before = text
        text = _VARIABLE.sub(
            lambda m: m[3] if (m[2] or "").endswith("-") else "", text
        )
    return text


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _port_host(port: object) -> str:
    """The host address of a published port, "" when it names none."""
    if isinstance(port, dict):
        return unset(port.get("host_ip", ""))
    parts = unset(port).rsplit(":", 2)
    return parts[0] if len(parts) == 3 else ""


def compose_findings(name: str, doc: dict) -> list[str]:
    """What the compose file *name* (parsed, *doc*) breaks of its rules."""
    findings = []
    for service, spec in (doc.get("services") or {}).items():
        where = f"{name} {service}"
        if spec.get("network_mode") == "host":
            findings.append(f"{where}: network_mode host publishes every port")
        for port in spec.get("ports") or []:
            if not _is_loopback(_port_host(port)):
                findings.append(
                    f"{where}: port {port!r} is not published on loopback by default"
                )
        env = spec.get("environment") or {}
        if isinstance(env, list):
            env = dict(str(e).partition("=")[::2] for e in env)
        for variable, value in env.items():
            default = unset("" if value is None else value)
            if _CREDENTIAL.search(variable) and default and _REFUSED not in default:
                findings.append(f"{where}: {variable} has a default credential")
    return findings


def service_findings(name: str, spec: dict, one_shot: bool = False) -> list[str]:
    """What the compose service *name* lacks to come back and be observed."""
    findings = []
    options = (spec.get("logging") or {}).get("options") or {}
    if not {"max-size", "max-file"} <= set(options):
        findings.append(f"{COMPOSE} {name}: logs have no max-size and max-file")
    if one_shot:
        return findings
    if spec.get("restart") not in RESTARTS:
        findings.append(f"{COMPOSE} {name}: no restart policy")
    healthcheck = spec.get("healthcheck") or {}
    test = healthcheck.get("test") or []
    command = test if isinstance(test, str) else " ".join(map(str, test))
    if not command or command == "NONE" or healthcheck.get("disable"):
        findings.append(f"{COMPOSE} {name}: no healthcheck")
    elif _VERSION_CHECK.search(command):
        findings.append(f"{COMPOSE} {name}: the healthcheck only prints a version")
    return findings


def probe_findings(where: str, doc: dict) -> list[str]:
    """The probes the long-lived workload *doc* lacks."""
    if doc.get("kind") not in LONG_LIVED_KINDS:
        return []
    name = f"{where} {doc['kind']}/{(doc.get('metadata') or {}).get('name')}"
    return [
        f"{name} container {container.get('name')}: no {probe}"
        for container in (_pod_spec(doc) or {}).get("containers") or []
        for probe in PROBES
        if not container.get(probe)
    ]


def main() -> int:
    findings = []
    for name in DOCKERFILES:
        findings += dockerfile_findings(name, (ROOT / name).read_text())
    docs = []
    for path in sorted((ROOT / K8S_DIR).glob("*.y*ml")):
        where = str(path.relative_to(ROOT))
        docs += [(where, d) for d in yaml.safe_load_all(path.read_text()) if d]
    findings += manifests_findings(docs)
    for where, doc in docs:
        findings += probe_findings(where, doc)
    compose = yaml.safe_load((ROOT / COMPOSE).read_text())
    findings += compose_findings(COMPOSE, compose)
    for name, spec in compose["services"].items():
        findings += service_findings(name, spec, name in ONE_SHOT)
    for line in findings:
        print(line)
    print(
        f"{len(DOCKERFILES)} Dockerfiles and {len(docs)} manifests and {COMPOSE}: {len(findings)} findings"
    )
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
