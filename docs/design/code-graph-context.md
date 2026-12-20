# A task's context from the code graph: what it changes, its callers, their tests

Issue #438, third slice. The first two slices are built and recorded in
[`archive/design/CODE_GRAPH.md`](../archive/design/CODE_GRAPH.md): the
daemon's parse kept as a graph (`workspace.related`, `workspace.graph`),
stored per company and project folder keyed by sha256 (Postgres, or Neo4j
opt-in), and a `## Related code` section in the Developer's prompt. This note
covers what the third slice adds, why, and what stays for later. The modules
are described in [tools](../contexts/tools.md) and [loop](../contexts/loop.md).

## The gaps it closes

1. **A first attempt rarely had starting files.** The section started from
   the approved architecture's module paths and, on rework, the files earlier
   runs wrote. A project without an approved architecture, or a module
   without a `path`, gave nothing on the first attempt, even when the task
   named the file to change.
2. **Tests were mixed in with callers.** A test that uses a starting file
   was listed among "what uses them", and the tests of those callers were not
   listed at all, though the daemon's reply already held them.
3. **An absent section said nothing.** No seeds, a daemon that did not
   answer, a timeout: each left the prompt as it was, and only a log line
   said why. Nobody reading a run could tell "nothing related" from "the
   graph was not read".
4. **The graph answered only two questions as a tool.** Agents could ask
   where a name is defined and who uses a name or a module
   (`workspace__definition`, `workspace__references`), but not what a file
   depends on, nor what lies two hops away.

## What it builds

- **Seeds the task names** (`loop/worker/related.py`). A third origin,
  `task_text`: the paths the task's title and description name, by the rule
  the sprint board's notes already used (`task_paths`, moved here so the two
  share one rule), at most 20. The text is the PO's or a person's claim; it
  only chooses what context to show, and the daemon matches seeds against
  the project's source files only, so a document, a file not written yet or
  a typo reaches nothing and is counted as unmatched. Seeds keep their order:
  architecture, rework (what the task was observed to change), task text.
- **Callers first, then the tests to run** (`tools/code_graph.py`). The
  section lists the starting files, what uses them (not tests), the tests to
  run, what they use, then the runs that touched these files. A test is
  named by the repository map's own rule (`is_test_path`, the same as
  `vscode-daemon/repo_map._is_test`; a test checks they agree). The tests are
  those that use a starting file, then those that use a file that uses one
  ("through" that caller), read from the same reply: the daemon lists every
  reached file's edges, so a hop-1 caller's users are already there and no
  second walk is needed. At most 10 tests, within `CODE_GRAPH_MAX_CHARS`;
  the order means a cut at the budget drops what the starting files use
  before their callers and tests.
- **A named outcome** (`code_graph.related_outcome`). Every Developer prompt
  records why the section holds what it holds, on the run's prompt measure
  (`prompt_sections.section_outcomes.related_code`): `status` `included`, or
  `omitted` with one `reason`: `disabled`, `role_without_workspace_tools`,
  `no_daemon_connection`, `seeds_unreadable`, `no_seeds`,
  `no_project_folder`, `daemon_absent`, `daemon_timeout`, `daemon_error`,
  `reply_not_understood` or `seeds_not_in_project`; with the seeds per
  origin, how many the graph matched, its `source` (`stored` or `daemon`),
  the files reached, the callers and tests named, and `partial`. It is the
  backend's record of what it put in the prompt, never evidence about the
  delivery, and is kept apart from what the budget or `PROMPT_SECTIONS_OFF`
  did to the section (`cut`, `off_dropped`). The cost views count it per
  run, task and sprint (`prompt_weight.summarize`, `outcomes`).
- **One line when the daemon cannot be read.** When the task had starting
  files and the daemon did not answer, timed out, failed or sent a reply
  that cannot be read, the prompt carries one line naming the cause and
  pointing the model to its workspace tools. When the graph answered and
  nothing was found, the prompt stays as it was: there is nothing to say.
