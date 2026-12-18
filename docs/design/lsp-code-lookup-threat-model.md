# Threat model: language-server code navigation in the workspace daemon

Status: draft, by an agent; a person reviews it before it guides more work ·
Issue: #893 · SDL practice 3 (STRIDE) · Boundaries from
`.claude/skills/threat-model/reference.md`

## What is built

The workspace daemon can answer the agents' `workspace__definition` and
`workspace__references` (and a hover) from a language server instead of the
code graph's name matching (`vscode-daemon/lsp_server.py`, `lsp_lookup.py`,
`lsp_wire.py`; `backend/app/services/tools/lsp_navigation.py`; PROTOCOL.md
§5.16). An agent's tool call triggers it; the person running the daemon
turns it on per language with `FABRIQUE_LSP_SERVERS`. The daemon starts the
server as a child process, talks JSON-RPC over its stdin and stdout, and
returns project-relative paths, line ranges, one line of each file and a
hover text. Nothing is written to the project.

## Assets

- The person's machine and files: the server is a new process the daemon
  starts on the host (a new process boundary, B3-L below).
- The daemon's secrets: NATS credentials, provider keys in its environment,
  git credentials in the person's home.
- Files outside the project and files that may hold secrets.
- The evidence: an LSP answer must never become an observation the Verifier
  judges.
- Availability: the person's memory and CPU, the daemon's request threads.

## Data flow and trust boundaries

```
agent tool call ─B5─> backend (lsp_navigation) ─B2 NATS workspace.related──> daemon (lsp_lookup)
                                                                                │  reads the queried file (B3)
                                                                                ▼
                       person's FABRIQUE_LSP_SERVERS ──> lsp_server ──B3-L stdio JSON-RPC──> language server process
                                                                                │  (host, or bwrap: fs read-only, no network)
                                                                                ▼
                                                  reads the project and its toolchain (pyright, tsserver)
reply: paths, ranges, snippets, hover ─B2─> backend ─redacted text─> model (B4)
```

**B3-L, new:** the daemon and a language-server process it starts. A
boundary because the server is third-party code that parses files an agent
wrote, may itself run code the project ships (the TypeScript in
`node_modules`), and runs outside the sandbox the tests run in: a language
server needs the toolchain the person installed, which the test container
does not have. Its answers are untrusted input to the daemon.

## Threats

