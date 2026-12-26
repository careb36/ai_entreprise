#!/usr/bin/env bash
# End-to-end run of the company loop against a real stack.
#
# Starts the backend, the workspace daemon and a fake LLM proxy against a
# Postgres and a NATS you provide (docker compose up postgres nats, or any
# local pair), then drives one company through the loop and checks each
# step from the outside, through the API:
#
#   1. init_company plans the foundation sprint; its one documentation task
#      is too short for the text checks, is sent back twice and then blocked
#      for a person; the sprint closes anyway, with its retrospective, and the
#      ScrumMaster's proposal is adopted (autonomy level 3).
#      No external CLI advises any task: the console assistants were
#      removed (issue #750); the second opinion is the Architect's brief.
#   2. The blocked task is listed in the inbox.
#   3. An Architect joins the team (after the foundation sprint, so that one
#      stays as planned). start_sprint with carry_over_ids gives the blocked
#      task another attempt beside a new task; the new attempt's prompts
#      carry "Previous attempt"; the new task is delivered, reviewed, sent
#      back once, briefed by the Architect and approved; the sprint closes.
#   4. The inbox no longer lists the original task.
#   5. A person carries the blocked attempt into a third sprint (the company
#      would not, on its own); it blocks again, and this time the ScrumMaster's
#      triage is told how the company's second attempts went. The procedure
#      adopted after the foundation sprint is measured over the two sprints
#      since and kept, and the proposal prompt lists what earlier procedures
#      did. The Architect, asked again, is told how its earlier brief went.
#   6. A ticket reported through the public form is triaged by the Support
#      agent beside the reporter's choice; a support admin decides, the
#      agent's record counts the decision, and the next ticket's prompt
#      carries that record.
#   7. A run from another producer gets the Reviewer agent's suggestion.
#      Then the company connects its own provider: validated against the
#      provider's model list, suggested for the Reviewer, chosen, and the
#      next run's review reaches the proxy through that connection.
#   8. A task whose file marks authentication is approved by QA and still
#      waits for a person (the risk tier, at autonomy level 3 too); a
#      Manager accepts it.
#  8b. A second worker process shares a sprint with the backend's, then is
#      killed in the middle of a task: the first recovers it once and closes
#      the sprint once (scripts/e2e/two_workers_step.sh).
#   9. A specification and its architecture are drafted, checked, approved
#      and covered by a sprint.
#  9b. The Manager agent (issue #331): with a policy that lets it accept a
#      low-risk delivery at autonomy level 1, it accepts one alone (audited,
#      with the rule), a high-risk one still waits for the client, and the
#      client's override is counted in its record.
#  9c. A web project (issue #315): QA's test-writing task also writes a
#      Playwright smoke test per criterion, and the application check runs
#      them against the running app, after the daemon's security probe
#      (issue #540: ten WSTG items, HSTS unverifiable over plain http). The daemon is given no browser
#      (PLAYWRIGHT_BROWSERS_PATH points at an empty folder; the runner may
#      have no Playwright at all), so the run checks the plumbing and that a
#      missing browser is reported unverifiable with its reason, never a pass
#      or a refutation; the greeting, approved on that unverifiable run,
#      waits for a person at autonomy level 2 (no browser observed it).
#      tests/test_browser_smoke.py drives a real browser.
#  9d. The factory builds itself (issue #329, scripts/e2e/self_host_step.sh):
#      a "La Fabrique" company on a snapshot of this repository, its own
#      specification and architecture imported and rendered back unchanged
#      (docs/ARCHITECTURE.md, docs/adr/), issue #535 specified, its revision
#      version 2 of the one architecture (#469's covers kept), planned with
#      the acceptance tests first and run, the integration read by a person,
#      the documentation pack compiled in English and Spanish.
#  9e. A delivery naming a package no registry has is refuted by the
#      Verifier's grounded check, the reason on the task's events and board
#      (issue #549, scripts/e2e/invented_package_step.sh).
#  9f. The project wiki (issue #445, scripts/e2e/wiki_step.sh): pages compiled
#      from the records, each statement citing them, an agent's uncited one
#      only proposed, stale when a run or the disk changes a file they cite.
#  10. Every task's history is legal, read by app/history_check.py, which
#      shares no code with the readers it checks.
#  11. QA only reviewed delivered work (the fake model's order check).
#  12. The outbox sent every event the run wrote (scripts/e2e/outbox_check.py):
#      a broken one is otherwise hidden, the review cycle queues the tasks again.
#
# The steps are three parts that need nothing from each other, so a job can run
# one of them (E2E_PARTS), each on its own stack; all three run by default:
#   loop       steps 1 to 8 (loop_steps.sh) and 8b
#   delivery   steps 9, 9b, 9c (delivery_steps.sh), 9e and 9f
#   self-host  step 9d
# Steps 10 to 12 read what the parts that ran left, whichever they are.
#
# Environment (defaults in brackets):
#   E2E_PARTS [loop delivery self-host]  the parts to run, space separated
#   E2E_POSTGRES_HOST [127.0.0.1]  E2E_POSTGRES_PORT [5432]
#   E2E_POSTGRES_USER [factory]    E2E_POSTGRES_PASSWORD [$POSTGRES_PASSWORD]
#   E2E_POSTGRES_DB [factory_e2e]  (dropped and recreated on every run)
#   E2E_NATS_URL [nats://127.0.0.1:4222]
#   E2E_NATS_SERVER []             a nats-server binary: the run starts its own
#                                  broker with one user per component
#                                  (scripts/nats_config.py) instead of using
#                                  E2E_NATS_URL, and checks /health says the
#                                  backend is authenticated
#   E2E_NATS_PORT [14222]          that broker's port
#   E2E_BACKEND_PORT [18000]       E2E_LLM_PORT [15100]
#   E2E_SPLIT_WORKERS [0]          1 runs the background workers in a process of
#                                  their own (app.worker) beside the API
#   E2E_WORKER_PORT [a free port]  that process's health and metrics
#   E2E_PYTHON [python]            the backend's interpreter (poetry env)
#   E2E_WORKDIR [mktemp]           logs and the project folder
#   E2E_TIMEOUT [300]              seconds to wait for each sprint to close
#   E2E_WEB_PORT [a free port]     the port the web project's application uses
#
# Exit status is 0 only when every check passed. Logs stay in E2E_WORKDIR.
set -u
PARTS=${E2E_PARTS:-loop delivery self-host}
want() { case " $PARTS " in *" $1 "*) return 0 ;; esac; return 1; }
# A misspelt or empty part would run nothing and pass.
[ -n "${PARTS// /}" ] || { echo "E2E_PARTS names no part"; exit 2; }
for part in $PARTS; do
  case "$part" in loop|delivery|self-host) ;; *) echo "E2E_PARTS: unknown part '$part' (loop, delivery, self-host)"; exit 2 ;; esac
