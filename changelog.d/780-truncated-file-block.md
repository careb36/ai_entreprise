Fixed

* **A reply cut off inside a file block no longer writes that file truncated.** The worker closed a fence the model's reply had left open, to repair the formatting, so a reply that stopped in the middle of a file block was written as the whole file. In the #780 rerun a Developer retyped the 409-line `TaskDetails.test.tsx`, its reply stopped at line 58, and the file lost 16 tests. The cut block is now dropped and replaced by a note naming the file that was not written; the edits and files before it are delivered, and a fence left open outside a file block is still closed.
