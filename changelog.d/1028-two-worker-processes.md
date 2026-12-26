Added

* **The end-to-end run covers two worker processes (issue #1028).** `scripts/e2e/two_workers_step.sh` starts a second worker beside the backend, lets both work on one sprint, and kills one in the middle of a task: the other recovers the task once and closes the sprint once.
