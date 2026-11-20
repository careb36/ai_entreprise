# 02. Sandbox: a computer per task, isolated and equipped

Part of the [target architecture](README.md). Owners: `workspace` (backend
client) and the workspace daemon (`vscode-daemon/`).

## Problem

- **Host by default.** `DELIVERY_SANDBOX` defaults to `host`
  (`config.py:79`), and the deployment had it so: turning tests on would have
  run agent-written code directly on the owner's machine.
- **No image can run the project.** The image is one setting,
  `DELIVERY_SANDBOX_IMAGE=python:3.12-slim` (`config.py:89`); there are no
  per-stack images (`services/workspace/stack_profiles.py` holds only
  commands). The e2e image is two lines built inline in
  `scripts/e2e/run.sh:121-126` (`python:3.12-slim` + pytest). This repository
  needs Python with Poetry, Node with npm, and git.
- **One container per command.** `run_sandboxed` starts a fresh
  `fabrique-run-<hex>` with `--rm` for each command
  (`vscode-daemon/sandbox.py:347-418`). An agent with a shell needs a
  machine that keeps its state between commands (an installed dependency, a
  built artefact, a running server).
- **No command policy on the task path.** The daemon's policy
  (`vscode-daemon/command_policy.py`) is sent only by console producers
  (`services/producers/console_producer.py:435`); the agent's `run_tests`
  and the delivery runs send none (`developer_tools.py:265-288`).
- **Console producers cannot run.** They require a container with network
  on (`console_clis.py:142-156`) and their CLI in the image; no image ships
  one.

What is already right and stays: `--cap-drop ALL`, `no-new-privileges`,
the user mapped to the worktree's owner, network off by default, CPU,
memory and pid limits, the image pinned to its content id before a run
(`sandbox_image.pinned`), the dependency cache volume with quarantine
(`sandbox_cache.py`), the daemon's own deny list that the backend cannot
relax, and `FABRIQUE_SANDBOX_REQUIRED` raising `host` requests.

## Design

### Two kinds of sandbox

| | Work sandbox | Check sandbox |
|---|---|---|
| For | the agent's run ([04](04-agent-runtime.md)) | the platform's verification ([01](01-verification.md)) |
| Lifetime | the task's run: started when the run starts, kept between commands, stopped at the end or after an idle timeout | one verification: fresh from the committed tree, removed after |
| Mount | the task's worktree, read-write | a checkout of the committed tree sha, read-write inside, discarded |
| Network | off; on only for declared hosts (install, research) | off, except the install step |
| Who sends commands | the agent's `shell` and `run_tests` tools | the platform only |

Both use the same image and the same limits; the difference is lifetime and
who drives them. The check sandbox is what makes the verification an
observation: nothing the agent did outside the committed tree can affect
it.

### Daemon protocol

New subjects (the daemon's protocol document grows a section; protocol
version bumped):

| Subject | Request | Reply |
|---|---|---|
| `workspace.sandbox.start` | `{task_ref, workspace_root, image, limits, network, env_names, cache, policy}` | `{sandbox_id, image_digest, mode, runtime}` |
| `workspace.sandbox.exec` | `{sandbox_id, command, timeout, purpose}` | `{exit_code, stdout_tail, stderr_tail, duration_ms, timed_out, full_log}` |
| `workspace.sandbox.stop` | `{sandbox_id}` | `{stopped, ran_seconds}` |
| `workspace.verify.run` | `{workspace_root, commit, image, steps:[{id, command, timeout, network}]}` | `{tree_sha, image_digest, steps:[{id, exit_code, duration_ms, output_tail, full_log, timed_out}]}` |

- A work sandbox is `docker run -d` (as `app_run.py:281-376` already does
  for the app check) with the existing flags, labelled
  `dev.fabrique.task=<ref>`, and commands go through `docker exec`. The
  daemon stops sandboxes idle longer than `SANDBOX_IDLE_SECONDS` (600) and
  removes any labelled container left by a restart.