done
REPO=$(cd "$(dirname "$0")/../.." && pwd)
PG_HOST=${E2E_POSTGRES_HOST:-127.0.0.1}
PG_PORT=${E2E_POSTGRES_PORT:-5432}
PG_USER=${E2E_POSTGRES_USER:-factory}
PG_PASSWORD=${E2E_POSTGRES_PASSWORD:-${POSTGRES_PASSWORD:-}}
PG_DB=${E2E_POSTGRES_DB:-factory_e2e}
NATS_URL=${E2E_NATS_URL:-nats://127.0.0.1:4222}
# Keeps this run's JetStream streams and consumers apart from a stack that
# shares the same broker. Without it both use the work-queue stream
# FABRIQUE_TASKS with the consumer name "task-worker", so each silently takes
# and discards the other's task assignments.
NATS_NAMESPACE=${E2E_NATS_NAMESPACE:-e2e}
BACKEND_PORT=${E2E_BACKEND_PORT:-18000}
LLM_PORT=${E2E_LLM_PORT:-15100}
PY=${E2E_PYTHON:-python}
TIMEOUT=${E2E_TIMEOUT:-300}
# Picked at run time, never a fixed number: the self-hosted runners share one
# machine, and two e2e runs that reach step 9c together would both start the
# web project's application on the same port. The daemon refuses a port
# already in use, so the second run's greeting was never started, no browser
# check ran, no hold was placed and QA's approval closed it (run 43752094404).
WEB_PORT=${E2E_WEB_PORT:-$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')}
WORK=${E2E_WORKDIR:-$(mktemp -d -t fabrique-e2e-XXXXXX)}
rm -rf "$WORK/project" "$WORK/web" "$WORK/snapshots" "$WORK/audit"  # a reused E2E_WORKDIR starts empty: old files reach the prompts
rm -rf "$WORK/two-workers"; rm -f "$WORK/worker.log" "$WORK/worker2.log"
mkdir -p "$WORK/project" "$WORK/audit"
echo "# E2E project" > "$WORK/project/README.md"
API=http://127.0.0.1:$BACKEND_PORT
# Where agent-written code runs (DELIVERY_SANDBOX): on the host, or with
# E2E_SANDBOX=container in an ephemeral container per run, from a small image
# with pytest built here (the project's tests need it; the network is off at
# run time).
SANDBOX=${E2E_SANDBOX:-host}
SANDBOX_IMAGE=fabrique-e2e-sandbox:1
if [ "$SANDBOX" = "container" ]; then
  docker image inspect "$SANDBOX_IMAGE" >/dev/null 2>&1 \
    || printf 'FROM python:3.12-slim\nRUN pip install --no-cache-dir pytest\n' \
      | docker build -q -t "$SANDBOX_IMAGE" - >/dev/null \
    || { echo "could not build the sandbox image"; exit 2; }
  TEST_COMMAND="python -m pytest -q -p no:cacheprovider"
else
  TEST_COMMAND="$PY -m pytest -q -p no:cacheprovider"
fi
PROMPTS=$WORK/fake_llm.prompts.log
VIOLATIONS=$WORK/fake_llm.violations.log
CONNECTIONS=$WORK/fake_llm.connections.log
INTERNAL_TOKEN=e2e-internal-token
: > "$PROMPTS"; : > "$VIOLATIONS"  # a reused E2E_WORKDIR starts clean
FAILED=0
BACKEND_NATS_ENV=""
DAEMON_NATS_ENV=""
if [ -n "${E2E_NATS_SERVER:-}" ]; then
  NATS_PORT=${E2E_NATS_PORT:-14222}
  NATS_URL=nats://127.0.0.1:$NATS_PORT
  mkdir -p "$WORK/nats"
  python3 "$REPO/scripts/nats_config.py" --namespace "$NATS_NAMESPACE" --output "$WORK/nats/nats-server.conf" >/dev/null \
    || { echo "could not write the NATS configuration"; exit 2; }
  # Throwaway credentials for this run's own broker, never stored.
  E2E_NATS_BACKEND_SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
  E2E_NATS_DAEMON_SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
  NATS_BACKEND_PASSWORD=$E2E_NATS_BACKEND_SECRET NATS_DAEMON_PASSWORD=$E2E_NATS_DAEMON_SECRET \
    "$E2E_NATS_SERVER" -c "$WORK/nats/nats-server.conf" -js -sd "$WORK/nats/js" -a 127.0.0.1 -p "$NATS_PORT" \
    > "$WORK/nats.log" 2>&1 & NPID=$!
  trap 'kill $NPID 2>/dev/null' EXIT  # replaced by cleanup once the stack runs
  for _ in $(seq 1 20); do (echo > "/dev/tcp/127.0.0.1/$NATS_PORT") 2>/dev/null && break; sleep 0.5; done
  BACKEND_NATS_ENV="NATS_USER=backend NATS_PASSWORD=$E2E_NATS_BACKEND_SECRET"
  DAEMON_NATS_ENV="NATS_USER=daemon NATS_PASSWORD=$E2E_NATS_DAEMON_SECRET"
fi

check() {  # check <description> <shell test...>
  local what=$1; shift
  if "$@"; then echo "  ok   $what"; else echo "  FAIL $what"; FAILED=1; fi
}

# A bare /health is not enough: any other server on this port satisfies it.
# The agent server that also binds 127.0.0.1 on a shared host answers
# {"status":"ok"} there, so a plain `curl -sf` read "backend is up" while
# every /v1 call returned 404. Assert our payload, and name the collision
# explicitly instead of blaming the backend.
port_busy() { (echo > "/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
# The task's rework budget is 2 here (MAX_REWORKS; the deployment's default
# is 3 since issue #766): the foundation sprint's checks count two requests.
# Up means healthy, or, on the host, degraded for that reason alone: the host
# sandbox runs agent code without isolation, and /health says so (issue #766).
healthy() { curl -sf -m 2 "$API/health" | "$PY" -c '
import sys, json
d = json.load(sys.stdin)
v = d.get("verification") or {}
host = sys.argv[1] == "host" and d.get("status") == "degraded" and v.get("tests") == "on" and v.get("sandbox_default") == "host" and len(v.get("reasons") or []) == 1
sys.exit(not (d.get("status") == "healthy" or host))' "$SANDBOX" 2>/dev/null; }
# A host run needs an Owner's acknowledgement before any of its work runs
# (issue #766, services/loop/preconditions.py): said in each company's
# record, as the bench does. Prints True once recorded; nothing on a container run.
acknowledge_host() {
  api -X POST "$API/v1/companies/$1/acknowledgements" -H 'Content-Type: application/json' \
    -d '{"kind": "host_sandbox", "days": 1, "reason": "The e2e run with the fake LLM: its answers are the run'"'"'s own files, run on the host."}' \
    | json "'host_sandbox' not in (d.get('missing') or ['?'])"
}

if port_busy "$BACKEND_PORT"; then
  echo "port $BACKEND_PORT is already in use by another process."
  echo "the e2e stack cannot start: set E2E_BACKEND_PORT to a free port."
  exit 2
fi

# A fresh database: the migrations create its schema before the backend starts.
"$PY" - "$PG_HOST" "$PG_PORT" "$PG_USER" "$PG_PASSWORD" "$PG_DB" <<'EOF' || { echo "could not recreate the database"; exit 2; }
import sys
import psycopg2
host, port, user, password, db = sys.argv[1:]
conn = psycopg2.connect(host=host, port=port, user=user, password=password, dbname="postgres")
conn.autocommit = True
with conn.cursor() as cur:
    cur.execute(f'DROP DATABASE IF EXISTS "{db}"')
    # UTF8 whatever the cluster default is: sprint names carry em dashes.
    cur.execute(f"CREATE DATABASE \"{db}\" ENCODING 'UTF8' TEMPLATE template0 LC_COLLATE 'C' LC_CTYPE 'C'")
conn.close()
EOF

rm -f "$PROMPTS" "$CONNECTIONS"
FAKE_LLM_PORT=$LLM_PORT FAKE_LLM_PROMPTS=$PROMPTS FAKE_LLM_VIOLATIONS=$VIOLATIONS \
  FAKE_LLM_CONNECTIONS=$CONNECTIONS FAKE_LLM_INTERNAL_TOKEN=$INTERNAL_TOKEN "$PY" "$REPO/scripts/e2e/fake_llm.py" > "$WORK/llm.log" 2>&1 & LPID=$!
mkdir -p "$WORK/no-browsers"
# What the daemon's operator allows (vscode-daemon/operator_limits.py): the run's
# own folder, and host mode only when this run is about it.
env $DAEMON_NATS_ENV PLAYWRIGHT_BROWSERS_PATH="$WORK/no-browsers" \
  FABRIQUE_PROJECT_ROOTS="$WORK" FABRIQUE_SANDBOX_REQUIRED="$([ "$SANDBOX" = host ] && echo host)" \
  NATS_URL=$NATS_URL NATS_NAMESPACE=$NATS_NAMESPACE WORKSPACE_ROOT="$WORK/project" FABRIQUE_SNAPSHOT_STATE="$WORK/snapshots" FABRIQUE_HEARTBEAT_SECONDS=2 "$PY" "$REPO/vscode-daemon/daemon.py" > "$WORK/daemon.log" 2>&1 & DPID=$!
cleanup() { kill ${BPID:-} ${WPID:-} ${W2PID:-} $DPID $LPID ${NPID:-} 2>/dev/null; wait 2>/dev/null; }
trap cleanup EXIT
# The daemon is up before the backend starts.
for _ in $(seq 1 30); do grep -q "Daemon ready" "$WORK/daemon.log" 2>/dev/null && break; sleep 1; done
grep -q "Daemon ready" "$WORK/daemon.log" || { echo "daemon did not come up; see $WORK/daemon.log"; exit 2; }
# The schema through the migrations, and the models and the migrations must
# agree (what `alembic check` reports) before the backend starts.
(
  cd "$REPO/backend" && env POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB ALEMBIC_QUIET=1 \
    "$PY" -m alembic upgrade head && env POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB ALEMBIC_QUIET=1 \
    "$PY" -m alembic check
) > "$WORK/alembic.log" 2>&1 || { echo "the migrations did not apply cleanly, or the models and the migrations disagree; see $WORK/alembic.log"; cat "$WORK/alembic.log"; exit 2; }
backend_process() {  # backend_process <module> <port> <roles>: the API and the workers read the same settings
  cd "$REPO/backend" && exec env $BACKEND_NATS_ENV BACKEND_ROLES="$3" \
    POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB \
    NATS_URL=$NATS_URL NATS_NAMESPACE=$NATS_NAMESPACE LLM_PROXY_URL=http://127.0.0.1:$LLM_PORT NEO4J_URI=bolt://127.0.0.1:1 \
    AUTH_REQUIRED=false JWT_SECRET_KEY=e2e-secret-e2e-secret-e2e-secret-e2e \
    SUPPORT_AGENT_ENABLED=true SUPPORT_AGENT_INTERVAL_SECONDS=2 MAX_REWORKS=2 REVIEW_CYCLE_SECONDS=1 \
    DELIVERY_TESTS_ENABLED=true DELIVERY_TEST_COMMAND="$TEST_COMMAND" DELIVERY_APP_CHECK_ENABLED=true \
    DELIVERY_SANDBOX=$SANDBOX DELIVERY_SANDBOX_IMAGE=$SANDBOX_IMAGE \
    REVIEWER_AGENT_ENABLED=true REVIEWER_AGENT_INTERVAL_SECONDS=2 REVIEWER_VERIFY_GRACE_SECONDS=5 LLM_PROXY_INTERNAL_TOKEN=$INTERNAL_TOKEN PROVIDER_PRIVATE_HOSTS=127.0.0.1:$LLM_PORT \
    MANAGER_AGENT_ENABLED=true MANAGER_AGENT_INTERVAL_SECONDS=2 \
    RESEARCH_ALLOWED_HOSTS=127.0.0.1 RESEARCH_PYPI_URL=http://127.0.0.1:$LLM_PORT/pypi \
    AUTO_SELF_IMPROVEMENT_ENABLED=false AGENT_GRAPH_ENABLED=false AUDIT_LOG_PATH="$WORK/audit" \
    PYTHONPATH=.:app "$PY" -m uvicorn "$1" --host 127.0.0.1 --port "$2"
}
ROLES=api,workers
if [ "${E2E_SPLIT_WORKERS:-0}" = 1 ]; then
  ROLES=api
  WORKER_PORT=${E2E_WORKER_PORT:-$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')}
  (backend_process app.worker:app "$WORKER_PORT" workers) > "$WORK/worker.log" 2>&1 & WPID=$!
fi
(backend_process app.main:app "$BACKEND_PORT" $ROLES) > "$WORK/backend.log" 2>&1 & BPID=$!

for _ in $(seq 1 60); do healthy && break; sleep 1; done
healthy || { echo "backend did not come up; see $WORK/backend.log"; exit 2; }
echo "stack up: $API (logs in $WORK; parts: $PARTS)"
if [ -n "${WPID:-}" ]; then
  worker_ready() { curl -s -o /dev/null -m 5 -w '%{http_code}' "http://127.0.0.1:$WORKER_PORT/health/ready"; }
  for _ in $(seq 1 60); do [ "$(worker_ready)" = 200 ] && break; sleep 1; done
  check "the workers' own process is ready and the API runs none" test "$(worker_ready) $(curl -s "$API/health" | "$PY" -c 'import sys, json; print(json.load(sys.stdin)["workers"]["state"])')" = "200 elsewhere"
fi
if [ "$SANDBOX" = host ]; then
  check "/health says degraded on the host, with the host sandbox as its reason" test "$(curl -s "$API/health" | "$PY" -c 'import sys, json; d = json.load(sys.stdin); print(d["status"], d["verification"]["sandbox_default"], "without isolation" in " ".join(d["verification"]["reasons"]))')" = "degraded host True"
fi
if [ -n "${E2E_NATS_SERVER:-}" ]; then
  check "the backend is authenticated on its own broker" test "$(curl -s "$API/health" | "$PY" -c 'import sys, json; n = json.load(sys.stdin)["nats"]; print(n["authenticated"] and n["connected"])')" = True
fi

api() { curl -s "$@"; }
json() { "$PY" -c "import sys, json; d = json.load(sys.stdin); print($1)"; }
sprint_status() { api "$API/v1/sprints?company_id=$CID" | json "next((s['status'] for s in d if s['id'] == $1), '')"; }
board() { api "$API/v1/sprints/$1/board" | json "' '.join(f\"{i['title']}={i['status']}\" for c in d['columns'].values() for i in c)"; }
wait_sprint() {  # wait_sprint <sprint id>
  local start=$SECONDS
  while (( SECONDS - start < TIMEOUT )); do
    [ "$(sprint_status "$1")" = "completed" ] && return 0
    sleep 1
  done
  return 1
}
wait_value() {  # wait_value <seconds> <expected> <command...>: true once the command prints <expected>
  local deadline=$((SECONDS + $1)) expected=$2; shift 2
  while (( SECONDS < deadline )); do [ "$("$@")" = "$expected" ] && return 0; sleep 1; done
  [ "$("$@")" = "$expected" ]
}
# The daemon's protocol and heartbeat (vscode-daemon/protocol/PROTOCOL.md):
# the backend observes a beat on its own clock and speaks the daemon's protocol.
daemon_liveness() { api "$API/v1/workspace/status" | json "(d['liveness']['source'], d['liveness']['state'], d['protocol']['state'], d['state'])"; }
check "the backend observed the daemon's heartbeat and speaks its protocol" wait_value 20 "('heartbeat', 'online', 'compatible', 'connected')" daemon_liveness
# A sprint reads "completed" moments before the close writes the rest (the
# retrospective, the procedures' outcomes and proposals), so those checks wait.
messages_of_kind() { api "$API/v1/messages?company_id=$CID&kind=$1" | json "len(d['messages'])"; }
retry_decisions() { api "$API/v1/messages?company_id=$CID&kind=decision" | json "sum(1 for m in d['messages'] if m['body'].startswith('Triage decision: another attempt'))"; }
active_procedures() { api "$API/v1/procedures?company_id=$CID" | json "sum(1 for p in d['procedures'] if p['status'] == 'active')"; }
procedure_result() { api "$API/v1/procedures?company_id=$CID" | json "next(((p['outcome'] or {}).get('result', '') for p in d['procedures'] if p['title'] == '$1'), '')"; }
prompt_seen() { if [ "$(grep -c "$1" "$PROMPTS")" -ge 1 ]; then echo yes; else echo no; fi; }
brief_counts() { api "$API/v1/sprints?company_id=$CID" | json "next((a['advised']['total'], a['advised']['done'], a['advised']['rework']) for s in d if s['id'] == $1 for a in [s['architect_advice']])"; }

if want loop; then . "$REPO/scripts/e2e/loop_steps.sh"; fi  # 1 to 8
if want loop; then . "$REPO/scripts/e2e/two_workers_step.sh"; fi  # 8b
if want delivery; then . "$REPO/scripts/e2e/delivery_steps.sh"; fi  # 9, 9b, 9c
if want self-host; then . "$REPO/scripts/e2e/self_host_step.sh"; fi  # 9d (issue #329)
if want delivery; then
  . "$REPO/scripts/e2e/invented_package_step.sh"  # 9e (issue #549)
  . "$REPO/scripts/e2e/wiki_step.sh"  # 9f (issue #445)
fi

echo "10. every task's history, read independently"
# app/history_check.py imports none of the production readers it checks.
HISTORY=$(cd "$REPO/backend" && POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER \
  POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB PYTHONPATH=.:app "$PY" app/history_check.py 2>&1)
check "no illegal history (done without approval or verified delivery, carried twice, stray decision)" test "$(echo "$HISTORY" | tail -1)" = "0 illegal history(ies)"
echo "$HISTORY" | grep -v "illegal history" | sed 's/^/       /'

echo "11. the loop's order, seen from the model"
check "QA only reviewed delivered work, the files that delivery wrote" test ! -s "$VIOLATIONS"
[ -s "$VIOLATIONS" ] && sed 's/^/       /' "$VIOLATIONS"

echo "12. the outbox, read in the database"
OUTBOX=$(POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER \
  POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB "$PY" "$REPO/scripts/e2e/outbox_check.py" 2>&1)
check "every event the run wrote was sent, at the first attempt" test "$OUTBOX" = sent
[ "$OUTBOX" = sent ] || echo "$OUTBOX" | sed 's/^/       /'

echo "backend errors (Neo4j aside): $(cat "$WORK/backend.log" "$WORK/worker.log" "$WORK/worker2.log" 2>/dev/null | grep '"level": "ERROR"' | grep -vc Neo4j)"
if [ "$FAILED" = 0 ]; then echo "E2E PASSED ($PARTS)"; else echo "E2E FAILED (logs in $WORK)"; fi
exit $FAILED
