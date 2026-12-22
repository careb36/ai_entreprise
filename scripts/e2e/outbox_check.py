"""Whether the outbox sent what the run wrote to it (issue #1001).

A broken outbox once passed the e2e: the review cycle queued the tasks again,
so every sprint still closed. This reads ``outbox_events`` itself, with
psycopg2 and none of the backend's code. It waits for the rows still due, then
prints ``sent`` and exits 0 only when

- the run wrote at least one ``nats_publish`` row and one of them assigned a task;
- every ``nats_publish`` row is ``completed``, at the first attempt, within
  ``LATE_SECONDS`` of being written;
- no row of another kind is left ``pending`` without having been tried.

Otherwise it prints one line per problem and exits 1. The connection is the
``POSTGRES_*`` environment; the optional argument is how long to wait.
"""

import os
import sys
import time

LATE_SECONDS = 60
WAIT_SECONDS = 20.0

SUMMARY = """
SELECT count(*) FILTER (WHERE event_type = 'nats_publish'),
       count(*) FILTER (WHERE event_type = 'nats_publish'
                        AND payload::jsonb ->> 'subject' = 'task.assign'),
       count(*) FILTER (WHERE event_type = 'nats_publish' AND status <> 'completed'),
       count(*) FILTER (WHERE event_type = 'nats_publish' AND retry_count > 0),
       count(*) FILTER (WHERE event_type = 'nats_publish' AND status = 'completed'
                        AND processed_at - created_at > make_interval(secs => %s)),
       count(*) FILTER (WHERE event_type <> 'nats_publish' AND status = 'pending'
                        AND retry_count = 0)
FROM outbox_events
"""


def problems(row):
    """What is wrong with the counts of ``SUMMARY``, one line each."""
    published, assigned, unsent, retried, late, untried = row
    found = []
    if not published:
        found.append("the run wrote no event to publish: nothing was checked")
    elif not assigned:
        found.append("no task was ever assigned through the outbox")
    if unsent:
        found.append(f"{unsent} of {published} event(s) never sent")
    if retried:
        found.append(f"{retried} event(s) needed more than one attempt")
    if late:
        found.append(
            f"{late} event(s) sent more than {LATE_SECONDS}s after they were written"
        )
    if untried:
        found.append(f"{untried} delivery(ies) of another kind never tried")
    return found


def main(argv):
    import psycopg2

    wait = float(argv[0]) if argv else WAIT_SECONDS
    env = os.environ
    connection = psycopg2.connect(
        host=env["POSTGRES_HOST"],
        port=env["POSTGRES_PORT"],
        user=env["POSTGRES_USER"],
        password=env.get("POSTGRES_PASSWORD", ""),
        dbname=env["POSTGRES_DB"],
        connect_timeout=10,
    )
    connection.autocommit = True
    deadline = time.monotonic() + wait
    with connection.cursor() as cursor:
        while True:
            cursor.execute(SUMMARY, (LATE_SECONDS,))
            found = problems(cursor.fetchone())
            if not found or time.monotonic() >= deadline:
                break
            time.sleep(1)
    connection.close()
    print("\n".join(found) if found else "sent")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
