Fixed

* **A refuted delivery goes back at once instead of waiting in review.** The delivery gate ran only in the review cycle, which skips a paused sprint, so a delivery the evidence had refuted could sit in `in_review` as if waiting for its reviewer. The worker now runs the gate when it hands the task over.
