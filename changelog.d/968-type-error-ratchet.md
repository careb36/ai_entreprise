Added
* **A ratchet on the backend's type errors (issue #968).**
  `scripts/check_types.py` runs mypy 2.5.0 over the existing `backend/app` and holds
  each file's errors, per error code, to `scripts/type_error_baseline.json`,
  which may only shrink. `scripts/check.sh` and the backend suite
  (`backend/tests/test_check_script.py`) run it. Unlike the CI step that never
  failed, it resolves the application's own imports, so calls between modules
  are checked. The NATS client has its type in the workspace daemon's client
  and the sprint gates, and the audit writer's annotations say what it takes.
