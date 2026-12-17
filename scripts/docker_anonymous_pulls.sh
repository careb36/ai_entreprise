#!/usr/bin/env bash
# Make the rest of a GitHub Actions job pull public images without the
# runner's stored registry login.
#
# On 2026-12-16 Docker Hub answered every pull from the GitHub-hosted runners
# with "401 Unauthorized: incorrect username or password" (then "429 too many
# failed login attempts"). The workflows never run `docker login` for Docker
# Hub, so the rejected login is one the runner image stores. Every image these
# jobs pull is public, so they need no login at all.
#
# The job's later steps get DOCKER_CONFIG pointing at an empty client config:
# `docker build` and `docker run` then pull anonymously. A step that logs in
# to a registry (images.yml) sets its own DOCKER_CONFIG and is not affected.
#
# For the record it prints which registries the runner's own config names,
# by name only: never a credential.
set -euo pipefail

runner_config="${HOME}/.docker/config.json"
if [ -f "$runner_config" ]; then
  echo "The runner's Docker config names these registries and helpers (names only):"
  python3 - "$runner_config" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    config = json.load(handle)
for registry in sorted(config.get("auths") or {}):
    print(f"  auths: {registry}")
if config.get("credsStore"):
    print(f"  credsStore: {config['credsStore']}")
for registry in sorted(config.get("credHelpers") or {}):
    print(f"  credHelpers: {registry}")
PY
else
  echo "The runner has no ${runner_config}."
fi

: "${RUNNER_TEMP:?RUNNER_TEMP is not set: run this inside a GitHub Actions job}"
: "${GITHUB_ENV:?GITHUB_ENV is not set: run this inside a GitHub Actions job}"
anonymous="${RUNNER_TEMP}/docker-config-anonymous"
mkdir -p "$anonymous"
printf '{}\n' > "$anonymous/config.json"
echo "DOCKER_CONFIG=${anonymous}" >> "$GITHUB_ENV"
echo "Later steps pull with the empty client config at ${anonymous}."