- `workspace.verify.run` creates a temporary worktree at `commit`, runs the
  steps in a fresh container, removes both. It replaces the scattered
  test, suite, install and command runs of the delivery
  (`delivery_checks.run_delivery_tests`, `delivery_suites.run`,
  `delivery_commands.run_tests`) with one request whose reply is the
  observation.
- `workspace.execute` stays for the console producers and the app check
  until they move onto the same subjects.

### Images per stack

An image is built **from the project**, not chosen from a setting:

1. The stack profile (`Company.stack_profile`, the detected stacks of
   `stack_roots`) names the toolchains: e.g. `python@3.12+poetry`,
   `node@22`, `git`.
2. The daemon builds `fabrique-stack:<digest>` from a generated Dockerfile
   (base `debian:stable-slim`, toolchains from their official installers,
   pinned versions, a non-root user), or uses
   `.fabrique/sandbox.Dockerfile` when the project ships one.
3. The image digest is recorded on every run's evidence; a run on an image
   the platform did not build or pin is `unverifiable` with the reason.
4. Images are cached by digest; a change of the stack profile builds a new
   one. Building happens once per project, in the background, when the
   company is created or its profile changes; a sprint does not start
   until the image exists (the start precondition of [01](01-verification.md)).

`DELIVERY_SANDBOX_IMAGE` remains only as an override with a recorded
acknowledgement, like host mode.

### Modes

- **Container is the default.** `DELIVERY_SANDBOX` defaults to `container`.
- **bwrap** remains for Linux without Docker; it has no CPU or memory limit
  (`sandbox.py:242`), so the evidence records `limits: none`.
- **Host** requires an acknowledgement on the company (kind `host_sandbox`,
  Owner, [01](01-verification.md)), and every run's evidence says
  `mode: host`; a code delivery verified on host is shown as such.

### Command policy on every path

Every request the backend sends to a sandbox carries a policy: for the
agent's shell, an allow list derived from the stack profile (the project's
toolchains, `git` read commands, the test runners) plus the company's
additions; for verification, exactly the steps' commands. The daemon's own
deny list still applies first and cannot be relaxed. The policy sent is
recorded on the evidence.

### Network

Off by default in both sandboxes. The install step turns it on
(`DELIVERY_INSTALL_NETWORK`, exists) with the dependency cache. Research
hosts (`Company.research_hosts`) are the only other egress, through the
daemon's allow list; anything else is refused and recorded.

### Secrets

Only variable **names** listed in the request reach the sandbox, with values
from the daemon's environment (as today, `sandbox.py:128-134`); the backend
never sends secret values. The agent's shell cannot read the daemon's
environment beyond those names.

## Interfaces in the backend

`services/workspace/sandbox.py` gains `start/exec/stop` clients and
`verify_run`; `request_for(company)` keeps building the policy part. The
`tools` context uses `exec` for the agent's `shell` and `run_tests`; the
`loop` context calls `verify_run` after delivery and hands the reply to the
Verifier.

## Invariants and their tests

| Invariant | Test |
|---|---|
| No sandbox request without a policy | `test_sandbox_requests.py::test_every_request_carries_a_policy` (all callers) |
| Host mode only with an acknowledgement | `test_sandbox_requests.py::test_host_needs_acknowledgement` |
| Verification runs on the committed tree, in a fresh container | daemon `tests/test_verify_run.py` (worktree at the commit, container name unique, removed after) |
| Every run records image digest, mode, duration | daemon `tests/test_verify_run.py`, backend `test_record_test_run.py` |
| Idle work sandboxes are stopped; orphans removed at start | daemon `tests/test_sandbox_lifecycle.py` |

## Migration

Phase 0 of [09](09-migration.md) delivers the image builder and container
default with today's per-command runs (enough to turn tests on); the work
sandbox and `workspace.verify.run` come in Phase 2.

## Risks

- **Docker on the customer's machine.** Needed for container mode; bwrap
  and host remain, recorded. The daemon reports the runtime it found on
  `workspace.status`.
- **Image builds take minutes.** Built once per profile, in the background,
  cached by digest.
- **A long-lived work sandbox holds resources.** Idle timeout, a cap on
  concurrent sandboxes per daemon (`SANDBOX_MAX_CONCURRENT`, default 2),
  and the existing limits.
