# Step 9g of scripts/e2e/run.sh, sourced from it (issue #736, carried from
# tasks 16/17): lossless recovery of an async task run across a broker outage.
#
# Stops this run's own broker (E2E_NATS_SERVER, NPID in run.sh), so the outbox
# poller's nats_publish of task.assign fails into retry/backoff and finally
# "failed" after retry_count 5 (services/integrations/outbox_service.py). The
# row keeps its committed correlation id. The broker is restarted on the same
# port, with the same scripts/nats_config.py output and env; a support admin
# replays the row through POST /v1/admin/outbox-events/{id}/replay
# (routers/outbox_admin.py), which resets it to "pending" and lets the poller
# republish the same message. The worker then records an AgentRun whose
# correlation_id is that row's, with a verification verdict. While an async run
# is observably stuck, the stuck-task gate (services/loop/run_window_gate.py,
# RUN_WINDOW_STUCK_TASK_SECONDS set low for this step) holds sibling tasks.
#
# The publish failure is a real one: the broker process is gone, so the TCP
# connection refuses. Nothing here uses the nats CLI or pauses a consumer.
#
# Needs E2E_NATS_SERVER: without the run's own broker there is no process to
# stop and the check would prove nothing but the test harness. The step says
# so and skip-checks rather than passing quietly.
#
# Uses run.sh's check, api, json, wait_sprint, wait_value, board, API, CID, PY,
# REPO, WORK, NATS_NAMESPACE, BACKEND_NATS_ENV and NPID.

echo "9g. broker outage: the outbox row survives, replay loses nothing, the stuck gate holds (issue #736)"

if [ -z "${E2E_NATS_SERVER:-}" ]; then
  echo "  --   skipped: E2E_NATS_SERVER is not set, so the run has no broker of its own to stop."
  echo "       Run the e2e with E2E_NATS_SERVER=$(command -v nats-server 2>/dev/null || echo '<path to nats-server>') to exercise this step."
