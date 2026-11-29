Added

* Add the `file_shrink` evidence check: hold a whole-file rewrite that removes
  more than both 30% and 50 lines of a file the task did not intend to lose
  (issue #782).
* The Verifier runs the `file_shrink` check on every delivery: a shrink holds the delivery for a person (risk tier high, area `files`), and the send-back tells the Developer to deliver large files with edit blocks (#782).
