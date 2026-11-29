Added

* **A deletion the task never asked for is listed for QA, and a large one waits for a person.** The Verifier's new `out_of_scope` check reads the daemon's diff: a hunk that only removes ten or more lines whose names appear neither in the task nor in what the delivery added elsewhere is listed in the review; forty or more hold the delivery for a person (area `scope`). A task that asks to remove or clean up, or names the file, is not judged. In sprint 5 a task asked to apply page widths also deleted 48 lines of unrelated styles (#782).
