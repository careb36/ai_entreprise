Changed

* **Importing pull requests from GitHub keeps to the company's forge policy (follow-up to issue #1004).** The `pull_request` webhook and `POST /v1/integrations/github/backfill` read GitHub only when the policy in force is `fetch` or `publish`; with `none` they answer 409 `forge_disabled`, contact nothing and record nothing. **A company at `none` that imports pull requests today needs an Owner to set its policy to `fetch`.** A refusal to read now names `fetch`, not `publish`, as the policy that allows it.
