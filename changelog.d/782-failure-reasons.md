Fixed

* **A send-back for failing tests names each failing test and why, for every task.** The failing tests and the reason their runner's summary line gives were read only for a task with acceptance tests; any other task was sent back with the last 400 characters of the output. In sprint 6 (#782) that was the middle of an assertion's list, while pytest's summary line said exactly what to run (`run: python3 scripts/protected_paths_data.py`), and the Developer spent its three reworks guessing. The observation now leads with each failing test and, for the first ten, its reason.