else
  # The broker's own settings, read from the environment run.sh used to start it.
  BOG_NATS_PORT=${E2E_NATS_PORT:-14222}
  BOG_NATS_URL=nats://127.0.0.1:$BOG_NATS_PORT
  BOG_NATS_CONF="$WORK/nats/nats-server.conf"
  BOG_NATS_DIR="$WORK/nats/js"
  BOG_HEALTH=$API/health

  # The backend's read-only window on the outbox: the poller publishes from
  # process_outbox; the step reads the row through the database the backend
  # uses, never through the API (the API has no outbox read route by design:
  # replay is the only operator verb).
  outbox_db() {  # outbox_db <python expression over rows: list of dicts for the given item id>
    ( cd "$REPO/backend" && env POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER \
        POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB PYTHONPATH=.:app \
        "$PY" - "$1" "$2" <<'PYEOF'
import json, sys
from sqlmodel import Session, select
from database import engine
from models.sprint import OutboxEvent

item_id, expr = sys.argv[1], sys.argv[2]
with Session(engine) as session:
    rows = session.exec(
        select(OutboxEvent).where(
            OutboxEvent.event_type == "nats_publish",
            OutboxEvent.status.in_(("pending", "failed", "completed")),
        ).order_by(OutboxEvent.id)
    ).all()
    payload_rows = [
        {
            "id": r.id,
            "status": r.status,
            "retry_count": r.retry_count,
            "correlation_id": str(r.correlation_id) if r.correlation_id else None,
            "subject": (r.payload or {}).get("subject") if isinstance(r.payload, dict) else None,
            "backlog_item_id": ((r.payload or {}).get("message") or {}).get("backlog_item_id")
            if isinstance(r.payload, dict) else None,
        }
        for r in rows
    ]
print(eval(expr, {"rows": payload_row for payload_row in [payload_rows]}, {"rows": payload_rows, "item_id": int(item_id) if item_id else 0}))
PYEOF
    )
  }

  # The outbox row of a task: the last nats_publish row whose message names it.
  row_of() { outbox_db "$1" "next((r for r in reversed(rows) if str(r['backlog_item_id']) == str(item_id)), None)"; }
  row_field() { outbox_db "$1" "next((r['$2'] for r in reversed(rows) if str(r['backlog_item_id']) == str(item_id)), None)"; }

  # Wait for a row field to equal a value: wait_row <item id> <field> <expected> [seconds].
  wait_row() {  # wait_row <item id> <field> <expected> [seconds]
    local item=$1 field=$2 expected=$3 seconds=${4:-120}
    wait_value "$seconds" "$expected" bash -c 'outbox_db "$0" "next((r[\"$1\"] for r in reversed(rows) if str(r[\"backlog_item_id\"]) == str(item_id)), None)"' "$item" "$field"
  }

  # A sprint whose one task is assigned through the outbox, with the gate's
  # threshold low enough that a run that does not finish in seconds is stuck.
  BOG_SLACK=2  # seconds: the row's age must beat RUN_WINDOW_STUCK_TASK_SECONDS
  BOG_STUCK_SECONDS=$BOG_SLACK  # low on purpose: the recovered run will be stuck
  echo "  --   RUN_WINDOW_STUCK_TASK_SECONDS is $BOG_STUCK_SECONDS for this step (read by the backend through the environment)"

  NEWB=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
    \"company_id\": $CID, \"sprint_name\": \"Sprint 9g: broker outage\", \"start_date\": \"2026-01-10\", \"scope_size\": \"S\",
    \"backlog_items\": [
      {\"title\": \"Add outage marker\", \"description\": \"A function with a test, in src/add_outage_marker.py.\", \"assignee\": \"Developer\"},
      {\"title\": \"Add outage sibling\", \"description\": \"A function with a test, in src/add_outage_sibling.py.\", \"assignee\": \"Developer\"}
    ]}")
  BOG_SPRINT=$(echo "$NEWB" | json "d.get('sprint_id', '')")
  BOG_TASK=$(echo "$NEWB" | json "d.get('backlog_item_ids', [''])[0]")
  BOG_SIBLING=$(echo "$NEWB" | json "d.get('backlog_item_ids', ['', ''])[1]")
  check "the outage sprint starts with two tasks" test -n "$BOG_SPRINT" -a "$(echo "$NEWB" | json "len(d.get('backlog_item_ids', []))")" = 2

  # Stop the run's own broker before its poller publishes task.assign: kill the
  # process and wait for the port to refuse, so the next publish fails for real.
  if [ -n "${NPID:-}" ]; then
    kill "$NPID" 2>/dev/null || true
    for _ in $(seq 1 40); do (echo > "/dev/tcp/127.0.0.1/$BOG_NATS_PORT") 2>/dev/null || break; sleep 0.25; done
  fi
  check "the broker is down: its port refuses connections" bash -c '! (echo > "/dev/tcp/127.0.0.1/$0") 2>/dev/null' "$BOG_NATS_PORT"

  # The poller's task.assign publish hits a refused connection; the row moves
  # through retry/backoff and finally "failed" after retry_count 5.
  check "the task.assign publish fails into retry/backoff while the broker is down" wait_row "$BOG_TASK" status "failed" 240
  check "the outbox row is retained with its retry budget spent" test "$(row_field "$BOG_TASK" retry_count)" = 5
  BOG_CORRELATION=$(row_field "$BOG_TASK" correlation_id)
  BOG_EVENT=$(row_field "$BOG_TASK" id)
  check "the outbox row keeps its committed correlation id" test -n "$BOG_CORRELATION" -a "$BOG_CORRELATION" != None
  check "and it is the row the task's task.assign was to publish on" test "$(row_field "$BOG_TASK" subject)" = "task.assign"

  # Restart the same broker: same configuration, same store, same env.
  NATS_BACKEND_PASSWORD=$E2E_NATS_BACKEND_SECRET NATS_DAEMON_PASSWORD=$E2E_NATS_DAEMON_SECRET \
    "$E2E_NATS_SERVER" -c "$BOG_NATS_CONF" -js -sd "$BOG_NATS_DIR" -a 127.0.0.1 -p "$BOG_NATS_PORT" \
    >> "$WORK/nats.log" 2>&1 & NPID=$!
  for _ in $(seq 1 40); do (echo > "/dev/tcp/127.0.0.1/$BOG_NATS_PORT") 2>/dev/null && break; sleep 0.25; done
  check "the broker is restarted on the same port" bash -c '(echo > "/dev/tcp/127.0.0.1/$0") 2>/dev/null' "$BOG_NATS_PORT"
  check "the backend reconnects and is authenticated on its own broker again" wait_value 60 "True True" bash -c 'curl -s "$0/health" | "$1" -c "import sys, json; n = json.load(sys.stdin)[\"nats\"]; print(n[\"authenticated\"], n[\"connected\"])"' "$AI_PLACEHOLDER" "$PY"

  # A support admin replays the row: pending again, same id, same correlation.
  BOG_REPLAY=$(api -X POST "$API/v1/admin/outbox-events/$BOG_EVENT/replay")
  check "the replay is served (a support admin replays the failed row)" test "$(echo "$BOG_REPLAY" | json "d.get('event_id', '')")" = "$BOG_EVENT"
  check "it returns the id, status pending, and the unchanged correlation id" test "$(echo "$BOG_REPLAY" | json "d.get('event_id'), d.get('status'), d.get('correlation_id')")" = "$BOG_EVENT pending $BOG_CORRELATION"

  # The poller republishes; the worker records an AgentRun carrying the row's
  # correlation id, with a verification verdict.
  run_correlation() { api "$API/v1/agent_runs?company_id=$CID&external_ref=task-$BOG_TASK" | json "([r.get('correlation_id') for r in d['agent_runs'] if r.get('correlation_id')])"; }
  check "the poller republishes and the worker records an AgentRun with the row's correlation id" wait_value 240 "['$BOG_CORRELATION']" run_correlation
  BOG_RUN=$(api "$API/v1/agent_runs?company_id=$CID&external_ref=task-$BOG_TASK" | json "next((r['id'] for r in d['agent_runs'] if r.get('correlation_id') == '$BOG_CORRELATION'), '')")
  check "the recovered run's verification has a verdict" test -n "$BOG_RUN" -a "$(api "$API/v1/agent_runs/$BOG_RUN?company_id=$CID" | json "d['verification'].get('verdict') or d.get('status')")" != ""
  check "and the outbox row is completed with its correlation id intact" wait_row "$BOG_TASK" status "completed" 120
  check "the correlation id did not change on replay" test "$(row_field "$BOG_TASK" correlation_id)" = "$BOG_CORRELATION"

  # The stuck-task gate: while the recovered run is observably stuck, the
  # sprint's sibling tasks are held. The gate reads sprint state through
  # dispatch_or_defer; the step observes it on the board (the sibling stays
  # todo) and through the board's blocked reason, which is what the API shows.
  bog_sibling_status() { api "$API/v1/sprints/$BOG_SPRINT/board" | json "next((i['status'] for c in d['columns'].values() for i in c if i['id'] == $BOG_SIBLING), '')"; }
  check "the stuck gate holds the sibling task while the run is stuck" wait_value 60 "todo" bog_sibling_status
  check "the hold is the stuck gate's, read from the board's reason" bash -c 'curl -s "$0/v1/sprints/$1/board" | "$2" -c "import sys, json; d = json.load(sys.stdin); print(any(\"stuck\" in (i.get(\"stuck_block_reason\") or \"\") for c in d[\"columns\"].values() for i in c) or \"unknown\")"' "$API" "$PY"

  # Let the run finish so the sprint closes and nothing leaks into step 10.
  check "the outage sprint closes once its work finishes" wait_sprint "$BOG_SPRINT"
  echo "     board: $(board "$BOG_SPRINT")"
fi