- **`workspace__related`** (`tools/workspace_navigation.py`). The walk the
  section uses, as a read-only tool: from a file or folder, what it uses
  (what it depends on), what uses it, or both, one or two hops, each file
  with the names that tie it and its sha256 (the daemon's), test files
  marked. It sends `workspace.related` with `seeds`, so there is no new
  subject and no daemon change; it is offered with the other navigation
  tools, when every daemon announces `lookup` (a daemon that serves lookups
  serves the walk, which came first). Each call is an observation with the
  path, hops and direction asked, the files named with their sha256 and hop,
  and `partial`.

No migration, no new setting, no daemon or protocol change.

## What was studied, and what was taken

Each idea below is named where it is used. No code was taken from any of
them.

- **Aider's repository map** (Apache-2.0, `aider/repomap.py`): PageRank over
  the file-uses-definition graph, personalised toward the files in the chat
  and the file names and identifiers the user's message mentions. Taken: the
  paths a task's text names become seeds. Not taken: identifiers as seeds
  (the daemon matches paths only; see later).
- **LocAgent** (arXiv 2503.09089, graph-guided code localisation evaluated on
  SWE-bench): a `TraverseGraph` tool, a breadth-first walk from seed entities
  where the agent picks the direction and the number of hops, returning a
  tree that shows each relation's direction. Taken: `workspace__related`'s
  `direction` and `hops`, and its tree-shaped reply.
- **Jest's `--findRelatedTests`** (MIT): the tests that depend on given
  source files, found through the module graph. Taken: the tests to run are
  the test files that use the starting files, or a file that uses them.
- **Sourcegraph Cody** and **SCIP**: retrieval that combines code search with
  a limited, deterministic traversal of the reference graph, with no model
  call in the retrieval steps; SCIP's per-document occurrences already shape
  the store. Taken: the walk stays bounded and deterministic; the model
  decides nothing about what is related.
- **GitHub Copilot coding agent** and **OpenAI Codex (cloud)**: repository
  instructions (`.github/copilot-instructions.md`, `AGENTS.md`) and an agent
  that explores the checkout with its own tools rather than a large
  precomputed prompt. Taken: a small prompt section and the rest as a tool
  the agent calls (`workspace__related`), each call an observation.
- **OpenHands** and **SWE-agent**: agentic retrieval through file and search
  tools, and an interface that bounds every reply. Already followed by the
  workspace tools; the walk's reply is bounded the same way.
- **Devin** (DeepWiki, Ask Devin): an index of the repository that answers
  questions about it. Taken as direction only: the graph is queried, not just
  pasted.
- **Kiro**: tasks traced to requirements and a design (`requirements.md`,
  `design.md`, `tasks.md`). Already followed: a task's architecture modules
  come from the requirements it covers.
- **Factory** (HyperCode, ByteRank): a multi-resolution representation of the
  codebase and a retrieval step before a Droid edits. The public description
  is not detailed enough to take anything from.

## Rules it keeps

- **Context, never evidence.** The section, the tool's replies and the
  outcome are about the prompt; the Verifier reads none of them. A name used
  is not a call proven; a test that uses a file is not a test that covers it.
- **Claims and observations apart.** Seeds keep their origin (the
  architecture a person approved, the writes the daemon observed, the text
  the PO wrote). The sha256 in a reply is the daemon's, computed on the
  machine that holds the files.
- **Only the daemon touches the files.** The backend sends paths and gets
  paths, names, line numbers and hashes back, never contents.
- **Untrusted input stays a path list.** The task's text (anyone who can
  write a task) and the tool's `path` (the model) only ever become seeds: at
  most 20 from the text, 50 in all. The daemon normalises each one and
  matches it against its candidate files only: nothing absolute, no `..`, no
  folder a listing skips, no hidden file, no file that may hold secrets, no
  symlink out of the project (`code_graph.match_seeds`, `repo_map._candidates`,
  unchanged). The tool's `path` is also refused by the backend before the
  daemon is asked (`workspace_git.clean_path`). The prompt names only seeds
  the daemon matched; the unmatched ones are counted, never printed.

