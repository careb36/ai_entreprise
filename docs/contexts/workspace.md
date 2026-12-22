# The workspace context

The backend's client of the workspace daemon over NATS, and the daemon itself
(`vscode-daemon/`), the only component that touches the person's files. Read
this before changing `backend/app/services/workspace/` or the daemon; each
module's docstring has the detail.

- **Folder:** `backend/app/services/workspace/`
- **May import:** [contracts](contracts.md), [platform](platform.md).
- **Interface:** `branch_view`, `daemon_liveness`, `delivery_commands`, `git_workflow`, `project_profile`, `sandbox`, `stack_image`, `stack_roots`, `workspace_daemon`. The loop reaches a delivery's daemon commands only through `delivery_commands`.
- **Modules:** `branch_view`, `browser_images`, `daemon_abilities`, `daemon_liveness`, `delivery_commands`, `dependency_install`, `folder_commands`, `git_workflow`, `project_profile`, `run_log_reader`, `run_logs`, `sandbox`, `sandbox_http`, `sandbox_manager`, `stack_image`, `stack_profiles`, `stack_roots`, `workspace_daemon`, `workspace_snapshot`.
- **HTTP adapters:** `sandbox_http` (the pre-QA sandbox's health and validate endpoints, raising `SandboxUnreachable`). Only it imports an HTTP library.

## How it works

The daemon runs natively on the person's macOS, Linux or Windows machine
(`scripts/start-daemon.*`) and answers NATS subjects: `workspace.generate`
writes a delivery, `workspace.execute` runs a command in the sandbox,
`workspace.git.*` handles branches, merges and publishing, and others read the
project. The backend sends requests, keeps the replies as observations, and
never judges them; the evidence does. Paths are the host's own and pass
through the backend as opaque strings. The wire is versioned in
[`vscode-daemon/protocol/PROTOCOL.md`](../../vscode-daemon/protocol/PROTOCOL.md),
with a JSON Schema and recorded fixtures per subject that both sides replay.

## Rules

- Hashes are computed by the side that observed the bytes. The daemon replies
  with the sha256 it read back from disk; for full logs and files read at a
  commit it replies with no hash and the backend hashes what it received. A
  hash from the agent or the client is never accepted.
- Agent code runs in the sandbox mode the company asked for (`host`,
  `container`, `bwrap`), and the daemon reports what it applied. With
  `FABRIQUE_SANDBOX_REQUIRED` set to `container` or `bwrap`, the daemon raises
  a request to that mode or refuses it, never the host.
- The operator of the daemon's computer decides what may be asked of it
  (`operator_limits.py`, issue #953, PROTOCOL.md §5.19). `daemon.subscriptions`
  puts every subject behind one check: the folder named is under
  `FABRIQUE_PROJECT_ROOTS` once links are resolved, host mode runs only with
  `FABRIQUE_SANDBOX_REQUIRED=host`, and the sandbox gets only the variables in
  `FABRIQUE_SANDBOX_ENV_ALLOW`. A new subject that names a folder in another
  field than `workspace_root` must be added to that check.
- Every command goes through the daemon's command policy (`command_policy.py`).
- A host-mode command (`sandbox.mode: host`, and the application check on
  the host) runs through `host_process.py`: an environment without the
  daemon's own settings, the bus credentials or anything credential-shaped
  (`FABRIQUE_HOST_ENV_ALLOW` names exceptions, never the daemon's own), and a
  process tree of its own (a session on POSIX, a kill-on-close Job Object on
  Windows). The run ends when its process exits, not when its pipes close;
  the whole tree is killed at the timeout and once the shell exits (issue
  #900). Host mode is still not isolation: the command reads what the
  daemon's user can read.
- When the daemon stops, nothing it started for a request keeps running
  (`exit_cleanup.py`, issue #927). Every process tree and every container is
  registered before it starts; SIGTERM, SIGINT, SIGHUP and any other end of
  `daemon.main` kill the trees, then remove the containers by name (`rm -f`,
  10 s at most for all). A new long-running command goes through
  `exit_cleanup.popen` or `call`, a new container through
  `exit_cleanup.container` (or `sandbox.ContainerLaunch`, which does it). A
  run cut short raises `Stopping`: the reply says the daemon is stopping and
  carries no exit code, so it is never read as the command's own failure.
  Short calls (git, the runtime's volume and inspect calls) are not killed:
  they end on their own timeouts and the process waits for them.
- The daemon answers before it leaves (`daemon_stop.py`): the first signal
  ends what runs, then requests in flight reply, the queued delivery being
  written reports its result, and the NATS connection drains, within 30 s
  in all and at once when the broker is gone. The deliveries' pull
  subscription is left before the drain, because nats-py 2.17.0 never
  finishes draining one that discarded a stale status. A second signal leaves
  at once.
- Host git never takes its git dir or configuration from a file sandboxed code
  can write (`git_boundary.py`, issue #958, `SECURITY.md` §8.3). Every git
  command is built by `git_boundary.argv` (or `run_on` for a repository the
  caller names); a test refuses any other module that builds one. A new
  sandboxed run of a folder goes inside `git_boundary.during`, and its mounts
  come from `sandbox.container_command` or `bwrap_command`, which keep the
  folder's `.git` read-only: a project's command that commits in the project's
  own repository fails in the sandbox, one that reads it works. Hooks run
  only on a push and on a merge in the person's checkout, and not when they
  live in the working tree (`core.hooksPath=.husky`).
- A git run the daemon killed at its timeout may leave `index.lock`;
  `git_lock.py` removes it only when it was not there before the run, was
  written during it and no other git process runs on the machine, and the
  error says what it did.
- A language server (`lsp_server.py`) runs only when the person's
  `FABRIQUE_LSP_SERVERS` names an allow-listed one; never from a request, a
  project file or an agent. It runs on the host (or under bubblewrap with
  `FABRIQUE_LSP_CONFINE=bwrap`, which `FABRIQUE_SANDBOX_REQUIRED` demands).
- A delivery never touches the person's checkout when the Git workflow is on:
  it commits on `fabrique/task-<id>` in a worktree. A folder that is not a
  repository is delivered with a snapshot that can be undone.
- Task and sprint worktrees live under the repository's git directory
  (`<git dir>/fabrique-worktrees/`). Some tools refuse files under a `.git`
  folder: Vite's default `server.fs.deny` has `**/.git/**`, so Vitest with
  jsdom fails every file there (issue #782). A `container` or `bwrap` run
  mounts the worktree at `/workspace` and is not affected; a `host` run is,
  and its report carries `workdir_under_git_dir: true`, which the Verifier's
  `sandbox` record and the integration's pull request body repeat.
- Forge contact follows the company's `forge_policy` (`none` by default:
  nothing fetched or pushed). Publishing and reading reviews need `publish`.
  The daemon's own `FORGE_POLICY_MAX` caps whatever the backend asks for.
- Git never prompts: no terminal prompt, no askpass, ssh in batch mode. A
  remote that needs interaction fails at once.
- The daemon only fast-forwards: a diverged base is refused with both counts,
  a merge aborts at a conflict with nothing changed, and nothing is pushed by
  a local merge.
- The daemon never opens VCS metadata, a file that may hold secrets or a
  symlink out of the project for the read tools, the map or the graph.
- A file keeps its own line endings, byte order mark and mode (issue #902).
  An edit (the edit tool's or a delivery's `edits`) is matched with `\n`
  endings and no BOM and written back in the file's dominant style, the
  majority rule `git_resolve` applies to a conflict region
  (`line_endings.py`). Whole content is written as sent, since the Verifier's
  `files_written` compares the bytes read back with the sha256 of what the
  backend sent. A file is written in one step (`atomic_write.py`).
- The daemon's state (the originals of edited files, snapshots, the delivery
  journal, the map cache) is private to the person: `0700` folders,
  tightened when they already exist, and `0600` files created exclusively,
  never through a planted symlink (`atomic_write.py`).
- What the daemon says about itself (version, abilities) is a claim, kept under
  `reported_by_daemon`. The backend's liveness comes from heartbeats it
  observed on its own clock. An unknown state is never shown as stopped.
- A daemon outside `SUPPORTED_PROTOCOL` is `incompatible`, with a reason naming
  the side to update, never a generic timeout.
- "Sandbox unavailable" comes from what the container runtime did (no
  container ID in its `--cidfile`, or a container that never started), never
  from the command's exit code or output: a command's own exit 125 is a
  failure (issue #898).
- `vscode-daemon/sandbox.py`, `sandbox_image.py`, `sandbox_cache.py` and
  `run_logs.py` are protected paths: bench grading imports them
  (`scripts/bench/sandbox_grading.py`, threat model
  [`SANDBOX_GRADING_THREAT_MODEL.md`](../archive/design/SANDBOX_GRADING_THREAT_MODEL.md)).

## Components

### The daemon client and liveness

- `workspace_daemon.py`: NATS requests about the person's machine (status,
  browse, inspect, the test-run record), behind `routers/workspace.py`;
  `no_responders(exc)` tells a daemon that is not running (NATS's "no
  responders") from one that did not answer in time.
  `output_tail` keeps the end of a command's output with the end of stdout
  last and most of the room, so stderr's warnings never hide the result.
- `daemon_liveness.py`: heartbeats to `online`, `stale` or `offline`, the
  protocol range check, and `announces(subject, feature)`.
- `daemon_abilities.py`: parses the subjects and fields a daemon announces.
- `workspace_snapshot.py`: read-only views of the repository for prompts and
  for what a deliverable's files really hold.

### Sandbox and images

- `sandbox.py`: the sandbox request for a company (`request_for`, `scope_for`),
  the one a conflicted lock file is regenerated in (`lock_files_request`: the
  network of a dependency install) and the cache reset.
- `stack_image.py`: the project's own sandbox image, built by the daemon from
  fixed templates when `DELIVERY_SANDBOX_IMAGE` is empty.
- `browser_images.py`: picks the browser image for the project's Playwright
  release, or says `unknown`.
- `sandbox_manager.py`, `sandbox_http.py`: the ephemeral pre-QA sandbox
  (Docker or Kubernetes).

### A delivery's commands

- `delivery_commands.py`: the one entry point for install, tests, folder
  commands and the application check. It composes requests and returns
  replies; the loop chooses the commands. `run_tests` asks for the JUnit
  report when the evidence says `test_report: "junit"` (a sprint's
  integration) and keeps the daemon's answer, unparsed, as
  `test_report_reply`; `release/suite_report` decodes and parses it.
- `stack_profiles.py`, `project_profile.py`: how to install, test, lint,
  type-check (`typecheck`: the package's type-check script or `tsc --noEmit`
  with a `tsconfig.json`; mypy when the project configures it) and start a
  project, and build its documentation, detected from the daemon's
  snapshot and overridden by the deployment and the company. Configuration,
  never evidence. `docs_build` is detected with or without a stack
  (`stack_profiles.docs_build`): `mkdocs.yml`, a Sphinx `conf.py` under
  `docs/` or `doc/` (or their `source/`), or `docusaurus.config.*` at the
  root, in `website/` or `docs/`; the site goes to `/tmp`, never into the
  project, and warnings do not fail it. `programs` (the project's entry
  points for `workspace__run_program`) come only from the company's stored
  profile, never from detection or a file in the repository; `resolve`
  carries those that still pass `contracts/programs.validate_programs`.
  A company may add `autofix_commands`: commands that regenerate files from
  the repository, each with the files it writes, run by the platform's
  autofix of a delivery (`loop/delivery_autofix`, issue #782).
- `stack_roots.py`, `folder_commands.py`: a profile per folder in a repository
  with several projects. Which suites run is decided from the daemon's write
  report, never the agent's list. `validate_overrides` also checks the
  profile's `programs` when a Manager saves it (a 422 with the reason).
- `dependency_install.py`: installs when a manifest changed since the last
  successful install, keyed per folder and sandbox mode.
- `run_logs.py`: reads a full log back from the JetStream object store and
  hashes it. `run_log_reader.py`: serves it again (`GET
  /v1/agent_runs/{id}/logs`), checking the bytes streamed against the recorded
  sha256; a byte range is marked unverified.

### The Git workflow

- `git_workflow.py`: the company's workflow, the task's `git` spec
  (`task_spec`: branch, base, `forge_policy`, the done prerequisites'
  branches; the tools' worktree is prepared from it before the first turn,
  [design](../design/first-attempt-in-task-worktree.md)), the delivery's
  (`delivery_spec`, with the commit message), and `record_reply`. It is set from what `workspace.inspect`
  observed: on only for a repository.
- `branch_view.py`: what a task's branch changes against its base, for QA,
  from `workspace.git.diff`.

### The daemon (`vscode-daemon/`)

Dependencies are `nats-py` and `nkeys`, locked with hashes in
`requirements.txt` and installed with `--require-hashes`.

- Core: `daemon.py` (the subject handlers), `nats_connect.py` (credentials,
  TLS, waits for the backend's streams), `nats_scope.py` (namespaced stream
  names), `operator_limits.py` (what the operator allows, checked before every
  handler), `daemon_status.py` and `abilities.py` (status, heartbeat, announced
  abilities), `host_folders.py` (folder picker and `workspace.inspect`).
- Delivery: `delivery.py`, `file_edits.py` (SEARCH/REPLACE edits, syntax check
  before writing), `line_endings.py` (a file's line endings and BOM kept
  through an edit, ported from DeepSeek Harness's `file-operations`, MIT),
  `atomic_write.py` (one writer for the person's files and the daemon's
  state: a sibling opened with `O_EXCL`/`O_NOFOLLOW`, the mode carried,
  renamed over the target, tried again up to 8 times on a transient Windows
  `EACCES`/`EBUSY`/`EPERM`; private `0700`/`0600` state; ported from DeepSeek
  Harness's `atomic-write`, MIT), `file_diff.py`, `file_hash.py` (`workspace.hash`),
  `delivery_snapshot.py` (snapshots and `workspace.undo`; a file already
  back to its bytes from before the delivery is `unchanged`, not a conflict,
  #774), `git_commit.py`
  (`workspace.git.commit`: named files committed as they are on disk on a
  `fabrique/task-<id>` branch, the platform's autofix, #782), `git_resolve.py`
  (`workspace.git.resolve`: a sprint merge conflict, or a task branch brought
  up to date with another task's (`update_from`, under the project's lock,
  the `task_branch` feature), resolved with the whole
  text of each conflicted file, committed only when no marker is left, each
  file parses, the text outside the conflict regions is git's merge byte for
  byte, no test either side holds is lost and every line both branches added
  is kept; lines the resolver names as dropped, with a reason, are matched
  against what was lost and, when every check else holds, the resolution is
  `held` for a person and nothing is committed; a person's `accept` commits
  a held one only when it drops exactly the lines accepted, with a
  `Fabrique-Accepted-By:` trailer (and, for a person's edit of it,
  `accept.edited`, a claim checked the same way, `Fabrique-Edited-By:`);
  otherwise aborted and nothing
  written, #781; the checks are in `git_resolve_checks.py`, the JS and TS
  test inventory in `js_test_scan.py` (comments and strings skipped, tests
  named by suite and counted, `unverifiable` refused); line endings are kept
  as git wrote them; `conflict_stages`
  gives base, ours and theirs, which the integration's conflict report carries
  as `stages`), `git_overlap.py`
  (`workspace.git.overlap`: per other task branch, whether merging it with a
  task branch would conflict and in which files, and the files both changed,
  by `git merge-tree --write-tree` with no worktree, ref or checkout touched;
  `unverifiable` with a git older than 2.38, #781), `git_auto_resolve.py`
  (the deterministic resolvers the sprint integration tries before reporting a
  conflict: identical sides, union of `changelog.d/` lines, JSON merged key by
  key; committed only when every conflicted file of the merge resolves and
  passes `git_resolve`'s checks, except the outside-the-regions comparison: a
  `union-json` file may be written again as `json.dumps` writes it, and its
  own check is the merged document, PROTOCOL.md §5.13; when no rule applies,
  the resolution `git rerere` recorded for the same hunk, read as a claim:
  every check of `git_resolve`, the outside-the-regions comparison included,
  and no line of its own), `git_rerere.py` (records the resolutions the daemon
  verified and committed, replays them through `git_auto_resolve`; La
  Fabrique's merges run with `rerere.enabled=false`, so git never replays on
  its own; no structured merge: Mergiraf is GPL-3.0, outside the licence
  policy), `lock_files.py` and `lock_regen.py` (issue #1014, PROTOCOL.md
  §5.21: a conflicted `package-lock.json`, `poetry.lock` or `uv.lock` written
  again by its package manager once the merge's other files are resolved, in
  the sandbox and never on the host, on a copy of the merged tree in which
  only the lock file may change; any other lock file, or a failure, is a
  person's with the reason), `merge_mark.py` (a merge the daemon started is
  marked in the worktree's git dir: a stopped daemon's is dropped, a person's
  in progress refuses the request, unchanged), `delivery_journal.py`
  (a queued delivery applied once), `project_lock.py` (one writer per project).
- Execution: `command_policy.py`, `shell_exec.py`, `host_process.py` (host
  runs: the scrubbed environment, the process tree; ported in part from
  DeepSeek Harness, MIT), `exit_cleanup.py` (what to end when the daemon
  stops), `daemon_stop.py` (the order of a stop), `sandbox.py`,
  `sandbox_image.py` (which image ran, by content ID), `sandbox_cache.py`
  (per-project cache and environment volumes, quarantine), `stack_image.py`,
  `win_job.py` (Windows process trees), `run_logs.py` (full logs to the object
  store), `program_run.py` (a declared program, `sandbox.purpose: program`,
  PROTOCOL.md §5.12: container only, network off, the worktree read-only, a
  per-run `/artifacts` under `FABRIQUE_ARTIFACTS_ROOT` with a free-space
  floor and a one-second size watch that kills the run, limits capped by
  `FABRIQUE_PROGRAM_MAX_*`, a manifest of each artifact's sha256 read back,
  symlinks listed and never followed; it parses no metric),
  `junit_report.py` (`test_report` on `workspace.execute`, PROTOCOL.md §5.15:
  pytest's JUnit report at a path the daemon names, through
  `PYTEST_ADDOPTS` with a POSIX shell only; read back without following a
  link, at most 16 MiB, removed after the run, and sent gzip-compressed and
  base64-encoded, never parsed or hashed by the daemon).
- Application check: `app_run.py` (`workspace.app.check`), `security_probe.py`,
  `browser_probe.py`, `playwright_pin.py`, the browser image in `images/browser/`.
- Git: `git_boundary.py` (which repository and configuration host git uses,
  and what a sandbox may not write), `git_workspace.py` (worktrees, `run_git`), `git_lock.py` (the
  `index.lock` a timed-out run left), `git_base.py` (where a branch
  starts), `git_env.py` (never a prompt), `git_local.py`, `git_sync.py`
  (fast-forward the person's base), `git_read_at.py` (files at the base's
  head; with `worktree`, `worktree_read.py`: the working tree's bytes), `git_diff.py`, `git_view.py` (the agents' read-only views on
  `workspace.git.diff`: status, changed, one path's diff, log, and blame of
  a line range without names or e-mails; PROTOCOL.md §5.6), `local_merge.py`, `sprint_integration.py`,
  `platform_reviews.py` (`workspace.git.reviews`, PROTOCOL.md §5.18, issue
  #920: a request's comments with the person's `gh`/`glab`; on GitHub the
  line comments as review threads through `gh api graphql`, with the thread's
  `resolved` and `outdated` state, an outdated one at the line and commit it
  was written on, and the author's `author_type`; REST as before when that
  read fails; GitLab sends `resolved` only), `forge_gate.py`, `git_audit_tag.py`
  (`workspace.git.tag`, PROTOCOL.md §5.14, issue #830: the audit chain's head
  as an annotated tag `fabrique/audit/<seq>` signed with the SSH key the
  person's git config names in `fabrique.auditSigningKey`, and only that key;
  only a canonical anchor statement whose number is the tag's is signed; a tag
  is never moved, replaced, deleted or pushed, and a number below the highest
  one already there is `behind`; without the key, `not_configured`; the reply
  carries the tag object's bytes, which the backend hashes and verifies).
- Owner actions: `self_host_checkout.py` (`workspace.self_host.checkout`, PROTOCOL.md §5.9): the self-hosting snapshot copied from this machine's `FABRIQUE_SELF_HOST_SOURCE` into a folder named by the request under its `FABRIQUE_SELF_HOST_ROOT`, an earlier snapshot refreshed when the source has moved on ([design](../design/owner-actions.md)). `self_host_git.py` (`workspace.self_host.git`, `.land`, `.push`, PROTOCOL.md §5.11): read-only views of that source (branches, a land's preview, origin, a push's preview after a fetch, the commits naming an issue), `scripts/land.sh <branch>` as an argument list with `LAND_OWNER=1` only when the request asks, and a fast-forward push of the previewed `main` and land.sh's notes with this machine's own credentials, never forced.
- Tools and producers: `workspace_read.py`, `document_text.py` (a DOCX's
  text for `workspace.read` with `extract: "text"`, standard library only, no
  DTD accepted; PDF refused for now; PROTOCOL.md §5.8), `workspace_edit.py`,
  `workspace_move.py` (move lines, delete an emptied file; a delivery's
  `delete` entry, committed and undone like a write; PROTOCOL.md §5.1.4),
  `workspace_tree.py` (rename a whole file, the same bytes read back before
  the original goes and never over an existing file; delete a folder holding
  nothing but what the session created, never following a symlink; a
  delivery's `delete_folder` entry, taken last, removed only while empty and
  made again by an undo; PROTOCOL.md §5.1.6, issue #832), `repo_map.py`,
  `agent_instructions.py` (`workspace.instructions`, PROTOCOL.md §5.17: the
  project's `AGENTS.md` / `CLAUDE.md` chain and `.local` overlays from the
  root down to the folders a task names, deduplicated per folder, the most
  specific kept first within a byte budget, each with the sha256 of the bytes
  read; never above the root, through a symlink out or into a skipped or
  secret folder; see [loop](loop.md), `worker/project_instructions`),
  `code_graph.py`, `code_lookup.py` (definition and references lookups on
  `workspace.related`, PROTOCOL.md §5.7), `lsp_lookup.py`, `lsp_server.py`
  and `lsp_wire.py` (the same lookups, and hover, from a language server the
  person configured in `FABRIQUE_LSP_SERVERS`, off by default, announced as
  the `lsp` feature: an allow-listed executable already installed, started
  by the daemon without a shell, with a scrubbed environment, bounded in
  number, time and message size, shut down when idle, read-only (no edit,
  code action or command), optionally under bubblewrap; locations outside
  the project dropped; PROTOCOL.md §5.16, issue #893, threat model
  [`lsp-code-lookup-threat-model.md`](../design/lsp-code-lookup-threat-model.md);
  ported from DeepSeek Harness's `packages/lsp`, MIT), `project_facts.py` and
  `manifest_deps.py` (the API surface, the configuration variables and the
  manifests' dependencies, read statically for the same subject's
  `api_surface`, `config_vars` and `dependencies` lookups, each announced
  apart; no `.env` file read, no server started; PROTOCOL.md §5.10),
  `signatures.py` (see
  [tools](tools.md)); `console_run.py`
  (see [producers](producers.md); with `private_git: false` it prepares the
  task's worktree for the Developer's tools, keeping git's pointer,
  PROTOCOL.md §5.1.5; `workspace.git.prepare` does the same on a subject of
  its own and never makes a private repository, PROTOCOL.md §5.1.7).

## See also

- The protocol, its subjects and refusal codes: [`PROTOCOL.md`](../../vscode-daemon/protocol/PROTOCOL.md).
- The execution environment and what was taken from AixleHQ/flow: [`EXECUTION_ENVIRONMENT.md`](../archive/design/EXECUTION_ENVIRONMENT.md).
- Sandbox, command policy, stack profiles, application check and the daemon's settings: [configuration](../CONFIGURATION.md).
- Publishing, local merge, integration and undo: [release](release.md).
- How the context was moved into its folder: [the migration record](../architecture/MIGRATION.md#step-6-workspace).
