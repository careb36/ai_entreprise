Changed
* **CI runs on GitHub-hosted runners (issue #819).** Every job in `.github/workflows` that asked for the retired self-hosted runner now runs on `ubuntu-latest`; the e2e, pull-request bench and security baseline jobs no longer read a runner variable, and runner hygiene runs only by hand. `docs/OPERATIONS.md` and the workflow tests follow.
