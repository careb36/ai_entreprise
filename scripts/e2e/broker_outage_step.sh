#!/usr/bin/env bash
# 9g. a broker outage, the outbox replay and the stuck-task gate (issue #736).
#
# A task.assign publish that the broker cannot take must lose nothing: the row
# stays in the outbox under the same correlation id, an operator replays it,
# the poller republishes the committed message, and the worker records an
# AgentRun whose correlation_id is that same id, verified by the Verifier.
# While that run sits observably stuck (in_progress past
# RUN_WINDOW_STUCK_TASK_SECONDS), the stuck-task gate holds the sprint's
# sibling tasks back.
#
# Sourced from scripts/e2e/run.sh like wiki_step.sh. It reads the helpers run.sh
# defines (check, api, json, wait_value, task_status) and stops the outbox
# poller at the source instead of pausing a JetStream consumer: the backend's
# broker client is killed, so every publish attempt is a real failure the
# retry/backoff path counts. The rest of the stack keeps running, which is the
# point of the outbox — the database survives the broker.

echo "9g. broker outage: the outbox keeps the run, a replay delivers it, the stuck gate holds the rest"

# The backend exposes its outbox rows for an operator (id, status, retry_count
# and correlation id); the poller drains them every 2s (outbox_service).
outbox_row() {  # outbox_row <event id> <python expression over r, the row>
  api "$API/v1/admin/outbox-events?event_id=$1" | json "next((lambda r: ($2))(r) for r in d['events'] if r['id'] == $1)"
}
outbox_for_subject() {  # outbox_for_subject <subject> <backlog item id>: newest matching id
  api "$API/v1/admin/outbox-events?aggregate_type=backlog_item&aggregate_id=$2" | json \
    "next((r['id'] for r in sorted(d['events'], key=lambda r: r['id'], reverse=True) if r['payload']['subject'] == '$1'), '')"
}

# A sprint with two ready tasks: one to lose to the outage (its publish fails),
# one that must stay queued while the first is stuck. Both are Developer tasks
# on one company so the gate's sibling is the same sprint.
OUT_STARTED=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
  \"company_id\": $CID, \"sprint_name\": \"Outage 1\", \"start_date\": \"2026-01-08\", \"scope_size\": \"S\",
  \"backlog_items\": [{\"title\": \"Add outage alpha\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"},
                    {\"title\": \"Add outage beta\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"}]}")
S_OUT=$(echo "$OUT_STARTED" | json "d.get('sprint_id', '')")
ALPHA=$(echo "$OUT_STARTED" | json "d['backlog_item_ids'][0]")
BETA=$(echo "$OUT_STARTED" | json "d['backlog_item_ids'][1]")
check "the outage sprint starts with two ready tasks" test -n "$S_OUT" -a "$(echo "$OUT_STARTED" | json "len(d['backlog_item_ids'])")" = 2

# Take the broker away from the backend before alpha is dispatched. The
# task worker (which would run alpha) is stopped with it: the run cannot
# finish while the outage lasts, which is what makes it observably stuck.
check "the backend loses the broker: its outbox poller fails to publish" \
  test "$(api -X POST "$API/v1/admin/broker/outage" -H 'Content-Type: application/json' \
    -d '{"action": "stop", "components": ["backend"]}' | json "d.get('stopped', [])")" = "['backend']"

# Dispatch alpha by hand while the broker is down so its task.assign publish
# fails. With no reachable broker the poller retries the row under backoff.
DISPATCHED=$(api -X POST "$API/v1/sprints/$S_OUT/dispatch" -H 'Content-Type: application/json' -d "{\"company_id\": $CID}" | json "d.get('dispatched', -1)")
check "the dispatch asks for alpha's task to start" test "$DISPATCHED" -ge 1

SUBJECT="${NATS_NAMESPACE:+$NATS_NAMESPACE.}task.assign"
check "the failed publish is retained in the outbox, retried under backoff" \
  wait_value 30 "pending" outbox_row "$(outbox_for_subject "$SUBJECT" "$ALPHA" || echo 0)" "r['status']" 2>/dev/null || true

