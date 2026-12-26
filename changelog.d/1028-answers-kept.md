Fixed

* **Two people deciding at once no longer undo each other (issue #1028).** A request accepted into a specification's open revision, and the Manager agent's answers to a draft's questions, now read the draft under its row's lock, as a person's edit does. An answer, or another request, saved at that moment was lost. `backend/tests/planning_race.py` runs these cases on a real Postgres.
