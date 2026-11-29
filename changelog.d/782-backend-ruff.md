Changed

* **The backend declares Ruff.** `backend/pyproject.toml` has a `[tool.ruff]` table, with no option so the rules stay Ruff's defaults that CI runs, and `ruff==0.17.1` in the dev group, the version CI pins. The stack detection then reads it as the project's linter, so La Fabrique's own deliveries get the platform's static check and autofix on Python, as the frontend already does with ESLint (#782).
