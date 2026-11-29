Add the `file_shrink` evidence check

A whole-file rewrite that removes more than both 30% and 50 lines of a file the
delivery did not create is now a `file_shrink` check result (`refuted`, with each
path and its lines before and after) and a reason the `risk_tier` rises to `high`,
so the task waits for a person. It reads the daemon's `workspace_writes` diffs,
never the producer's account, and excludes files the task asks to delete or shrink,
files the task created earlier in the run, and edit-block edits.