| ID | Boundary | STRIDE | Threat | L | I | Severity | Mitigation |
|---|---|---|---|---|---|---|---|
| T1 | B5→B3-L | E | An agent, a request or a project file chooses the command the daemon runs (a `pyrightconfig.json`, a `.vscode/settings.json`, a request field) | M | H | Critical | New: the command comes only from the daemon's environment (`lsp_server.settings`), must be one executable whose name is allow-listed per language, runs with the fixed `--stdio`, no shell, and is refused when it (symlinks resolved) lies inside the project. Tests: `test_only_allow_listed_executables_run`, `test_bad_settings_serve_nothing`, `test_a_server_inside_the_project_is_refused`. |
| T2 | B3-L | E | The server runs code from the project: `typescript-language-server` prefers the project's own `node_modules/typescript`; automatic typings acquisition runs npm; rust-analyzer runs `build.rs` and proc macros; gopls runs `go list` (and may download); pylsp's jedi imports compiled modules | M | H | Critical | New: only `pyright-langserver`, `basedpyright-langserver` and `typescript-language-server` are allowed; TypeScript needs `tsserver_path` outside the project, passed as `tsserver.path`, with typings acquisition off; `PATH` entries inside the project are removed; `FABRIQUE_LSP_CONFINE=bwrap` gives a read-only file system without network. The others are left out on purpose (below). Test: `test_typescript_needs_a_typescript_outside_the_project`. |
| T3 | B3-L | E | Agent-written code in a `host` test run drops a fake `pyright-langserver` in `~/.local/bin`, which the daemon later finds on `PATH` | L | M | Medium | Existing: a `host` run already has the person's privileges, so this grants nothing new. New: the documentation recommends an absolute command; `FABRIQUE_SANDBOX_REQUIRED` makes the daemon demand bwrap for the server. |
| T4 | B3-L | I | The server process reads the daemon's secrets from its environment and leaks them through its answers | M | H | High | New: the environment is a short allow-list (`SAFE_ENV`: home, locale, temp, Windows system names) and a filtered `PATH`; no NATS, provider, `FABRIQUE_*` variable reaches it. Test: `test_the_server_gets_a_scrubbed_environment`. |
| T5 | B3-L→B2 | I | An answer names a file outside the project (an absolute URI, `..`, a symlink out, a `.env`, `node_modules`), and its line goes to the backend and a provider | M | H | High | New: each `file:` URI is resolved and kept only inside the project, outside skipped and hidden folders and not `is_sensitive`; the rest are counted in `dropped`, never shown; a non-`file` scheme or a remote host is dropped. Snippets are one line, 200 characters, redacted by the backend. Test: `test_locations_outside_the_project_are_dropped`. |
| T6 | B3-L→B2 | I | Hover text carries text from outside the project (a docstring of a library, a path configured in `extraPaths`) | L | L | Low | New: hover bounded to 2,000 characters, redacted by the backend (`context_read.redact_secrets`). Residual, accepted: hover may quote the person's installed libraries. |
| T7 | B3-L | T | The server changes the project: `workspace/applyEdit`, `workspace/executeCommand`, code actions | M | H | High | New: the client advertises no edit, command or code action; answers `workspace/applyEdit` with an error and every unknown request with "method not found"; the daemon writes nothing from an answer; bwrap mounts everything read-only. Test: `test_the_server_cannot_edit_or_run_commands`. Residual in `host` mode: the process itself has the person's write access (see residual risks). |
| T8 | B3-L | D | Too many servers, a server that never answers, a flood of bytes, a huge file, an idle server kept forever | M | M | Medium | New: `FABRIQUE_LSP_MAX_SERVERS` (LRU idle eviction, `busy` when all are in use), start-up and request deadlines with `$/cancelRequest` then the process tree killed, 4 MiB per message and 64 KiB headers, 2 MiB queried files, one query at a time per server, idle shutdown, stop on the daemon's exit; servers exit with their stdin. Tests: `test_a_hung_request_times_out_and_the_server_is_stopped`, `test_the_number_of_servers_is_bounded`, `test_a_broken_stream_is_refused`. Residual: a server's own memory is not capped (bubblewrap has no limit). |
| T9 | B2 | S | Someone on the bus sends `workspace.related` with `lookup.source` to start servers | L | M | Low | Existing: only the backend may publish requests (`scripts/nats_config.py`). New: a request can only pick a configured language by the file's extension; paths are validated (400 for absolute, `..`, folders; 403 for secret files). Test: `test_malformed_requests_are_refused`. |
| T10 | B5 | T/R | The model's reading of an LSP answer becomes evidence, or nobody can tell which source answered | L | M | Medium | New: the answer is context only; no Verifier check reads it; the turn's observation records `source` (`lsp` or `graph`), `server`, the files with the sha256 the daemon read and `dropped`, and the text names the source. Tests in `backend/tests/test_workspace_navigation.py`. |
| T11 | B2 | D/T | An older daemon, or one without a server, is read as "no definition" | M | L | Low | New: announced as the `lsp` feature only while a server is usable; every state but `ok` falls back to the graph and says why. Fixture `a-language-server-lookup-without-a-server.json`. |

## Tests that prove the mitigations

`vscode-daemon/tests/test_lsp_lookup.py` runs a fake server
(`fake_lsp_server.py`) started through an allow-listed name: the allow-list,
the settings errors, the sandbox floor and deny list, the scrubbed
environment, the refused edits and commands, the dropped locations
(outside, symlink, `.env`, `node_modules`, non-`file` URI), the deadline,
the broken stream and the server bound. `backend/tests/test_workspace_navigation.py`
covers the fallback, the source in the text and the redaction.

## Left out, and why

- **rust-analyzer, gopls, clangd, pylsp, jdtls** are not allow-listed: each
  builds or runs project code (build scripts, proc macros, `go list`,
  `compile_commands.json` commands, compiled-module imports, Gradle) or
  fetches dependencies. Adding one needs its own review.
- **Rename, code actions, formatting, diagnostics, `workspace/symbol`,
  implementations:** mutations, or answers with other schemas and freshness
  rules (DeepSeek Harness leaves the same ones out).
- **A server inside the test container:** the container has no language
  server and no network to install one; the daemon installs nothing.

## Residual risks

- In `host` mode (no `FABRIQUE_LSP_CONFINE`), the server runs with the
  person's privileges and parses agent-written files: a parser bug in the
  server is reachable by an agent. Accepted by the person who turns it on;
  `FABRIQUE_LSP_CONFINE=bwrap` (Linux) narrows it, and the daemon demands it
  when `FABRIQUE_SANDBOX_REQUIRED` is set. Owner to accept (`sdl-program`).
- pyright starts the `python` it finds on the scrubbed `PATH` to learn its
  search paths: the person's interpreter, never one inside the project.
- A server's memory use is not bounded by the daemon.

## Open questions

- Should `FABRIQUE_LSP_CONFINE` default to `bwrap` where bubblewrap exists?
  (Decided for now by NIST SP 800-53 CM-7, least functionality: off by
  default and opt-in, so nothing new runs until the person asks.)
- Does a pyright `venvPath`/`venv` in the project make it run that
  environment's interpreter in some versions? Not observed; bwrap removes
  the network either way.
