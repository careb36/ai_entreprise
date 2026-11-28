Fixed

* **Moving a task to To do with a comment restarts its rework budget.** A person's comment on the move used to replace the send-back note, so the move was recorded as a plain `moved`: the spent budget stayed and the task blocked again on its first rework, and the dispatcher took the delivery the person had sent back as current and moved it straight to review. The move is now always a send-back, `Sent back to work by a person (moved to To do on the board): <comment>`; a comment that already is a send-back or a `NEEDS WORK:` review is kept as written.
