Fixed
* **Statements that no longer matched the repository (issue #969).** The CI
  badge of `README.md` and `README.es.md` points to this repository,
  `docs/README.md` and `CLAUDE.md` say that nine workflow slices are built, and
  `docs/architecture/architecture.json`, with the `docs/ARCHITECTURE.md` and
  `docs/adr/0012-dependency-rule.md` rendered from it, says that no import
  breaks the dependency rule. A ruff wheel committed at the root by mistake
  is gone, and `.gitignore` leaves wheels out.
