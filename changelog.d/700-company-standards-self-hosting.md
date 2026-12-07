Added

* **La Fabrique's own company standards (issue #700, slice 7).** The repository now holds `.fabrique/standards.toml`: the dependency rule, the frontend's layers, the file-size ratchet and ruff as `command` standards, strings in both languages, a changelog fragment with code changes, a new test's contexts and no `.env` file. The self-hosting harness has a `standards` step (also run by the owner action `self_host_container_run`) that asks the product to import it as a draft, finds it again on a later run, and reports the backend's hash, the refusals, what fails on `main` and which every-delivery command each standard replaces; it never activates the set, which a second person, an Owner, does on the Procedures page.

Changed

* **The every-delivery migration waits for the company's own file (issue #700).** While a draft imported from `.fabrique/standards.toml` without refusals runs one of the every-delivery commands, the platform does not write its own draft beside it and marks nothing migrated; it migrates at a later sprint close once an Owner has activated or rejected that draft.
