Fixed

* **A request that waits for the database no longer stops the API's health checks (issue #1001).** Route handlers and the reading of the signed-in user ran their queries on the event loop. They now run on threads (`backend/app/off_loop.py`), at most 15 at once per process, and a request whose database does not answer ends with a 503 (`database_unavailable`, or `database_busy` when every slot is taken) instead of waiting for ever (`backend/app/request_database.py`). The backend's connection pool goes from 15 to 25: size Postgres's `max_connections` as `docs/OPERATIONS.md` says.
