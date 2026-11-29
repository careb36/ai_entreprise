Fixed

* A whole-file rewrite that removes more than both `SHRINK_RATIO` (30%) and
  `SHRINK_MIN_LINES` (50) lines of a file the delivery did not create now holds
  the delivery for a person: the new `file_shrink` check
  (`backend/app/services/evidence/file_shrink.py`, whose `file_loss.checks_and_holds`
  the Verifier runs on every delivery) refutes such a shrink, raises the
  `risk_tier` check to `high` with area `files`, and the send-back tells the
  Developer to deliver large files with edit blocks instead of whole-file
  rewrites (#782).
