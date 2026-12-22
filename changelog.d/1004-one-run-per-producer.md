Fixed

* **Two producers that send the same reference are two runs (issue #1004).** Ingestion compares the producer and the head commit too before it answers that a run was already recorded (`backend/app/services/evidence/agent_run_service.py`). `backend/tests/test_protected_paths_guard.py` and `backend/tests/test_protected_paths_review.py`, unchanged, now pass when run alone: `backend/tests/conftest.py` creates the `task_workflow_runs` table they read.