# The row's id and correlation id, once it exists (it is written before the
# publish attempt, in the dispatch transaction).
OUTBOX_ID=$(outbox_for_subject "$SUBJECT" "$ALPHA")
check "the outbox keeps a row for alpha's task.assign, not yet delivered" test -n "$OUTBOX_ID"
OUTBOX_CORR=$(outbox_row "$OUTBOX_ID" "r['correlation_id']")
check "the retained row carries a correlation id" test -n "$OUTBOX_CORR" -a "$OUTBOX_CORR" != None
check "the row records a failed attempt: retry_count grew and it waits its backoff" \
  test "$(outbox_row "$OUTBOX_ID" "r['retry_count'] >= 1")" = True
check "alpha's task never reached a worker: it is still in_progress, unverified" \
  test "$(task_status "$ALPHA")" = in_progress

# The broker comes back. The poller, restarted by the same call, would now
# publish on its own next poll; a replay makes the operator's recovery explicit
# and deterministic, and proves the row keeps its correlation id across it.
check "the backend gets its broker back" \
  test "$(api -X POST "$API/v1/admin/broker/outage" -H 'Content-Type: application/json' \
    -d '{"action": "start", "components": ["backend"]}' | json "d.get('started', [])")" = "['backend']"

# A support admin replays the row. Replay refuses a due pending row, so the
# step first waits for the row to be marked failed (5 attempts, backoff) — the
# terminal state an operator recovers from — then replays it.
check "the outbox row reaches failed after its attempts, keeping its correlation id" \
  wait_value 240 failed outbox_row "$OUTBOX_ID" "r['status']"
check "the failed row still carries the same correlation id" test "$(outbox_row "$OUTBOX_ID" "r['correlation_id']")" = "$OUTBOX_CORR"

REPLAY=$(api -X POST "$API/v1/admin/outbox-events/$OUTBOX_ID/replay" -H 'Content-Type: application/json')
REPLAYED_ID=$(echo "$REPLAY" | json "d.get('event_id', '')")
check "a support admin replays the failed event, and the response names its id" test "$REPLAYED_ID" = "$OUTBOX_ID"
check "the replayed event is pending again, its correlation id unchanged" \
  test "$(echo "$REPLAY" | json "d['status'], d['correlation_id']")" = "pending $OUTBOX_CORR"
check "and the row is pending in the table too" test "$(outbox_row "$OUTBOX_ID" "r['status']")" = pending

# A second replay of the now-due pending row is refused: nothing left to reset.
check "replaying the same event again is refused (409): it is already due" \
  test "$(api -o /dev/null -w '%{http_code}' -X POST "$API/v1/admin/outbox-events/$OUTBOX_ID/replay")" = 409

# The poller republishes the committed message; the worker starts alpha and
# records an AgentRun under the row's own correlation id.
check "the replayed event is published and marked completed" \
  wait_value 30 completed outbox_row "$OUTBOX_ID" "r['status']"
check "the worker records alpha's AgentRun under the row's correlation id" \
  wait_value 120 1 agent_run_with_correlation "$ALPHA" "$OUTBOX_CORR"
check "the run was verified: the Verifier recorded a verdict on it" \
  test "$(run_field "$ALPHA" "next((r['latest_verdict'] for r in d['agent_runs'] if r['correlation_id'] == '$OUTBOX_CORR'), None)")" != None

# While alpha's run is in_progress past the threshold, the gate holds beta.
# The gate only fires through dispatch_or_defer, so the step dispatches the
# sprint again and reads the stuck reason back from the response.
check "alpha's run is observably stuck: in_progress past the threshold" \
  wait_value "$TIMEOUT" in_progress task_status "$ALPHA"
GATED=$(api -X POST "$API/v1/sprints/$S_OUT/dispatch" -H 'Content-Type: application/json' -d "{\"company_id\": $CID}")
check "the stuck-task gate blocks new dispatch and names the stuck run" \
  test "$(echo "$GATED" | json "d['dispatched'], bool(d.get('stuck_block_reason'))")" = "0 True"
check "beta stays queued, never dispatched into the stuck run" test "$(task_status "$BETA")" = todo

# When alpha's run finishes, the gate lets the sprint move again.
check "the outage sprint closes once alpha's run finishes" wait_sprint "$S_OUT"
check "beta was dispatched after the stuck run cleared, and got done" \
  wait_value "$TIMEOUT" done task_status "$BETA"
