# Postmortem 0001: Docker Hub rejected the runners' stored login; every image build and e2e failed

Status: resolved. Issue #881, fixed by #882.

## Summary

From 2026-12-16 at about 20:20 UTC, every `Docker Build` job and both end-to-end
jobs (`e2e (host)`, `e2e (container)`) failed on the GitHub-hosted runners
before running any of La Fabrique's code: Docker Hub answered `401 Unauthorized:
incorrect username or password`, then `429 Too Many Requests: too many failed
login attempts`. Our workflows never log in to Docker Hub; the rejected login
was one the runner image stores in `~/.docker/config.json`. Nothing in the
repository changed to cause it, so no check of the repository could catch it,
and nothing watches `main`'s CI between pull requests. The fix pulls the
public images with an empty Docker client config. The lesson: a job that
needs no credential should run with none, whatever the machine provides.

## Impact

- About 22 hours (2026-12-16 20:20 to 2026-12-17 18:43 UTC) with no green image
  build or e2e run on GitHub: on `main` (20eb098) and on #875, #876, #879 and
  #880, each of which failed again on one re-run.
- Those pull requests could not show CI evidence for their images or their
  end-to-end behaviour until the fix merged.
- Not affected: the backend and frontend test jobs, which pull no image, and
  landing through `scripts/land.sh`, whose `check.sh full` builds no image.

## Timeline

All times UTC. Sources: issue #881, pull request #882 and its comments.

- 2026-12-16 20:11: last green image build, on f45c2f2 (#874).
- 2026-12-16 ~20:20: the first failure; `auth.docker.io` answers `401` for
  `library/node`, `library/python` and `pgvector/pgvector:pg15`, then `429`.
- 2026-12-16 to 2026-12-17: `main` (20eb098) and #875, #876, #879, #880 fail
  the same way, including after one re-run each.
- 2026-12-17 17:55: issue #881 opened from the failing job logs; #882 opened
  with `scripts/docker_anonymous_pulls.sh` in `docker-build.yml` and `e2e.yml`.
- 2026-12-17 18:27: on #882's own run (a1a7d30) the new step's log shows the
  runner's config holds a Docker Hub login (`auths: https://index.docker.io/v1/`);
  with the empty config all five image builds and both e2e jobs pass.
- 2026-12-17 18:43: #882 merged by the owner, as it changes `.github/workflows/**`,
  a protected path; #881 closed.

## Root cause

The GitHub-hosted runner image carried a Docker Hub login in
`~/.docker/config.json`, observed in #882's log. The Docker CLI sends a stored
login with every pull from that registry, even for a public image, and Docker
Hub refused that login, then rate-limited the repeated failures. Where the
login came from and why it stopped working is outside the repository and was
not established; that it was the cause is supported by the fix: the same jobs
passed once the CLI had no stored login.

## Why every safety net missed it

- **Tests and review.** Nothing in the repository changed: the jobs failed on
  commits that had passed before. A check of a change cannot see a change in
  the machine that runs it.
- **Pinned images.** Base images are pinned by digest
  (`scripts/check_containers.py`), which fixes *what* is pulled, not *how*: the
  pull still sent the stored login.
- **Re-runs.** Each re-run ran on a runner with the same stored login, and the
  failed attempts fed the `429` rate limit.
- **Local landing.** `scripts/land.sh` gates `main` on `scripts/check.sh full`,
  which builds no image and runs no e2e, so `main` kept landing green locally.
- **Watching `main`.** Nothing alerts when `main` goes red on GitHub. The
  failure was read from pull requests failing for no reason of their own; the
  issue was opened about 21.5 hours after the first failure.
- **Assumed clean credentials.** The workflows assumed the runner holds no
  registry login. Only `images.yml` and `browser-image-probe.yml`, which log in
  to GHCR, used a per-job `DOCKER_CONFIG`.

## Guardrails added

- `scripts/docker_anonymous_pulls.sh` (#882): writes an empty Docker client
  config under `$RUNNER_TEMP`, exports `DOCKER_CONFIG` to the rest of the job,
  and logs by name only, never a credential, which registries and helpers the
  runner's own config names. `docker-build.yml` and `e2e.yml` run it right after
  checkout.
- A row in [`../OPERATIONS.md`](../OPERATIONS.md), "CI failures on the shared
  runners", for the `401` and `429` answers.
- Still unguarded: an alert when `main` goes red on GitHub, and a job that
  pulls an image without that step (a new workflow would not get it on its own).

## Lessons

- A job that needs no credential runs with none: an empty credential store,
  not whatever the runner holds.
- A green local gate says the repository is sound, not that CI is: the
  machine CI runs on is a dependency too.
- Log what the environment provides (names, never values) so the next
  failure of this kind is diagnosed from the first log, not the twentieth.
