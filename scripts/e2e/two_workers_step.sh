# Step 8b of scripts/e2e/run.sh, sourced from it (the part `loop`): two real
# worker processes on one Postgres and one NATS, and one of them killed.
#
# backend/tests/test_replicas.py plays two replicas with threads. Here the
# second one is a process of its own (app.worker) beside the backend, so the
# locks go with its connections and its unacknowledged messages stay with the
# broker, as when a container dies. The fake model answers these tasks slowly
# (fake_llm.SLOW_TASK), so both processes have work and the kill lands in the
# middle of a task. Every number is read from the task events, the messages and
# the fake model's prompt log. Uses run.sh's backend_process, check, api, json,
# wait_sprint, wait_value, board, acknowledge_host, API, SANDBOX, WORK, PROMPTS
# and PY; sets W2PID, which run.sh's cleanup stops.

echo "8b. two worker processes, and one that dies in the middle of a task"
mkdir -p "$WORK/two-workers"
WORKER2_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
(backend_process app.worker:app "$WORKER2_PORT" workers) > "$WORK/worker2.log" 2>&1 & W2PID=$!
worker2_ready() { curl -s -o /dev/null -m 5 -w '%{http_code}' "http://127.0.0.1:$WORKER2_PORT/health/ready"; }
check "a second worker process is ready beside the first" wait_value 60 200 worker2_ready

TWO=$(api -X POST "$API/v1/init_company" -H 'Content-Type: application/json' -d "{
  \"company_name\": \"Two Workers Co\", \"project_path\": \"$WORK/two-workers\", \"autonomy_level\": 3, \"start_now\": false,
  \"agents\": [{\"role\": \"Developer\", \"name\": \"Dev Duo\"}, {\"role\": \"QA\", \"name\": \"QA Duo\"}, {\"role\": \"ScrumMaster\", \"name\": \"Sam Duo\"}]}" | json "d.get('company_id', '')")
[ "$SANDBOX" = host ] && acknowledge_host "$TWO" >/dev/null
slow_sprint() {  # slow_sprint <name> <title...>: starts a sprint of slow tasks; its start_sprint answer
  local name=$1 items="" title; shift
  for title in "$@"; do items="$items${items:+, }{\"title\": \"$title\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"}"; done
  api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
    \"company_id\": $TWO, \"sprint_name\": \"$name\", \"start_date\": \"2026-01-02\", \"scope_size\": \"S\", \"backlog_items\": [$items]}"
}
ran() { cat "${@:2}" 2>/dev/null | grep -o "working on: $1 [a-z]*" | sort -u | wc -l; }  # ran <title prefix> <log...>: the tasks a process worked on
asked() { grep -c "## Task: $1 " "$PROMPTS"; }  # asked <title>: how many times a Developer was given the task
task_events() { api "$API/v1/tasks/$1/events" | json "sum(1 for e in d['events'] if e['event_type'] == '$2')"; }
retrospectives() { api "$API/v1/messages?company_id=$TWO&kind=retrospective" | json "len(d['messages'])"; }

SHARED=$(slow_sprint "Shared" "Slow shared one" "Slow shared two" "Slow shared three" "Slow shared four")
S_SHARED=$(echo "$SHARED" | json "d.get('sprint_id', '')")
check "a sprint shared by the two processes closes" eval 'CID=$TWO wait_sprint "$S_SHARED"'
echo "     board: $(board "$S_SHARED")"
check "with every task done" test "$(board "$S_SHARED" | grep -o '=done' | wc -l)" = 4
check "both processes worked on it" test "$(ran "Slow shared" "$WORK/backend.log" "$WORK/worker.log")" -ge 1 -a "$(ran "Slow shared" "$WORK/worker2.log")" -ge 1
check "and each task was given to a Developer twice, its first attempt and QA's one request" test "$(for n in one two three four; do asked "Slow shared $n"; done | sort -u)" = 2
check "the sprint has one retrospective" wait_value 60 1 retrospectives

LEFT=$(slow_sprint "Left behind" "Slow left one" "Slow left two" "Slow left three" "Slow left four")
S_LEFT=$(echo "$LEFT" | json "d.get('sprint_id', '')")
# The task it holds, once the fake model has its request: killed then, with the answer pending.
for _ in $(seq 1 300); do
  HELD=$(grep -o "working on: Slow left [a-z]*" "$WORK/worker2.log" | tail -1 | sed 's/working on: //')
  [ -n "$HELD" ] && [ "$(asked "$HELD")" -ge 1 ] && break
  sleep 0.1
done
kill -9 "$W2PID"; wait "$W2PID" 2>/dev/null; W2PID=""
HELD_ID=$(echo "$LEFT" | HELD="$HELD" "$PY" -c 'import sys, json, os; print(dict(zip(("Slow left one", "Slow left two", "Slow left three", "Slow left four"), json.load(sys.stdin)["backlog_item_ids"])).get(os.environ["HELD"], ""))')
check "the second process is killed while it works on a task" test -n "$HELD_ID"
check "the first one finishes the sprint" eval 'CID=$TWO wait_sprint "$S_LEFT"'
echo "     board: $(board "$S_LEFT")"
check "with every task done" test "$(board "$S_LEFT" | grep -o '=done' | wc -l)" = 4
check "the dead process's task was recovered once, and given to a Developer once more than the others" test "$(task_events "$HELD_ID" recovered) $(asked "$HELD")" = "1 3"
check "no other task was recovered or repeated" test "$(for n in one two three four; do [ "Slow left $n" = "$HELD" ] || asked "Slow left $n"; done | sort -u)" = 2
check "and the sprint has one retrospective" wait_value 60 2 retrospectives
