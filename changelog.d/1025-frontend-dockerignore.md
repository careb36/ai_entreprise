Fixed

* **The frontend image keeps the packages it installed (issue #1025).** The new `frontend/.dockerignore` leaves `node_modules/`, `dist/` and `.env*` out of the build. Before, a developer's `node_modules` was copied over the image's own, and a stale one kept the dev server from starting.
