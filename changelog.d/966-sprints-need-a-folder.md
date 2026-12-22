Changed

* **A sprint does not start in a company without a project folder (issue #966).** Every start answers 409 with `missing_project_folder`, a queued task pauses its sprint with that reason, and Sprint 0 of a company created without a folder stays planned. Such a company used to write to `AGENT_WORKSPACE_ROOT`, which compose sets to La Fabrique's own checkout. **What to do:** set the folder in Settings > Project folder, then resume the sprint.
