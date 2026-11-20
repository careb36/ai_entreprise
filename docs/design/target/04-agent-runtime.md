# 04. Agent runtime: one agent with a computer

Part of the [target architecture](README.md). Owners: `loop` (the run),
`tools` (what the model may call), `producers` (other producers),
`models` (which model, which budget).

## Problem

- **Eight rounds, then a forced answer.** `DEVELOPER_TOOL_ROUNDS=8`
  (`config.py:205`); after the last round `chat_with_tools` adds
  `ROUNDS_EXHAUSTED_NOTE` and calls once more **without tools**
  (`services/tools/mcp_tools.py:45`, `:334-338`). Task 17's agent wrote: "I
  could not finish re-reading every file before the budget ran out".
- **Reading is expensive.** `read` returns 100 lines
  (`vscode-daemon/workspace_read.py:54-59`), results are cut at 4000 chars
  (`MCP_RESULT_MAX_CHARS`), and results older than 3 rounds shrink to one
  line (`tool_history.py`, `TOOL_HISTORY_KEEP_ROUNDS=3`), so the agent
  re-reads what it already read, spending rounds.
- **No shell, and tests only when the switch is on.** `run_tests` is offered
  only when a test command is detected, which needs `DELIVERY_TESTS_ENABLED`
  (`developer_tools.py:160`, `:437`); there is no general shell.
- **Edits are staged, then re-sent whole.** `workspace.edit` edits a working
  copy; at the end the daemon restores the originals and the final texts go
  through `workspace.generate` (`workspace_edits.py:97-153`). Rework
  instructions ask for "every file in full" (`worker/review.py:293`).
- **Many calls per task.** An Architect consult on any rework or design
  keyword (`orchestration_metrics.py:374-412`), the Developer (1-9 calls),
  QA, the ScrumMaster on a block. The repository map is computed twice per
  task (`execute.py:145`, `:399`).
- **Tool calls live on the verification, not the run.** `tool_calls`,
  `prompt_sections`, `routing` are written to `Verification.evidence`
  (`worker/record.py:105-126`); the run's own record is its final text.
- **Model calls are not tied to a run.** Each turn is a chained audit row
  linked by `interaction_id='task-<id>'`; runs get their turns by time
  (`services/models/run_cost.py:21-25`).

## Design

### The run

```
claim task ─► start work sandbox ─► agent loop ─────────────────► stop ─► commit ─► verify ([01])
                                       │  ▲
                                       ▼  │ observation
                                    tool call (shell, read, edit, run_checks, …)
```

The agent loop (`services/loop/worker/execute.py`, rewritten around
`services/tools/agent_loop.py`):

1. **System prompt** from the profile (below), the task contract with its
   checks ([03](03-planning.md)), the repository map, the knowledge
   retrieved for the task ([07](07-learning.md)), and, on rework, the
   refuting checks or findings ([05](05-acceptance.md)).
2. **Loop** until the agent calls `finish`, or the budget ends:
   - the model returns tool calls; each runs and its observation is
     appended (and recorded, below);
   - the agent is expected to run `run_checks` before `finish`; a `finish`
     without a passing `run_checks` in the last N actions gets one reminder
     observation, not a refusal (the platform's verification decides
     anyway).
3. **Budget** by tokens and wall-clock: `RUN_TOKEN_BUDGET` (default 400k
   input+output) and `RUN_WALL_SECONDS` (default 1800). At 80% the agent
   gets a "wrap up" observation; at 100% the loop stops, the branch keeps
   what was edited, and the run ends as `budget_exhausted` (a rework
   counts it; nothing is forced out of a model without tools).
4. **Commit**: the edits are already in the worktree; the daemon commits
   them on `fabrique/task-<id>` (`workspace.generate` with only the git
   spec, or a new `workspace.git.commit`), and replies with the commit sha:
   the observation the Verifier starts from.

### Tools

| Tool | What | Limits |
|---|---|---|
| `shell` | Run a command in the work sandbox ([02](02-sandbox.md)) | policy from the stack profile; timeout per command 300 s; output tail 8000 chars, full log stored |
| `read` | Read a file or a range | 400 lines / 32 KiB per call |
| `search` | ripgrep over the worktree | 100 matches |
| `edit` | Replace a range or a search/replace block in one file; reply shows the changed region with line numbers and a syntax check result | — |
| `create` | Write a new file | path inside the worktree |
| `run_checks` | Run the task's checks ([03](03-planning.md)) in the work sandbox | the same steps the verification will run; the result is a claim |
| `repo_map` | The ranked map of definitions (`workspace.map`, exists) | 3000 chars |
| `knowledge` | Search the company's knowledge ([07](07-learning.md)) | 5 hits |
| `finish` | End the run with a summary for the person | the summary is the agent's claim |
| company MCP tools | As today (`services/tools/mcp_*`) | as today |

