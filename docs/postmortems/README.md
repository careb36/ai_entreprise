# Postmortems

A postmortem is the record of a failure that reached somewhere it should not
have (`main`, a release, a company's sprint, CI for everyone): what broke, how
it broke, **why every safety net missed it**, and the guardrails added so the
same kind of failure is caught next time. The one-line fix matters less than
the gap in tests, tooling or conventions that let it through.

It is blameless (Google SRE, *Postmortem Culture*): it names mechanisms and
missing checks, never a person or an agent as the cause. Like everything in La
Fabrique it keeps claims and observations apart: a line in the timeline cites
what was observed (a job log, a commit, an issue's timestamp); what someone
believed at the time is said to be a belief.

A retrospective ([`../retrospectives/`](../retrospectives/)) looks at a
stretch of work as a whole; a postmortem looks at one failure. The practice
was taken from DeepSeek Harness's `docs/postmortem/` (MIT), issue #901.

## When to write one

Write one when the failure is any of:

- **costly**: it blocked work or cost real debugging time, and would again;
- **systemic**: it escaped through a gap in tests, CI, tooling or a rule, not
  a one-off typo;
- **subtle**: a careful engineer would have to re-derive the mechanism.

Write it within a week of the fix, while the logs still exist. Name the file
`NNNN-<slug>.md` with the next number, and add it to the table below.

## Template

```markdown
# Postmortem NNNN: <what broke, in one line>

Status: resolved | mitigated | open. Issue #N, fixed by #M.

## Summary

One short paragraph a busy reader takes in at once: what broke, the cause in
plain words, why it escaped, and the lesson.

## Impact

Who and what was affected, for how long (first failure to fix, in UTC), and
what was not affected.

## Timeline

All times UTC, each line citing its evidence (a commit, a job, an issue).

- YYYY-MM-DD HH:MM: ...

## Root cause

The mechanism, as observed. What is still a belief is said to be one.

## Why every safety net missed it

Each check that could have caught it (tests, CI jobs, reviews, alerts,
re-runs, rules in CLAUDE.md or the context documents), and why it did not.

## Guardrails added

Each guardrail with a link: a test, a check, a script, a rule, a runbook row.
What is still unguarded, and the issue that tracks it.

## Lessons

Short, reusable statements.
```

## Postmortems

| # | Date | Title |
|---|---|---|
| [0001](0001-docker-hub-runner-login.md) | 2026-12-16 | Docker Hub rejected the runners' stored login; every image build and e2e failed |
