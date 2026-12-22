Added

* **The agents and background loops can run in a process of their own (issue #1001).** `BACKEND_ROLES` names what a backend process does, `api`, `workers` or both, and `backend/app/worker.py` is the entry point of the workers alone, with its own health and metrics. `docker-compose.yml` has the service `backend-worker` behind the profile `workers`. The default is one process, so nothing changes on upgrade. The decision is `docs/adr/0019-worker-process-role.md`.
