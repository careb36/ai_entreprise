# 07. Learning: from observations, as the work happens

Part of the [target architecture](README.md). Owners: `learning`
(procedures, knowledge, metrics), `models` (routing).

## Problem

- **Nothing has been learned.** Wiki, memory, lessons and procedures are
  all wired into the prompts, but they are written only when a sprint
  completes (`worker/close.py:521-531`, `wiki_close.after_close`), and no
  sprint has. Live: `wiki_pages` 0, `vector_memory` 0, `procedures` 0.
  The only store with content is the board notes (90), written during the
  sprint.
- **Four mechanisms for one job.** The wiki (pages with versions, compiled
  at close), vector memory (pgvector, written by the engram burn), lessons
  (derived from the last two completed sprints' `NEEDS WORK` comments,
  `prompt.py:105-186`), procedures (rules per role). Memory is consulted
  only when no wiki page matches (`wiki_section.py:166`), and it is the
  first section cut.
- **Two improvement loops.** Procedures kept or reverted by board metrics
  (`procedures.py:51-81`, `:346-394`), and the RSI cycle with its own
  fitness function over bench runs (`services/evidence/fitness.py`), off by
  default.
- **The lessons learn from opinions.** They are QA's `NEEDS WORK` texts,
  the very judgements [05](05-acceptance.md) demotes.
- **Model routing uses no measured data.** A person-written policy maps a
  difficulty score to a model (`services/models/model_routing.py`); bench
  scorecards are JSON files read only by `/v1/bench/scorecards`.
- **The embedding is padded.** multilingual-e5-small gives 384 dimensions,
  zero-padded to 1536 to fit `vector(1536)` (`llm-proxy/embedding.py:42`),
  with `"query: "` used for both stored passages and queries.

## Design

### One knowledge store

```
knowledge_items
  id, company_id, kind, title, body, status (proposed|in_force|retired),
  version, supersedes_id,
  scope: {paths[], modules[], requirements[], profiles[]},
  sources: [{kind: run|verification|task_event|person, id}],
  embedding vector(384), embedding_model,
  created_by (run id | person), decided_by, decided_at
```

`kind` is one of:

| kind | Example | Written when |
|---|---|---|
| `fact` | "`check_architecture.py` validates the dependency rule; do not write another" | a verified task's run discovers it (the agent's `finish` summary proposes; the verification confirms the paths exist) |
| `gotcha` | "frontend tests fail under `.git/` because Vite refuses to serve there" | a refuted check followed by a verified fix: the pair is the evidence |
| `decision` | an ADR, an architecture decision | the architecture record (exists) |
| `procedure` | a rule for a profile | the learning loop below |
| `page` | a module or concept page (today's wiki) | compiled from the above, per module, at close or on demand |

- **Board notes stay** as the sprint's working memory (they are claims
  between agents); a note that a verified run confirms is promoted to a
  `fact` or `gotcha`.
- **Retrieval** per task: by scope first (the task's paths, modules,
  requirements, profile), then by embedding similarity, within a budget
  (`KNOWLEDGE_MAX_CHARS`, default 4000); and on demand through the agent's
  `knowledge` tool ([04](04-agent-runtime.md)).
- **Embeddings**: `vector(384)` without padding, `"passage: "` for stored
  items and `"query: "` for queries (the e5 convention), the model name on
  each row; changing the model re-embeds in the background (exists).
- **Status**: an item a run proposes is `proposed` and used only for the
  same sprint; it becomes `in_force` when the task that produced it is
  accepted, or when a person approves it. Nothing a model writes becomes
  permanent knowledge on its own word.

The wiki's tables, the vector memory table and the lessons derivation are
migrated into `knowledge_items` and removed; the wiki's write to the
repository (`docs/wiki/` on `fabrique/wiki`) stays as an export of `page`
items.

### Learning during the sprint

When a task reaches done ([05](05-acceptance.md)):

1. its run's proposed items whose sources check out become `in_force`;
2. a `gotcha` is written automatically from each refuted→verified pair in
   its history (the refuting check, the change that fixed it);
3. the next task's retrieval sees them.

The close no longer has to happen for the company to learn; it compiles
pages and evaluates procedures.

### One improvement loop on measured metrics

Every change to how the company works (a procedure, a profile's prompt, a
model choice, a budget) is a **candidate** evaluated the same way:

- **Metrics**, all measured by the platform:

  | Metric | Source |
  |---|---|
  | first-attempt verified rate | verifications, task events |
  | reworks per accepted task | task events |
  | accepted-unverified share | task events |
  | tokens and wall-clock per accepted task | `model_calls`, `run_events` |
  | refutation reasons distribution | verifications |
  | criteria passed rate | `criteria_tests` checks |

- **Adoption**: a candidate is adopted with a baseline (the last N tasks of
  the affected profiles); after M tasks it is evaluated with the existing
  rule shape (revert on a regression beyond a threshold, keep otherwise,
  `unmeasured` when there is not enough data). The procedures loop already
  does this per sprint (`procedures.evaluate`); it moves to per-task
  windows so it does not wait for a close.
- **Bench**: the RSI cycle's paired bench runs (`fitness.decide`) are the
  offline version of the same evaluation, for changes to the platform
  itself. Same metrics, same decision function; the RSI-specific tables
  stay only as the offline runner's record.

### Measured routing

`model_routing` keeps the person-written policy as the default and the
override. Added: per profile and difficulty band, the candidate models'
measured metrics (above) from real tasks and from bench scorecards; a
routing candidate (use model B for band 3 of Developer) goes through the
same adoption and evaluation. The decision and its data are recorded.

## Data model

- `knowledge_items` (new), with an ivfflat or HNSW index on `embedding`.
- Removed after migration: `wiki_pages`, `wiki_page_versions`, `wiki_links`
  (kept as `knowledge_items` with `kind: page` and their versions),
  `vector_memory`.
- `candidates(id, company_id, kind, payload, baseline, outcome, status,
  adopted_at, evaluated_at)` generalising `procedures`' baseline/outcome
  fields.

## Invariants and their tests

| Invariant | Test |
|---|---|
| Nothing a model writes becomes `in_force` without an accepted task or a person | `test_knowledge.py::test_proposed_needs_acceptance` |
| Every `in_force` item has a source that exists | `test_knowledge.py::test_sources_resolve` |
| A refuted→verified pair yields a gotcha | `test_knowledge.py::test_gotcha_from_fix` |
| Every learning decision uses platform-measured metrics only | `test_candidates.py::test_metrics_are_observations` |
| Embeddings are unpadded and prefixed by role | `test_embeddings.py` |

## Migration

Phase 5 of [09](09-migration.md). The knowledge store first (with the
migration of wiki and memory rows, none today), then learning at done, then
the per-task candidate loop, then routing.

## Risks

- **Knowledge that is wrong but confirmed.** A fact is confirmed only by its
  paths existing and its task being accepted; a person can retire it, and
  the candidate loop reverts procedures that make metrics worse.
- **Prompt growth.** Retrieval is bounded and scoped; the agent can ask for
  more through the tool.