## Later slices

- **Precision of the edge rule.** A file that defines a name and uses it
  points at every other file that defines the same name: its own definition
  is not taken as the one it uses. On this repository's backend (1,194 files,
  measured while writing this slice) 7,796 of 58,011 file pairs, 13%, are
  tied only by such names (`_refused`, `_Daemon`, `project`, `_write`…), and
  they show up as callers. Skipping a name the using file defines itself
  changes the rule the repository map ranks with (Aider keeps those edges),
  the stored graph reads and the C4 code view shows, so it goes in its own
  change, measured with the bench, with a `MAP_VERSION` bump.
- **Measure** (#316, #443): the bench's reference specifications with and
  without task-text seeds (the outcome's `origins` tells the runs apart), and
  the outcomes counted on the scorecard; then decide whether the section
  replaces part of the generic map.
- **Show the outcome** in the cost views' prompt weight. Built after the
  frontend redesign (#793) landed: under the section weights, each section
  that records an outcome says how many prompts carried it and why the others
  went without it, by named reason. The project instructions' outcome
  (`{"included": true}`, not a `status`) is counted as included, where before
  it was counted as left out for an unknown reason.
- **Names as seeds**: identifiers the task mentions, resolved to their
  defining files, and a bare file name matched to the one project file that
  has it (Aider does both). Built in the seventh slice, below.
- **Neo4j**: the store's Neo4j path exercised against a real instance (today
  only through a fake driver), and the walk read from the stored graph for
  the turns that work on the project folder rather than a task's worktree.
- **Engram links**: an engram (an agent decision in the knowledge graph)
  linked to the files and symbols its run touched, so the walk can bring the
  decisions behind a file; each link with its own source.
- **More edges**: `touched`, `refuted` and the tasks' `depends_on` stored as
  edges. Built in the fourth slice:
  [`code-graph-edges.md`](code-graph-edges.md).

## Seventh slice: names as seeds, and the outcome shown

- **Names as seeds** (`services/tools/code_graph_names.py`, origin
  `task_names`). A task often names the code by an identifier
  (`connect_database`, `PromptWeight`, `` `Store.get_item()` ``) or a bare
  file name (`store.py`), which the daemon's path match never reached. The
  identifiers are the last name in each quoted span that is not a path, and
  the snake_case and CamelCase words outside quotes, at most 20. Each is
  resolved through the stored graph of the project folder (`definers`): a
  name exactly one file defines gives that file; a bare file name exactly
  one stored file has gives that file. A name with more candidates gives
  none and is counted as `ambiguous`; one with none as `unknown`. The
  outcome keeps the counts under `names`.
- **Why one file, not a ranking.** Aider's repository map raises the weight
  of mentioned identifiers and of the files that define them, and keeps
  every definer. A seed here is where the walk starts, and a walk from every
  file that defines `run` would fill the section with files the task does
  not mean; so only an unambiguous name becomes a seed.
- **No daemon call.** Resolution reads the store only. With the store `off`,
  nothing stored yet, or a sync part way through (`half_written`), no name
  gives a seed; the other seeds hold. The daemon's `lookup` (LSP) would
  resolve more precisely, but it is a round trip per name on the task's
  path, which the second slice moved off it.
- **Claims and observations.** The names are the task text's claim; the
  definitions are the daemon's parse, as stored. Neither becomes evidence:
  they only choose where the section starts.
- **Switch.** `CODE_GRAPH_TASK_NAMES` (on) turns it off, so the bench can
  compare (`outcome.origins.task_names` tells the runs apart).
- **The outcome shown.** The cost views' prompt weight lists, per section
  that records an outcome, the prompts that carried it and the named reasons
  the others went without it (see "Later slices" above).

Studied: Aider's repository map (mentioned identifiers and file names
personalise the ranking; Apache-2.0, idea only), SWE-agent's and OpenHands'
localisation from the issue text (the identifiers a report names are the
first files read). No code was taken.
