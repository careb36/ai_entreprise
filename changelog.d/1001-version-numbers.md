Fixed

* **Two versions made at the same moment never share a number (follow-up to issue #1001).** Drafts of the company's standards could be stored with the same version, because nothing in the database refused it. The same agent run sent twice at once failed with an error instead of being recognised, and two intake requests accepted at once could open two revisions of one specification. Each now waits for the other's transaction (`backend/app/services/platform/locks.py`).
