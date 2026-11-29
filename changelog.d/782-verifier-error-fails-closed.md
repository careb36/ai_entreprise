Fixed

* **A Verifier that raises fails closed.** When a check raised, the worker logged the error and recorded no verification, so the delivery gate, finding none, let the delivery through to review. The run is now recorded `unverifiable` with the error, and the task is held as a platform problem with no rework spent.
* **A failed test run's send-back quotes the errors the tests logged.** In sprint 6 a caught `AttributeError: external_ref` showed in the assertions only as `'NoneType' object has no attribute 'checks'`, and the Developer spent its reworks on the symptom (#782).
