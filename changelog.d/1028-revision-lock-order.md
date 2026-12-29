Fixed

* **Accepting several requests into one specification at once no longer fails one of them (issue #1028).** Two of them, or a request and an approval, could wait for each other's rows until Postgres ended one with an error. A request now takes the open revision before the version it revises every time, and starts again when a revision was opened while it waited.
