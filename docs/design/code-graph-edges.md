# The code graph's edges from records

This is the fourth slice of issue #438. The earlier slices are recorded in
[`archive/design/CODE_GRAPH.md`](../archive/design/CODE_GRAPH.md) (slices 1
and 2) and [`code-graph-context.md`](code-graph-context.md) (slice 3).

What was already built:

- the daemon's parse, stored per company and project folder and keyed by
  sha256, in Postgres, or in Neo4j when that is turned on;
- the `code_graph_edges` table, which held three kinds of edge: `implements`
  and `depends_on` from the approved architecture, and `verified` from the
  Verifier's records.

This slice adds the other edges the issue names and a way to read them. The
module is `services/tools/code_graph_edges.py`, described in
[tools](../contexts/tools.md).

## What it stores

Every edge is a row with its `source` and the record it was copied from
(`source_ref`). `models/code_graph.EDGE_SOURCES` says whether each source is
a claim or an observation. Two sources never share a row, even when they
state the same edge.

| Kind | From → to | Source | Class | Copied from |
|---|---|---|---|---|
| `implements` | module → requirement, module → file | `architecture` | claim | the approved architecture (built before) |
| `depends_on` | module → module | `architecture` | claim | the approved architecture (built before) |
| `implements` | task → criterion (`requirement:REQ-1.2`) | `plan` | claim | the task's `covers` |
| `depends_on` | task → task | `plan` | claim | the task's `depends_on`, which dispatch reads |
| `depends_on` | task → task | `task_relations` | claim | a confirmed `blocked_by` relation, across sprints too |
| `touched` | run → file | `workspace` | observation | the daemon's `workspace_writes` on the run's latest report |
| `verified` | file → run | `verification` | observation | the run's latest verdict, with the report's sha256 (built before) |
| `refuted` | file → run | `verification` | observation | the same, for a refuted run |

Some rules behind the table:

- **Edges are replaced, not added to.** After each background sync,
  `record_edges` replaces every source's edges for the folder with what the
  records say now. A task that is re-planned, a relation that is removed, or
  a run that is verified again changes the edges at the next sync.
- **Bounded.** At most the company's latest 1,000 tasks and 1,000 confirmed
  relations, and the latest 200 task-worker runs (`touched.SCAN_RUNS`, the
  same bound the evidence context's readers use).
- **An `unverifiable` run has no verdict edge.** Nothing was observed either
  way. Its `touched` edges are still stored, because the daemon did observe
  the writes.
- **No personal data.** A confirmed relation records who confirmed it only
  as `person`, or as the rule's name (`rule:carry_over`), never an email
  address.
- **A proposed relation is not an edge.** Only a confirmed `blocked_by` is
  stored. A proposal is a claim nobody has confirmed yet, and dispatch
  ignores it too.
- **The writes are read in the tools context, not the evidence context.**
  `recorded_writes` reads the same records with the same bounds as
  `evidence/touched.py`, but for every verdict. The evidence context is a
  protected path, and this slice needs no change to it.

## How it is read

`code_graph_edges.around(store, company, folder, refs, kinds)` returns the
stored edges that start or end at the given refs (`file:src/x.py`,
`task:7`, `run:12`, `module:MOD-1`). Each edge comes back labelled
`claim` or `observation` by its source. Both stores answer it:

- in Postgres, through `SqlStore.edges`, reading `code_graph_edges` by
  `from_ref` or `to_ref`;
- in Neo4j, through `Neo4jStore.edges`, reading `CODE_EDGE` relationships
  between `CodeRef` nodes, scoped to the company and the folder.

No prompt reads the new edges yet. The bench measurement of the
`## Related code` section (#316, #443) is still open. Changing the prompt
before it is measured would mix two changes in one result, so the prompt is
byte-identical to what it was.

## Decisions

- **Neo4j stays opt-in** (`CODE_GRAPH_STORE=neo4j` while `NEO4J_ENABLED` is
  on). This keeps the second slice's amendment: the knowledge graph is on by
  default for the engrams, and turning it on should not silently move where
  the code graph is kept. The new edges go to whichever store is chosen.
- **Edge direction follows what is already stored.** `verified` was already
  file → run, so `refuted` is too. A reader asks either end of an edge.
- **Traceability.** A task links to the criteria it covers, and a module to
  the requirements it covers. This is the forward and backward traceability
  between requirements and the items that implement them in ISO/IEC/IEEE
  29148:2018.
- **Provenance.** Each edge carries its source and the record it came from,
  never merged with an edge from another source. This is W3C PROV-DM's
  `wasDerivedFrom`, applied per edge: a reader can tell who stated an edge
  and whether it was observed.
- **No migration.** `kind` and `source` are text columns, and the existing
  index on (company, folder, source) serves the per-source replace. The read
  by ref scans one company's edges, which the bounds above keep small. An
  index on `from_ref` and `to_ref` waits until a reader is measured to need
  one.

## Rules it keeps

- **Context, never evidence.** The Verifier reads none of these edges. A
  verdict edge copies the Verifier's record and makes no verdict of its own.
- **Claims and observations apart.** The table's class column is what
  `around` returns, from the source, never from the edge's content.
- **Hashes from the observer only.** The sha256 on `touched` and on the
  verdict edges is the one the daemon read back from disk. Nothing a
  producer says about its own files is stored.

## What was studied

- **Kiro.** Specifications trace tasks to requirements and a design
  (`requirements.md`, `design.md`, `tasks.md`). Taken: a task's `implements`
  edges to the criteria it covers.
- **Sourcegraph SCIP.** Its occurrences belong to their document. Already
  followed by the store (slice 2); the record edges keep the same rule, one
  owner per row, replaced as a whole.
- **Plane's `IssueRelation`.** Already followed by `task_relations` (#533).
  Its confirmed `blocked_by` becomes a `depends_on` edge here.
- **GitHub Copilot coding agent, OpenAI Codex (cloud), OpenHands, Devin,
  Factory.** None of them publishes how it stores work-to-code edges, so
  nothing was taken.

No code was taken from any of them.

## Later

- **A reader in the prompt.** The tasks a task depends on and those on the
  same criteria are named in its related code, behind a switch the bench
  can compare: [`code-graph-tasks.md`](code-graph-tasks.md) (fifth slice).
  The sixth slice (same document) adds the tasks that wait for this one and
  reads the earlier runs on a file from the stored `touched` and verdict
  edges instead of a scan of the latest runs.
- **Neo4j against a real instance.** Today the Neo4j store is exercised only
  through a fake driver.
- **The architecture's `depends_on` against the file edges.** Check that the
  references between two modules' files run the way the architecture says
  they depend on each other. Each finding keeps both sources.