`shell` subsumes `list`, `find_file` and the narrowed `run_tests`; `read`
and `search` stay as tools because they are cheaper and safer than shell
equivalents and their observations are structured.

### History

Observations are kept whole for the last `HISTORY_KEEP` turns (default 6);
older turns are **condensed** by a summariser call into a running note of
what was read (paths and what mattered), what was changed, what failed
(OpenHands' condenser). The note replaces the one-line stubs of
`tool_history.py`. Condensation runs when the context passes
`CONDENSE_AT` (default 60% of the model's window).

### Profiles

A profile replaces the persona: `{system_prompt, tools, capabilities,
model_preference, reviewer: bool}`, stored as data (`services/contracts/
roles.py` grows to hold it). Developer, BackendDeveloper,
FrontendDeveloper, DevOps, DataEngineer, QA (acceptance tests), TechWriter,
Designer are profiles of the same loop with different tools and paths
([03](03-planning.md), capabilities table). PO and Architect act at
planning ([03](03-planning.md)); the Architect is consulted during a run
only when the agent calls `consult_architect` (a tool, counted in the
budget), not on every rework.

### The trajectory is the record

Every model turn and every tool call is an event of the run, written as it
happens:

| Table `run_events` | |
|---|---|
| `run_id`, `seq` | order within the run |
| `kind` | `model_turn`, `tool_call`, `observation`, `condensed`, `budget`, `finish` |
| `payload` | the call's arguments, the observation's tail and sha256, tokens, duration |
| `full_log` | object id in the run-log store for long outputs |
| `prev_hash`, `chain_hash` | the same chaining as `task_events` (`task_events.py:190-219`) |

- The audit row per model turn (`orchestration_metrics.record_agent_turn`)
  gains `run_id`, ending the time-based attribution.
- `tool_calls` and `prompt_sections` move from `Verification.evidence` to
  the run; the Verifier reads them from the run (it is still given them as
  data).
- The UI's run view is a replay of `run_events` (Devin's session replay).

### Other producers

A console producer (Claude Code, Codex, Gemini CLI, Cursor agent;
`console_clis.py:33-52`) runs in the same work sandbox: its CLI installed in
the stack image when the company enables it, its command the only one the
policy allows, network on for its provider host only. Its result enters
the same commit → verify path; its own transcript, if it gives one, is
stored as the run's claim. An external agent's pull request enters as a
run with `producer` set, through the existing ingestion, and meets the same
verification.

### Models

- Model choice per profile stays in `services/models/model_routing.py`,
  with measured data feeding it ([07](07-learning.md)).
- `max_tokens` is set per turn from the remaining budget (today none is
  sent, `llm_proxy_client.py:141`).
- The proxy's `served_model`, `provider`, tokens per turn are recorded on
  `run_events` (the observation of which model ran).

## Data model

- `run_events` (new), as above.
- `audit_log.details.run_id` on model-turn rows.
- Profiles: data in `contracts/roles.py`, no table.

## Invariants and their tests

| Invariant | Test |
|---|---|
| No model call is made without tools to force an answer | `test_agent_loop.py::test_budget_end_stops_without_a_toolless_call` |
| Every tool call and model turn of a run is a chained `run_events` row | `test_agent_loop.py::test_trajectory_is_complete_and_chained` |
| Every model-turn audit row names its run | `test_agent_loop.py::test_turns_carry_run_id` |
| The agent's `run_checks` result never reaches `tests_run` | `test_verification_required.py::test_self_test_is_a_claim` ([01](01-verification.md)) |
| A profile's tools match its capabilities | `test_profiles.py` |
| Rework instructions never ask for whole files | `test_rework_brief.py` |

## Migration

Phase 2 of [09](09-migration.md). Steps: larger read window and token
budget on the current loop (small, immediate), then `shell` and `run_checks`
with the work sandbox, then condensation, then `run_events` and the replay.

## Risks

- **A shell is a bigger surface.** It lives inside the container with no
  capabilities, no network, a policy and limits ([02](02-sandbox.md),
  [10](10-threats.md)).
- **Longer runs cost more per run.** Fewer runs per accepted task is the
  measure ([07](07-learning.md)); the budget caps the worst case.
- **The condenser can lose a detail.** The full observations stay in
  `run_events`; the agent can re-read any file.
