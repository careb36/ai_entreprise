Fixed

* **A slow or stopped database no longer freezes the API's health checks through the background loops (issue #1001).** The loops ran on the API's event loop with synchronous queries. They now have a thread and an event loop of their own (`backend/app/worker_runtime.py`), the outbox's queries are bounded by timeouts, and `/health` says whether the workers are running, stalled, stopped or elsewhere. An agent graph kickoff is taken by one process instead of by every one. The end-to-end run now fails when an outbox event was not sent (`scripts/e2e/outbox_check.py`).
