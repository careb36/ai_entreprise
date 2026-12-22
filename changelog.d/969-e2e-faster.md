Changed
* **The end-to-end run takes minutes, not twenty (issue #969).** A new
  setting, `REVIEW_CYCLE_SECONDS` (default 30, as before), is the pause
  between two of the task worker's review cycles, and `scripts/e2e/run.sh`
  sets it to 1: most of the run was waiting for the next cycle. The checks are
  the same. `E2E_PARTS` runs one of three independent parts (`loop`,
  `delivery`, `self-host`); every part runs by default, and an unknown name is
  refused. The steps moved to `scripts/e2e/loop_steps.sh` and
  `scripts/e2e/delivery_steps.sh`.
