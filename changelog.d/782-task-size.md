Added

* **A task too large for one delivery is split by folder before the sprint starts.** A planned task whose title and description name more than 8 files is split into parts by folder, each naming only its own files, with the dependencies kept and within the scope's task limit; without room it is kept whole and marked `oversized`. The PO is asked for tasks of at most 8 files, and the Developer's prompt asks for several small edit blocks rather than whole-file rewrites. In sprint 5 of #780 one task named 45 pages, and its long replies were where the deliveries were cut off (#782).
