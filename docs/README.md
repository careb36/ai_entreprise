# Documentation

Start with the [README](../README.md) for what La Fabrique is and the quick
start. Coding agents start from [`CLAUDE.md`](../CLAUDE.md).

## Orientation

- [`POSITIONING.md`](POSITIONING.md): why the evidence layer is the product, and the design rules.
- [`../ARCHITECTURE.md`](../ARCHITECTURE.md) and [`ARCHITECTURE.md`](ARCHITECTURE.md): how the pieces fit; the backend's contexts and their dependency rule.
- [`contexts/`](contexts/): one document per backend context, indexed by [`../CLAUDE.md`](../CLAUDE.md).
- [`SPRINT_LOOP.md`](SPRINT_LOOP.md): the task worker's steps, from the start of a sprint to its close.
- [`STANDARDS.md`](STANDARDS.md): the quality standards every project is held to.
- [`API.md`](API.md): every HTTP route.
- [`WORKFLOWS.md`](WORKFLOWS.md): workflows per column, task kind or sprint close (design; slices 1 and 2 built: the built-in defaults, the validator, a read-only Workflow panel, stored versioned definitions with Owner-only activation and the Workflows page).
- [`design/`](design/): designs in progress, such as [`rsi-loop.md`](design/rsi-loop.md) and [`agent-toolsets.md`](design/agent-toolsets.md) (the tools each role should have) and [`merge-conflict-resolution.md`](design/merge-conflict-resolution.md) (#781) and [`scim.md`](design/scim.md) (SCIM 2.0 deprovisioning, #717) and [`code-graph-context.md`](design/code-graph-context.md) (a task's context from the code graph, #438) and [`code-graph-edges.md`](design/code-graph-edges.md) (the code graph's edges from records, #438) and [`code-graph-tasks.md`](design/code-graph-tasks.md) (the tasks around a task in its related code, #438) and [`sso-group-sync.md`](design/sso-group-sync.md) (the Graph and Google Directory group sync, #716) and [`lsp-code-lookup-threat-model.md`](design/lsp-code-lookup-threat-model.md) (language-server code navigation in the daemon, #893).
- [`archive/`](archive/README.md): design records of built features, cited by code and tests.

## Operating

- [`../USER_GUIDE.md`](../USER_GUIDE.md): the manager's guide, without code.
- [`CONFIGURATION.md`](CONFIGURATION.md): every environment variable.
- [`OPERATIONS.md`](OPERATIONS.md): deploy, upgrade, key rotation, backups, incidents.
- [`TESTING.md`](TESTING.md): the test suites, the end-to-end run, the bench and CI.

## Security

- [`../SECURITY.md`](../SECURITY.md): the security policy and how to report a vulnerability.
- [`threat_model.md`](threat_model.md): what can go wrong and what the system does about it.

## History and contribution

- [`../CONTRIBUTING.md`](../CONTRIBUTING.md): branches, commits, landing.
- [`../CHANGELOG.md`](../CHANGELOG.md): what changed, release by release.
- [`retrospectives/2026-11-self-hosting.md`](retrospectives/2026-11-self-hosting.md): La Fabrique run on itself (issue #329).
- [`postmortems/`](postmortems/README.md): one record per failure that got through, with why every safety net missed it and the guardrails added; the template is in its README.
- [`architecture/MIGRATION.md`](architecture/MIGRATION.md): the move to context folders (ADR 0016), step by step.
- [`HACKATHON.md`](HACKATHON.md): the competition entry and its demo path.
- [`../CODE_OF_CONDUCT.md`](../CODE_OF_CONDUCT.md): the rules for participating.
