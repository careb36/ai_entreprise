# The tasks around a task, in its related code

This is the fifth slice of issue #438. The earlier slices are recorded in
[`archive/design/CODE_GRAPH.md`](../archive/design/CODE_GRAPH.md) (slices 1
and 2), [`code-graph-context.md`](code-graph-context.md) (slice 3) and
[`code-graph-edges.md`](code-graph-edges.md) (slice 4).

What was already built:

- the graph is stored, Postgres by default and Neo4j only when chosen
  (`CODE_GRAPH_STORE=neo4j` while `NEO4J_ENABLED` is on), with the on-demand
  `workspace.related` walk when nothing is stored;
- the code edges (`defines`, `references`) come only from the daemon's
  parse, `touched` only from the daemon's report of a run's writes;
- `implements` and `depends_on` (from the architecture, the plan and the
  confirmed relations) and `verified` / `refuted` (from the Verifier's
  records) are stored as rows, each with its source, and `around` reads
  them by ref. No prompt read them.

This slice is the first reader in the prompt. The module is
`services/tools/code_graph_tasks.py`, described in
[tools](../contexts/tools.md).

## What the Developer sees

The `## Related code` section ends with one more part:

```
### Tasks around this one
Which tasks cover the same criteria and which this one waits for is the
plan's claim, as recorded at the last sync (2026-12-16 10:04 UTC). Each
verdict is the Verifier's record of that task's latest run, about its own
delivery, not about this task.
Tasks that cover the same criteria:
- task 31 "Orders" (REQ-1): latest run refuted — its delivery did not hold
- task 28 "Cart" (REQ-1.1): latest run verified
Tasks this one depends on:
- task 24 "Schema": no run yet
```

- **Same criteria.** The other tasks whose `implements` edges reach one of
  this task's criteria, or the whole requirement a criterion belongs to
  (`REQ-1` for `REQ-1.2`, the same rule the architecture seeds use), most
  shared criteria first, then the newest; at most six.
- **Depends on.** The tasks this one's `depends_on` edges reach, from the
  plan or a confirmed `blocked_by`; at most four.
- **Verdict.** The verdict the Verifier recorded on each task's latest
  task-worker run: `verified`, `refuted` (marked), `unverifiable`, no
  verdict yet, or no run yet.
- **Only the company's tasks.** A task id whose task is not the company's
  is dropped, whatever an edge says.

It comes last in the section, so the `CODE_GRAPH_MAX_CHARS` cut drops it
first, and the section stays at priority 3 in the prompt budget (#443). It
is added only when the section is: with no related code the prompt is what
it was. The section's outcome on the run's prompt measure gains `tasks`:
where the edges were read (`stored` or `records`), how many tasks were found
on each list before the caps, and whether the cut left the part in
(`shown`).

## Decisions

- **Stored edges first, the records when none are stored for the task.**
  The part reads the stored `plan` and `task_relations` edges of the
  company's project folder (a task's worktree is never stored, so the
  project folder is asked whichever folder the task works in). When the
  store is off, the folder has none, the task was planned after the last
  sync, or the store cannot be read, the same builders
  (`code_graph_edges.plan_edges`, `relation_edges`) run over the same
  bounded records and answer `edges` the way a store does. The text says
  which: "as recorded at the last sync" or "as the plan holds it now".
  This keeps the issue's rule that the graph works without Neo4j, and
  without any store at all.
- **Verdicts from the Verifier's records, not from the verdict edges.** The
  stored `verified` / `refuted` edges are keyed by file and run, and no edge
  ties a task to its runs; the edges also lag the records by one sync. The
  part reads the latest run of each named task (`AgentRun`, `task-<id>`) and
  that run's latest `Verification`, the same records the verdict edges copy.
  No new edge kind and no new source were needed.
- **No migration, no new table, no daemon change.** The edges are the
  fourth slice's rows.
- **A switch for the measurement.** `CODE_GRAPH_TASK_EDGES` (on by default)
  leaves the part out when off, so the section is byte-identical to the
  fourth slice's. The fourth slice held the prompt back until the bench had
  measured the section (#316, #443); the switch lets the bench compare the
  two prompts on the same reference specifications instead of mixing two
  changes in one result. This is the controlled comparison of a change
  behind a flag that Google's *Site Reliability Workbook* (ch. 16,
  "Canarying Releases") describes.

## Rules it keeps

- **Context, never evidence.** The Verifier reads none of it. A verdict is
  copied, never made here, and the text says it is about that task's own
  delivery.
- **Claims and observations apart.** Which tasks cover what and which wait
  for which is the plan's claim (a PO's or a person's, or a confirmed
  relation); the verdict is the Verifier's observation. The note under the
  heading names each, and the outcome keeps the counts, never the verdicts,
  beside the section.
- **Agent claims never become edges.** Every edge read here was written by
  `record_edges` from the plan, the confirmed relations and the Verifier's
  records; nothing a producer reported about its own work is read.
- **Traceability.** A task is shown beside the tasks that trace to the same
  requirement, the forward and backward traceability of ISO/IEC/IEEE
  29148:2018 (§5.2.8), and with each edge's provenance stated, as W3C
  PROV-DM's `wasDerivedFrom` (the fourth slice's rule).

## What was studied

- **Aider's repository map** (Apache-2.0). It fits ranked context into a
  token budget and drops what ranks lowest. Taken: the new part is the
  lowest-ranked of the section and the first to go at the cap.
- **Sourcegraph SCIP.** An index read by symbol and document. Nothing new
  taken; the read by ref (`around`) already follows it.
- **Kiro.** Its `tasks.md` names the requirements each task implements.
  Taken in the fourth slice (the `implements` edge); here the edge is read
  back to name the tasks on the same requirement.
- **OpenHands and SWE-agent.** Their retrieval starts from the issue text
  and the repository; neither reads other tasks' outcomes. Nothing taken.
- **GitHub Copilot coding agent, OpenAI Codex (cloud), Devin, Factory.**
  None publishes how it shows related work items to the model, so nothing
  was taken.

No code was taken from any of them.

## Later

- **The bench.** Measure the section with and without the part
  (`CODE_GRAPH_TASK_EDGES`), on prompt tokens and rework, before deciding
  whether it stays on by default. Not in this slice.
- **The tasks that depend on this one.** The reverse `depends_on` edges,
  the tasks a change here could hold up.
- **Earlier runs on a file from the edges.** The `Recent runs` part could
  read the stored `touched` and verdict edges instead of scanning the
  latest runs.
