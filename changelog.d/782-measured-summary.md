Fixed

* **A delivery's summary shows each file as the daemon measured it.** The list of files written reported the size of what the answer sent, so an edit block's six lines read as a six-line file. The daemon now reports each file's lines before and after a write (`lines_before`, `lines_after` in `workspace.generate`), and the summary shows the file's lines and bytes after the write and the lines added and removed (#782).
