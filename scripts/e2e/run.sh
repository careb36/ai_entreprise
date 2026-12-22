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
#
# Environment (defaults in brackets):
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
#   E2E_PYTHON [python]            the backend's interpreter (poetry env)
#   E2E_WORKDIR [mktemp]           logs and the project folder
#   E2E_TIMEOUT [300]              seconds to wait for each sprint to close
#   E2E_WEB_PORT [a free port]     the port the web project's application uses
#
# Exit status is 0 only when every check passed. Logs stay in E2E_WORKDIR.
set -u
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
env $DAEMON_NATS_ENV PLAYWRIGHT_BROWSERS_PATH="$WORK/no-browsers" \
  NATS_URL=$NATS_URL NATS_NAMESPACE=$NATS_NAMESPACE WORKSPACE_ROOT="$WORK/project" FABRIQUE_SNAPSHOT_STATE="$WORK/snapshots" FABRIQUE_HEARTBEAT_SECONDS=2 "$PY" "$REPO/vscode-daemon/daemon.py" > "$WORK/daemon.log" 2>&1 & DPID=$!
cleanup() { kill ${BPID:-} $DPID $LPID ${NPID:-} 2>/dev/null; wait 2>/dev/null; }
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
(
  cd "$REPO/backend" && exec env $BACKEND_NATS_ENV \
    POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB \
    NATS_URL=$NATS_URL NATS_NAMESPACE=$NATS_NAMESPACE LLM_PROXY_URL=http://127.0.0.1:$LLM_PORT NEO4J_URI=bolt://127.0.0.1:1 \
    AUTH_REQUIRED=false JWT_SECRET_KEY=e2e-secret-e2e-secret-e2e-secret-e2e \
    SUPPORT_AGENT_ENABLED=true SUPPORT_AGENT_INTERVAL_SECONDS=2 MAX_REWORKS=2 \
    DELIVERY_TESTS_ENABLED=true DELIVERY_TEST_COMMAND="$TEST_COMMAND" DELIVERY_APP_CHECK_ENABLED=true \
    DELIVERY_SANDBOX=$SANDBOX DELIVERY_SANDBOX_IMAGE=$SANDBOX_IMAGE \
    REVIEWER_AGENT_ENABLED=true REVIEWER_AGENT_INTERVAL_SECONDS=2 REVIEWER_VERIFY_GRACE_SECONDS=5 LLM_PROXY_INTERNAL_TOKEN=$INTERNAL_TOKEN PROVIDER_PRIVATE_HOSTS=127.0.0.1:$LLM_PORT \
    MANAGER_AGENT_ENABLED=true MANAGER_AGENT_INTERVAL_SECONDS=2 \
    RESEARCH_ALLOWED_HOSTS=127.0.0.1 RESEARCH_PYPI_URL=http://127.0.0.1:$LLM_PORT/pypi \
    AUTO_SELF_IMPROVEMENT_ENABLED=false AGENT_GRAPH_ENABLED=false AUDIT_LOG_PATH="$WORK/audit" \
    PYTHONPATH=.:app "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$BACKEND_PORT"
) > "$WORK/backend.log" 2>&1 & BPID=$!

for _ in $(seq 1 60); do healthy && break; sleep 1; done
healthy || { echo "backend did not come up; see $WORK/backend.log"; exit 2; }
echo "stack up: $API (logs in $WORK)"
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
    sleep 3
  done
  return 1
}
wait_value() {  # wait_value <seconds> <expected> <command...>: true once the command prints <expected>
  local deadline=$((SECONDS + $1)) expected=$2; shift 2
  while (( SECONDS < deadline )); do [ "$("$@")" = "$expected" ] && return 0; sleep 2; done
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

echo "1. init_company → foundation sprint"
# On the host the foundation sprint waits, planned, for the acknowledgement.
START_NOW=true; [ "$SANDBOX" = host ] && START_NOW=false
COMPANY=$(api -X POST "$API/v1/init_company" -H 'Content-Type: application/json' -d "{
  \"company_name\": \"E2E Co\", \"project_path\": \"$WORK/project\", \"autonomy_level\": 3, \"start_now\": $START_NOW,
  \"agents\": [{\"role\": \"Developer\", \"name\": \"Dev Ana\"}, {\"role\": \"QA\", \"name\": \"QA Quinn\"}, {\"role\": \"ScrumMaster\", \"name\": \"Sam\"}]}")
CID=$(echo "$COMPANY" | json "d.get('company_id', '')")
S0=$(echo "$COMPANY" | json "d.get('sprint_id', '')")
[ -n "$CID" ] && [ -n "$S0" ] || { echo "init_company failed: $COMPANY"; exit 2; }
if [ "$SANDBOX" = host ]; then
  check "without the acknowledgement the host run's sprint does not start (409)" test "$(api -o /dev/null -w '%{http_code}' -X POST "$API/v1/sprints/$S0/start")" = 409
  check "an Owner acknowledges the host sandbox in the company's record" test "$(acknowledge_host "$CID")" = True
  check "the foundation sprint starts once acknowledged" test "$(api -X POST "$API/v1/sprints/$S0/start" | json "d.get('status', '')")" = active
fi
check "the foundation sprint closes" wait_sprint "$S0"
echo "     board: $(board "$S0")"
check "its task is blocked for a person" test "$(board "$S0")" = "Create testing strategy document=blocked"
check "the quality gate asked for rework twice" test "$(api "$API/v1/messages?company_id=$CID&kind=request" | json "len(d['messages'])")" = 2
check "the ScrumMaster posted the retrospective" wait_value 60 1 messages_of_kind retrospective
check "the ScrumMaster answered the escalation" wait_value 60 1 retry_decisions
check "a procedure was proposed and adopted (autonomy 3)" wait_value 60 1 active_procedures

echo "2. the inbox"
BLOCKED_ID=$(api "$API/v1/inbox?company_id=$CID" | json "d['blocked_tasks'][0]['id'] if d['blocked_tasks'] else ''")
check "lists the blocked task" test -n "$BLOCKED_ID"

echo "3. start_sprint with carry_over_ids"
# The company hires an Architect after its foundation sprint, which stays as planned.
check "an Architect joins the team" test "$(api -X POST "$API/v1/agents" -H 'Content-Type: application/json' -d "{\"company_id\": $CID, \"role\": \"Architect\", \"name\": \"Ari\"}" | json "d.get('role', '')")" = Architect
NEW=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
  \"company_id\": $CID, \"sprint_name\": \"Sprint 1\", \"start_date\": \"2026-01-02\", \"scope_size\": \"S\",
  \"backlog_items\": [{\"title\": \"Add parser\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"}],
  \"carry_over_ids\": [${BLOCKED_ID:-0}]}")
S1=$(echo "$NEW" | json "d.get('sprint_id', '')")
check "the sprint starts with two tasks" test "$(echo "$NEW" | json "len(d.get('backlog_item_ids', []))")" = 2
check "Sprint 1 closes" wait_sprint "$S1"
echo "     board: $(board "$S1")"
check "the new task is done and the retried one blocked again" test "$(board "$S1")" = "Add parser=done Create testing strategy document=blocked"
# The console assistants were removed (issue #750): no prompt carries a CLI's notes.
check "no external CLI's notes reached a prompt" test "$(grep -c 'External Console Assistant Notes' "$PROMPTS")" = 0
check "the factory's standards bind the Developer before the task, and QA's review" test "$(prompt_seen "## Quality standards.*STD-SEC-1 No secret in the repository, ever \[checked\].*## Task: Add parser")" = yes -a "$(prompt_seen "reviewing the following deliverable for the task: 'Add parser'.*## Quality standards.*STD-QA-2 Review against the criteria")" = yes
# Since issue #750 QA consults the Architect too: its retried, high-priority
# document is briefed beside the new task, and draws the gate's two requests.
check "the Architect briefed the new task and QA's retried document; the task got done, the document drew two requests after its brief" test "$(brief_counts "$S1")" = "(2, 1, 2)"
check "its brief reached the next attempt's prompt" test "$(prompt_seen "## Task: Add parser.*Reuse the existing module layout")" = yes
check "the sprint list counts it as a briefed second attempt, not done" test "$(api "$API/v1/sprints?company_id=$CID" | json "next(s['second_attempts'] for s in d if s['id'] == $S1)")" = "{'total': 1, 'done': 0, 'briefed': 1, 'briefed_done': 0}"
check "the retried task's prompts carry the previous attempt" test "$(grep -c '## Previous attempt' "$PROMPTS")" -ge 1
check "and the ScrumMaster's brief" test "$(grep -c 'Brief for the next attempt: Write the full document' "$PROMPTS")" -ge 1
check "files were written to the project" test -f "$WORK/project/src/add_parser.py" -a -f "$WORK/project/tests/test_add_parser.py"
check "the delivery was verified" test "$(api "$API/v1/agent_runs?company_id=$CID" | json "sum(1 for r in d['agent_runs'] if r['status'] == 'verified')")" -ge 1

echo "4. the inbox after the carry-over"
check "no longer lists the original task" test "$(api "$API/v1/inbox?company_id=$CID" | json "[t['id'] for t in d['blocked_tasks']]")" != "[$BLOCKED_ID]"
check "lists the new attempt" test "$(api "$API/v1/inbox?company_id=$CID" | json "len(d['blocked_tasks'])")" = 1
check "counts no run of the company's own for a person" test "$(api "$API/v1/inbox?company_id=$CID" | json "d['pending_runs']")" = 0

echo "5. a third attempt, carried by a person"
ATTEMPT2=$(api "$API/v1/inbox?company_id=$CID" | json "d['blocked_tasks'][0]['id'] if d['blocked_tasks'] else ''")
NEW2=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
  \"company_id\": $CID, \"sprint_name\": \"Sprint 2\", \"start_date\": \"2026-01-03\", \"scope_size\": \"S\",
  \"backlog_items\": [{\"title\": \"Add formatter\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"}],
  \"carry_over_ids\": [${ATTEMPT2:-0}]}")
S2=$(echo "$NEW2" | json "d.get('sprint_id', '')")
check "the sprint starts with two tasks" test "$(echo "$NEW2" | json "len(d.get('backlog_item_ids', []))")" = 2
check "Sprint 2 closes" wait_sprint "$S2"
echo "     board: $(board "$S2")"
check "the new task is done and the carried one blocked a third time" test "$(board "$S2")" = "Add formatter=done Create testing strategy document=blocked"
check "its triage was told how earlier second attempts went" test "$(grep -c 'How second attempts went in this company' "$PROMPTS")" -ge 1
check "with the numbers counted from the boards" test "$(grep -c '0 of 1 tasks carried into another sprint got done. With a brief from you: 0 of 1; without one: 0 of 0.' "$PROMPTS")" -ge 1
check "the procedure adopted after the foundation sprint was measured and kept" wait_value 60 kept procedure_result "Cover edge cases"
check "the proposal prompt listed what earlier procedures did" wait_value 60 yes prompt_seen '"Cover edge cases" (Developer, v1): kept, rework per task'
check "the Architect, asked again, was told how its earlier brief went" test "$(prompt_seen "Task: Add formatter.*earlier briefs.*Tasks you briefed: 1 of 2 got done, 1.00 rework requests per task")" = yes
check "the sprint list counts the briefed third attempt, not done" test "$(api "$API/v1/sprints?company_id=$CID" | json "next(s['second_attempts'] for s in d if s['id'] == $S2)")" = "{'total': 1, 'done': 0, 'briefed': 1, 'briefed_done': 0}"
check "the inbox lists only the latest attempt" test "$(api "$API/v1/inbox?company_id=$CID" | json "[t['sprint_id'] for t in d['blocked_tasks']]")" = "[$S2]"

echo "6. the help desk"
# Authentication is off, so every caller acts as a support admin.
report_bug() {  # report_bug <title> [extra JSON fields]
  api -X POST "$API/v1/support/report_bug" -H 'Content-Type: application/json' -d "{
  \"title\": \"$1\", \"description\": \"It spins forever.\", \"severity\": \"low\", \"reporter_email\": \"ana@e2e.test\"${2:+, $2}}" | json "d.get('ticket_num', '')"; }
ticket() { api "$API/v1/support/tickets/$1" | json "$2"; }
T1=$(report_bug "Board does not load" '"category": "bug"')
check "the Support agent triages a ticket from the public form" wait_value 60 "Support agent high" ticket "$T1" "d['triaged_by'], d['suggested_severity']"
check "beside the reporter's choice, which stays as reported" test "$(ticket "$T1" "d['severity'], d['category'], d['suggested_category']")" = "low bug bug"
check "and writes the reporter a first reply" test "$(ticket "$T1" "bool(d['agent_reply'])")" = True
check "its first prompt has no record yet" test "$(prompt_seen "TICKET $T1 .*How your earlier suggestions")" = no
DECIDED=$(api -X PATCH "$API/v1/support/tickets/$T1" -H 'Content-Type: application/json' -d '{"status": "in_progress", "severity": "high", "category": "incident"}' | json "d.get('decided_severity'), d.get('decided_category')")
check "a support admin decides impact and category" test "$DECIDED" = "high incident"
check "the decision sits beside both claims" test "$(ticket "$T1" "d['severity'], d['suggested_category'], d['decided_category'], d['decided_by']")" = "low bug incident support admin"
record_row() { api "$API/v1/support/agent_record" | json "[(f, t['decided'], t['agent_agreed'], t['agent_unusable'], t['reporter_chose'], t['reporter_agreed']) for f, t in sorted(d.items())]"; }
check "the agent's record counts it against the agent and the reporter" test "$(record_row)" = "[('category', 1, 0, 0, 1, 0), ('severity', 1, 1, 0, 1, 0)]"
DECIDED_AT=$(ticket "$T1" "d['decided_at']")
RESAVED=$(api -X PATCH "$API/v1/support/tickets/$T1" -H 'Content-Type: application/json' -d '{"status": "waiting", "severity": "high"}' | json "d.get('status', '')")
check "saving the same decision again does not decide anew" test "$RESAVED" = waiting -a "$(ticket "$T1" "d['decided_at']")" = "$DECIDED_AT"
T2=$(report_bug "Sprint page is blank")
check "a reporter who chose no category has none" test "$(ticket "$T2" "d['category']")" = None
check "the next ticket is triaged" wait_value 60 "Support agent high" ticket "$T2" "d['triaged_by'], d['suggested_severity']"
check "with that record in its prompt" test "$(prompt_seen "TICKET $T2 .*severity: yours matched 1 of 1; the reporter's own choice matched 0 of 1.*category: yours matched 0 of 1")" = yes

echo "7. the Reviewer agent"
# A run from another producer waits for a person; the agent suggests, beside the approval.
ingest_run() {  # ingest_run <external_ref> <claims JSON>
  api -X POST "$API/v1/agent_runs" -H 'Content-Type: application/json' -d "{
  \"company_id\": $CID, \"external_ref\": \"$1\", \"producer\": \"github\", \"agent_role\": \"Developer\",
  \"claims\": $2, \"artifact\": \"diff --git a/app.py b/app.py\\n+print('hi')\\n\"}" | json "d['id']"; }
run_field() { api "$API/v1/agent_runs/$1?company_id=$CID" | json "$2"; }
R1=$(ingest_run "pr-101" '{"files": ["app.py"], "summary": "Adds a greeting"}')
VERDICT=$(api -X POST "$API/v1/agent_runs/$R1/verify" -H 'Content-Type: application/json' -d "{\"company_id\": $CID, \"evidence\": {}}" | json "d['verdict']")
check "the Reviewer agent suggests on a run from another producer" wait_value 60 "Reviewer agent approved" run_field "$R1" "d['reviewed_by'], d['suggested_decision']"
check "beside no approval: a person still decides" test "$(api "$API/v1/agent_runs?company_id=$CID&exclude_in_house=true" | json "next(r['latest_approval'] for r in d['agent_runs'] if r['id'] == $R1)")" = None
check "its prompt carried the Verifier's verdict as an observation, and no record yet" test "$(prompt_seen "RUN pr-101 v1 .*Verifier's verdict: $VERDICT")" = yes -a "$(prompt_seen "RUN pr-101 v1 .*How your earlier suggestions")" = no
DECISION=$(api -X POST "$API/v1/agent_runs/$R1/approve" -H 'Content-Type: application/json' -d "{\"company_id\": $CID, \"approver_name\": \"ana\", \"decision\": \"rejected\", \"feedback\": \"Not this sprint\", \"rejection_category\": \"scope\"}" | json "d['decision']")
check "a Manager decides against it, and the suggestion stays beside the decision" test "$DECISION" = rejected -a "$(run_field "$R1" "d['suggested_decision']")" = approved
reviewer_record() { api "$API/v1/agent_runs/reviewer_record?company_id=$CID" | json "d['decided'], d['agent_agreed'], d['agent_unusable'], d['verifier_called'], d['verifier_agreed']"; }
case "$VERDICT" in verified) EXPECTED="1 0 0 1 0";; refuted) EXPECTED="1 0 0 1 1";; *) EXPECTED="1 0 0 0 0";; esac
check "the agent's record counts the miss, beside the Verifier's verdict ($VERDICT)" test "$(reviewer_record)" = "$EXPECTED"
R2=$(ingest_run "pr-102" '{"files": ["app.py"], "summary": "Adds a farewell"}')
check "the next run is reviewed" wait_value 60 "Reviewer agent approved" run_field "$R2" "d['reviewed_by'], d['suggested_decision']"
check "with that record in its prompt" test "$(prompt_seen "RUN pr-102 v1 .*yours matched 0 of 1")" = yes

echo "7b. the company's own provider connection"
# The fake proxy plays the provider too: /provider/v1/models answers the key. It is on loopback, so the operator lists its host and port.
check "a private address the operator did not list is refused, naming the setting" test "$(api -w ' %{http_code}' -X POST "$API/v1/companies/$CID/providers" -H 'Content-Type: application/json' -d '{"provider": "openai-compatible", "name": "Unlisted", "base_url": "http://127.0.0.1:1/v1"}' | grep -c 'PROVIDER_PRIVATE_HOSTS.* 422$')" = 1
CONN_BODY="{\"provider\": \"deepseek\", \"name\": \"E2E DeepSeek\", \"base_url\": \"http://127.0.0.1:$LLM_PORT/provider/v1\", \"api_key\": \"e2e-provider-key\"}"
CONN_JSON=$(api -X POST "$API/v1/companies/$CID/providers" -H 'Content-Type: application/json' -d "$CONN_BODY"); CONN=$(echo "$CONN_JSON" | json "d['id']")
check "a Manager connects the company's provider, and the key is never returned" test "$(echo "$CONN_JSON" | json "d['api_key_set'], 'e2e-provider-key' in json.dumps(d)")" = "True False"
check "the validation lists the provider's models with the key" test "$(api -X POST "$API/v1/companies/$CID/providers/$CONN/validate" | json "d['provider']['validation_ok'], sorted(d['provider']['listed_models'])")" = "True ['deepseek-v4-flash', 'e2e-unlisted-elsewhere']"
CONN_MODEL="conn:$CONN:deepseek-v4-flash"
check "the Reviewer's suggestion is the listed model the catalogue describes" test "$(api "$API/v1/companies/$CID/model_suggestions" | json "d['suggestions']['Reviewer']['model']")" = "$CONN_MODEL"
check "a Manager chooses it for the Reviewer" test "$(api -X PUT "$API/v1/companies/$CID/model_settings" -H 'Content-Type: application/json' -d "{\"role_models\": {\"Reviewer\": \"$CONN_MODEL\"}}" | json "d['effective']['Reviewer']")" = "{'model': '$CONN_MODEL', 'source': 'role'}"
R3=$(ingest_run "pr-103" '{"files": ["app.py"], "summary": "Adds a toast"}')
check "the next run is reviewed" wait_value 60 "Reviewer agent approved" run_field "$R3" "d['reviewed_by'], d['suggested_decision']"
check "that review reached the proxy through the company's connection, with its key and the model it listed" test "$("$PY" -c "import json, sys; rows = [json.loads(l) for l in open(sys.argv[1])]; print([(r['model'], r['base_url'], r['key_ok'], r['destination']) for r in rows if r['run'] == 'pr-103'][:1])" "$CONNECTIONS" 2>/dev/null)" = "[('deepseek-v4-flash', 'http://127.0.0.1:$LLM_PORT/provider/v1', True, {'operator_allowed': True})]"
check "and only that review: the other roles kept the deployment's models" test "$("$PY" -c "import json, sys; print(sorted({json.loads(l)['run'] for l in open(sys.argv[1])}))" "$CONNECTIONS")" = "['pr-103']"
api -X PUT "$API/v1/companies/$CID/model_settings" -H 'Content-Type: application/json' -d '{"role_models": {}}' > /dev/null

echo "8. a high-risk delivery waits for a person"
# Its file name marks authentication (services/risk.py): QA's approval does
# not close it, at autonomy level 3 too; a Manager accepts it.
NEW3=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
  \"company_id\": $CID, \"sprint_name\": \"Sprint 3\", \"start_date\": \"2026-01-04\", \"scope_size\": \"S\",
  \"backlog_items\": [{\"title\": \"Add login check\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"}]}")
S3=$(echo "$NEW3" | json "d.get('sprint_id', '')")
RISKY=$(echo "$NEW3" | json "d.get('backlog_item_ids', [''])[0]")
check "Sprint 3 closes around the held task" wait_sprint "$S3"
check "QA approved it, and it waits for a person" test "$(board "$S3")" = "Add login check=blocked"
check "the inbox lists it as a high-risk hold" test "$(api "$API/v1/inbox?company_id=$CID" | json "[(t['title'], t['risk_hold'], 'authentication: src/add_login_check.py' in t['reason']) for t in d['blocked_tasks'] if t['sprint_id'] == $S3]")" = "[('Add login check', True, True)]"
ACCEPTED=$(api -X PATCH "$API/v1/backlog/$RISKY" -H 'Content-Type: application/json' -d '{"status": "done", "comment": "High-risk delivery accepted by a person."}' | json "d.get('status', '')")
check "a Manager accepts it" test "$ACCEPTED" = done -a "$(board "$S3")" = "Add login check=done"

echo "9. a specification and its architecture: drafted, checked, approved, covered by a sprint"
spec_field() { api "$API/v1/specifications/$1?company_id=$CID" | json "$2"; }
SPEC=$(api -X POST "$API/v1/specifications/draft" -H 'Content-Type: application/json' -d "{\"company_id\": $CID, \"brief\": \"A greeting service for the e2e run.\"}")
SPEC_ID=$(echo "$SPEC" | json "d.get('id', '')")
check "the PO drafted it from the brief, numbered by the backend" test "$(echo "$SPEC" | json "d['drafted_by'], [c['id'] for r in d['requirements'] for c in r['criteria']]")" = "PO ['REQ-1.1', 'REQ-1.2', 'REQ-2.1']"
check "the check blocks it: a target without a number and an open question" test "$(echo "$SPEC" | json "sorted((f['where'], f['code']) for f in d['check']['findings'] if f['severity'] == 'blocking')")" = "[('NFR-1', 'no_number'), ('Q1', 'open_question')]"
check "approval is refused while it blocks" test "$(api -o /dev/null -w '%{http_code}' -X POST "$API/v1/specifications/$SPEC_ID/approve")" = 409
ANSWERED=$(api -X POST "$API/v1/specifications/$SPEC_ID/questions/0" -H 'Content-Type: application/json' -d '{"answer": "No, English only."}' | json "d['questions'][0]['answer']")
check "a person answers the PO's question" test "$ANSWERED" = "No, English only."
REVISED=$(api -X POST "$API/v1/specifications/draft" -H 'Content-Type: application/json' -d "{\"company_id\": $CID, \"brief\": \"A greeting service for the e2e run.\", \"specification_id\": $SPEC_ID}")
check "the PO revised it from the answer, and the check passes" test "$(echo "$REVISED" | json "d['id'] == $SPEC_ID, d['check']['ok'], d['questions'][0]['answer']")" = "True True No, English only."
check "the revision prompt carried the answer" test "$(prompt_seen "A: No, English only.")" = yes
check "a person approves it" test "$(api -X POST "$API/v1/specifications/$SPEC_ID/approve" | json "d['status']")" = approved
ARCH=$(api -X POST "$API/v1/architectures/draft" -H 'Content-Type: application/json' -d "{\"specification_id\": $SPEC_ID}")
ARCH_ID=$(echo "$ARCH" | json "d.get('id', '')")
check "the Architect designed it from the approved specification, numbered by the backend" test "$(echo "$ARCH" | json "d['drafted_by'], [m['id'] for m in d['modules']], d['interfaces'][0]['module_id'], d['interfaces'][0]['consumers']")" = "Architect ['MOD-1', 'MOD-2'] MOD-1 ['MOD-2']"
check "its prompt carried the specification's criteria" test "$(prompt_seen "the Architect of an AI software factory.*REQ-2.1: given two greetings answered")" = yes
check "the Architect looked pytest up at the registry through the research tools, and the draft keeps the source as an observation" test "$(echo "$ARCH" | json "[(s['tool'], s['package'], s['ecosystem'], s['status'], s['allowed'], len(s['sha256']), s['url']) for s in d['sources']]")" = "[('package', 'pytest', 'pypi', 200, True, 64, 'http://127.0.0.1:$LLM_PORT/pypi/pytest/json')]" -a "$(prompt_seen "the Architect of an AI software factory.*## Sources")" = yes
check "the PO consulted nothing, and its draft says so" test "$(echo "$SPEC" | json "d['sources']")" = "[]"
check "the check blocks it on the open question" test "$(echo "$ARCH" | json "[(f['where'], f['code']) for f in d['check']['findings'] if f['severity'] == 'blocking']")" = "[('Q1', 'open_question')]"
check "a person answers the Architect's question" test "$(api -X POST "$API/v1/architectures/$ARCH_ID/questions/0" -H 'Content-Type: application/json' -d '{"answer": "Per process."}' | json "d['questions'][0]['answer']")" = "Per process."
check "the Architect's revision carried the answer, and the check passes" test "$(api -X POST "$API/v1/architectures/draft" -H 'Content-Type: application/json' -d "{\"specification_id\": $SPEC_ID, \"architecture_id\": $ARCH_ID}" | json "d['id'] == $ARCH_ID, d['check']['ok']")" = "True True" -a "$(prompt_seen "A: Per process.")" = yes
check "a person approves the architecture" test "$(api -X POST "$API/v1/architectures/$ARCH_ID/approve" | json "d['status']")" = approved
WRITTEN=$(api -X POST "$API/v1/architectures/$ARCH_ID/write")
check "it is written to the repository, and the daemon's hash of the file is kept" test "$(echo "$WRITTEN" | json "d['written_path']")" = docs/ARCHITECTURE.md -a "$(echo "$WRITTEN" | json "d['written_sha256']")" = "$(sha256sum "$WORK/project/docs/ARCHITECTURE.md" | cut -d' ' -f1)"
check "the document names the modules and the decision" test "$(grep -c '### MOD-2: Counter\|### ADR-1: Standard library only' "$WORK/project/docs/ARCHITECTURE.md")" = 2
PLAN=$(api -X POST "$API/v1/plan_sprint" -H 'Content-Type: application/json' -d "{\"company_id\": $CID, \"scope_size\": \"S\", \"specification_id\": $SPEC_ID}")
check "the planning prompt carried the approved architecture" test "$(prompt_seen "the PO. Plan a sprint from the specification below.*Architecture (approved).*MOD-1: Greeter")" = yes
check "the PO planned tasks that name the criteria they cover; nothing uncovered" test "$(echo "$PLAN" | json "[t['covers'] for t in d['tasks'] if not t['kind']], d['uncovered']")" = "[['REQ-1.1', 'REQ-1.2'], ['REQ-2.1']] []"
check "QA's test-writing task of each requirement comes first, and each implementation waits for its tests" test "$(echo "$PLAN" | json "[(t['kind'], t['assignee'], t['depends_on']) for t in d['tasks']]")" = "[('acceptance_tests', 'QA', []), ('acceptance_tests', 'QA', []), (None, 'Developer', [0]), (None, 'Developer', [1, 2])]"
check "and the counter after the greeting, by position" test "$(echo "$PLAN" | json "d['tasks'][3]['depends_on'][-1]")" = 2
check "the PO suggested the sprint's team, with QA added for its test-writing tasks, and said why" test "$(echo "$PLAN" | json "d['suggested_team'], d['team_reasons'], d['team_selection']")" = "['Developer', 'QA'] {'Developer': 'the greeting is code to write and test'} suggested"
NEW4=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
  \"company_id\": $CID, \"sprint_name\": \"Greeting 1\", \"start_date\": \"2026-01-05\", \"scope_size\": \"S\", \"specification_id\": $SPEC_ID,
  \"team\": $(echo "$PLAN" | json "json.dumps(d['suggested_team'])"), \"suggested_team\": $(echo "$PLAN" | json "json.dumps(d['suggested_team'])"),
  \"backlog_items\": $(echo "$PLAN" | json "json.dumps(d['tasks'])")}")
S4=$(echo "$NEW4" | json "d.get('sprint_id', '')")
check "the sprint starts from the specification" test "$(api "$API/v1/sprints/$S4/board" | json "d['sprint']['specification_id']")" = "$SPEC_ID"
check "the sprint keeps the team a Manager confirmed from the PO's suggestion" test "$(api "$API/v1/sprints/$S4/board" | json "d['sprint']['team'], d['sprint']['team_source']")" = "['Developer', 'QA'] suggested"
TESTS2_ID=$(echo "$NEW4" | json "d['backlog_item_ids'][1]")
GREETING_ID=$(echo "$NEW4" | json "d['backlog_item_ids'][2]")
check "the counter waits for its tests and for the greeting on the board" test "$(api "$API/v1/sprints/$S4/board" | json "next((i['depends_on'], i['waiting_for'], i['kind']) for c in d['columns'].values() for i in c if i['title'] == 'Add greeting counter')")" = "([$TESTS2_ID, $GREETING_ID], [$TESTS2_ID, $GREETING_ID], None)"
check "Greeting 1 closes" wait_sprint "$S4"
check "the four tasks got done" test "$(api "$API/v1/sprints/$S4/board" | json "sorted(f\"{i['title']}={i['status']}\" for c in d['columns'].values() for i in c)")" = "['Acceptance tests for REQ-1: Greet by name=done', 'Acceptance tests for REQ-2: Count the greetings=done', 'Add greeting counter=done', 'Add greeting=done']"
check "QA wrote the acceptance tests first, one per criterion, named after it" test "$(grep -c 'def test_req_1_[12]_holds' "$WORK/project/tests/test_req_1.py")" = 2 -a "$(grep -n '## Task: Acceptance tests for REQ-1' "$PROMPTS" | head -1 | cut -d: -f1)" -lt "$(grep -n '## Task: Add greeting' "$PROMPTS" | grep -v '## Task: Add greeting counter' | head -1 | cut -d: -f1)"
check "the Developer's prompt named the tests to make pass" test "$(prompt_seen "## Task: Add greeting counter.*Acceptance tests to make pass.*tests/test_req_2.py.*REQ-2.1: a test named test_req_2_1_")" = yes
check "the delivery that rewrote an acceptance test was refuted, never silently accepted" test "$(api "$API/v1/sprints/$S4/board" | json "sum(1 for c in d['columns'].values() for i in c for m in i['comments'] if 'edits the acceptance test tests/test_req_2.py' in m['text'])")" -ge 1
check "the acceptance test QA wrote is the one on disk: the rewrite was restored from QA's delivery" test "$(grep -c 'from src.add_greeting_counter import add_greeting_counter' "$WORK/project/tests/test_req_2.py")" = 1 -a "$(api "$API/v1/sprints/$S4/board" | json "sum(1 for c in d['columns'].values() for i in c for m in i['comments'] if 'restored from QA' in m['text'])")" -ge 1
check "the counter was worked on only after the greeting was done" test "$(grep -n '## Task: Add greeting counter' "$PROMPTS" | head -1 | cut -d: -f1)" -gt "$(grep -n "reviewing the following deliverable for the task: 'Add greeting'" "$PROMPTS" | tail -1 | cut -d: -f1)"
check "each task's prompt carried only the requirements it covers" test "$(prompt_seen "## Task: Add greeting counter.*Requirements this task covers.*REQ-2.1: given two greetings answered")" = yes -a "$(prompt_seen "## Task: Add greeting counter.*Requirements this task covers.*REQ-1.1")" = no
check "and QA judged the deliverable against the same criteria" test "$(prompt_seen "reviewing the following deliverable for the task: 'Add greeting counter'.*REQ-2.1: given two greetings answered")" = yes
check "each task's prompt carried the modules its requirements map to, and the decision every task follows" test "$(prompt_seen "## Task: Add greeting counter.*## Architecture.*MOD-2: Counter.*ADR-1: Standard library only")" = yes -a "$(prompt_seen "## Task: Add greeting\.\*## Architecture.*MOD-2: Counter")" = no
check "the specification's coverage reads every criterion as done" test "$(spec_field "$SPEC_ID" "d['coverage']['done'], d['coverage']['covered'], d['coverage']['total']")" = "3 3 3"
check "and every criterion verified by its test passing in an observed run" test "$(spec_field "$SPEC_ID" "d['coverage']['verified'], [(c['id'], c['last_result']) for c in d['coverage']['criteria']]")" = "3 [('REQ-1.1', 'pass'), ('REQ-1.2', 'pass'), ('REQ-2.1', 'pass')]"
# The Developer's workspace tools (services/tools/developer_tools.py): the counter's
# Developer reads the greeting's module through the real daemon before each
# delivery; the read is evidence with the file's hash, and the Verifier says
# which modified files it had read first.
COUNTER_ID=$(echo "$NEW4" | json "d['backlog_item_ids'][3]")
COUNTER_RUNS=$(api "$API/v1/agent_runs?company_id=$CID&external_ref=task-$COUNTER_ID" | json "' '.join(str(r['id']) for r in sorted(d['agent_runs'], key=lambda r: r['id']))")
counter_check() {  # counter_check <run id> <check name> <python expression over c, the check>
  api "$API/v1/agent_runs/$1/verifications?company_id=$CID" | json "(lambda c: ($3))(next(c for c in d['verifications'][-1]['checks'] if c['name'] == '$2'))"; }
COUNTER_FIRST=${COUNTER_RUNS%% *}; COUNTER_LAST=${COUNTER_RUNS##* }
check "the delivery's tests ran where DELIVERY_SANDBOX says ($SANDBOX), and the Verifier recorded the daemon's own report" test "$(counter_check "$COUNTER_LAST" sandbox "c['sandbox']['mode'], c['isolated']")" = "('$SANDBOX', $([ "$SANDBOX" = host ] && echo False || echo True))"
run_evidence() {  # run_evidence <run id> <python expression over e, the evidence of its latest verification>
  api "$API/v1/agent_runs/$1/verifications?company_id=$CID" | json "(lambda e: ($2))(d['verifications'][-1]['evidence'])"; }
# Full logs (#315): the daemon uploaded the test run's whole output to the
# JetStream object store; the backend read it back and computed the sha256.
check "the delivery's test output went whole to the object store, and the backend hashed what it read back" test "$(run_evidence "$COUNTER_LAST" "e['test_run']['full_log']['observed'], e['test_run']['full_log']['observed_by'], sorted(o['stream'] for o in e['test_run']['full_log']['objects']), all(len(o['sha256']) == 64 and o['size'] == o['daemon_bytes'] for o in e['test_run']['full_log']['objects'])")" = "(True, 'backend', ['stderr', 'stdout'], True)"
check "the counter's Developer read the greeting's module through the daemon before delivering, and the read is evidence with the file's hash" test "$(counter_check "$COUNTER_LAST" tools_used "c['calls'][0]['tool'], c['calls'][0]['path'], c['calls'][0]['sha256']")" = "('read', 'src/add_greeting.py', '$(sha256sum "$WORK/project/src/add_greeting.py" | cut -d' ' -f1)')"
check "its prompt opened with the repository map, naming that module" test "$(prompt_seen "## Task: Add greeting counter.*## Repository.*src/add_greeting.py")" = yes
check "the Verifier said the first delivery rewrote QA's test without reading it, and the second changed no existing file" test "$(counter_check "$COUNTER_FIRST" context_read "c['read'], c['modified_unread']")" = "(['src/add_greeting.py'], ['tests/test_req_2.py'])" -a "$(counter_check "$COUNTER_LAST" context_read "c['modified_unread'], c['observation']")" = "([], 'read 1 file(s); no existing file was changed')"

echo "9b. the Manager agent decides for the client"
# Without a policy the agent has only suggested so far. The client hands it
# one rule and moves to autonomy level 1, where every approved task waits for
# a person: the agent accepts the low-risk delivery, never the high-risk one.
PUT_JSON=(-H 'Content-Type: application/json' -X PUT)
# Cancelling a sprint, changing autonomy and spending above budget stay with a
# person whatever the policy says (#394); accepting high risk is an opt-in
# strict rule the client did not name here.
check "no policy can hand the agent a sprint's cancellation" test "$(api -o /dev/null -w '%{http_code}' "${PUT_JSON[@]}" "$API/v1/companies/$CID/manager_policy" -d '{"rules": ["cancel_sprint"]}')" = 422
check "a Manager lets the agent accept low-risk deliveries alone" test "$(api "${PUT_JSON[@]}" "$API/v1/companies/$CID/manager_policy" -d '{"rules": ["accept_delivery"]}' | json "d['rules']")" = "['accept_delivery']"
check "and moves the company to autonomy level 1" test "$(api "${PUT_JSON[@]}" "$API/v1/companies/$CID/autonomy" -d '{"autonomy_level": 1}' | json "d['autonomy_level']")" = 1
NEW5=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
  \"company_id\": $CID, \"sprint_name\": \"Sprint 5\", \"start_date\": \"2026-01-06\", \"scope_size\": \"S\",
  \"backlog_items\": [{\"title\": \"Add widget\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"},
                    {\"title\": \"Add login audit\", \"description\": \"A function with a test.\", \"assignee\": \"Developer\"}]}")
S5=$(echo "$NEW5" | json "d.get('sprint_id', '')")
WIDGET=$(echo "$NEW5" | json "d.get('backlog_item_ids', ['', ''])[0]")
AUDITED=$(echo "$NEW5" | json "d.get('backlog_item_ids', ['', ''])[1]")
task_status() { api "$API/v1/sprints/$S5/board" | json "next((i['status'] for c in d['columns'].values() for i in c if i['id'] == $1), '')"; }
agent_decided() { api "$API/v1/manager_decisions?company_id=$CID" | json "[(r['decided_by'], r['rule'], r['outcome'], r['audit_log_id'] is not None) for r in d['decisions'] if r['item_kind'] == 'task' and r['item_id'] == $1 and r['decided_by']]"; }
held_suggestion() { api "$API/v1/inbox?company_id=$CID" | json "[(t['risk_hold'], (t.get('suggestion') or {}).get('suggested_decision'), (t.get('suggestion') or {}).get('decided_by')) for t in d['blocked_tasks'] if t['id'] == $1]"; }
check "Sprint 5 closes" wait_sprint "$S5"
check "the agent accepted the low-risk delivery alone, under the rule, audited" wait_value 60 "[('Manager agent', 'accept_delivery', 'accepted', True)]" agent_decided "$WIDGET"
check "the task is done, with the agent's note on the board" test "$(task_status "$WIDGET")" = done -a "$(api "$API/v1/sprints/$S5/board" | json "sum(1 for c in d['columns'].values() for i in c if i['id'] == $WIDGET for m in i['comments'] if m['text'].startswith('Accepted by the Manager agent under the company'))")" = 1
check "the high-risk delivery still waits for the client, the agent's suggestion beside it as a claim" wait_value 60 "[(True, 'accept', None)]" held_suggestion "$AUDITED"
check "the agent's prompt carried the standards that bind it" test "$(prompt_seen "^You are the Manager agent.*## Quality standards.*STD-SEC-1.*--- ITEM (accept_delivery)")" = yes
DECISION_ID=$(api "$API/v1/manager_decisions?company_id=$CID" | json "next((r['id'] for r in d['decisions'] if r['item_id'] == $WIDGET and r['decided_by']), '')")
OVERRIDE=$(api -X POST "$API/v1/manager_decisions/$DECISION_ID/override" | json "d.get('outcome', '')")
check "the client overrides it in one click, and it waits for a person again" test "$OVERRIDE" = waits_for_a_person -a "$(task_status "$WIDGET")" = blocked
check "a second override of the same decision is refused" test "$(api -o /dev/null -w '%{http_code}' -X POST "$API/v1/manager_decisions/$DECISION_ID/override")" = 409
manager_record() { api "$API/v1/manager_record?company_id=$CID" | json "(lambda c: (c['taken_alone'], c['overridden'], c['override_rate']))(d['categories']['accept_delivery'])"; }
check "the agent's record counts the override" test "$(manager_record)" = "(1, 1, 1.0)"
ACCEPTED5=$(api -X PATCH "$API/v1/backlog/$AUDITED" -H 'Content-Type: application/json' -d '{"status": "done", "comment": "High-risk delivery accepted by the client."}' | json "d.get('status', '')")
check "the client accepts the high-risk delivery" test "$ACCEPTED5" = done
check "and the record counts that decision against the agent's suggestion" test "$(api "$API/v1/manager_record?company_id=$CID" | json "(lambda c: c['decided'] >= 1 and c['agreed'] == c['decided'] and c['taken_alone'] == 0)(d['categories']['accept_high_risk'])")" = True

echo "9c. a web project: QA's browser smoke tests, run by the application check"
mkdir -p "$WORK/web"
echo "<html><body><h1>Greetings</h1></body></html>" > "$WORK/web/index.html"
WEB=$(api -X POST "$API/v1/init_company" -H 'Content-Type: application/json' -d "{
  \"company_name\": \"Web Co\", \"project_path\": \"$WORK/web\", \"autonomy_level\": 2, \"start_now\": false,
  \"agents\": [{\"role\": \"Developer\", \"name\": \"Dev Wen\"}, {\"role\": \"QA\", \"name\": \"QA Wes\"}, {\"role\": \"PO\", \"name\": \"Po Wu\"}]}")
WCID=$(echo "$WEB" | json "d.get('company_id', '')")
[ "$SANDBOX" = host ] && check "the web company's host run is acknowledged" test "$(acknowledge_host "$WCID")" = True
# Said here, so a port something else holds is not read later as a missing hold.
port_free() { "$PY" -c "import socket, sys; s = socket.socket(); s.settimeout(0.5); sys.exit(s.connect_ex(('127.0.0.1', $WEB_PORT)) == 0)"; }
check "nothing else listens on the web project's port ($WEB_PORT)" port_free
check "a Manager says the project serves pages, started on a port" test "$(api "${PUT_JSON[@]}" "$API/v1/companies/$WCID/stack_profile" -d "{\"profile\": {\"start\": \"python3 -m http.server \$PORT --bind 127.0.0.1\", \"port\": $WEB_PORT, \"web\": true}}" | json "d['overrides']['web']")" = True
WSPEC=$(api "$API/v1/specifications/$SPEC_ID?company_id=$CID" | json "json.dumps({'company_id': $WCID, **{k: d[k] for k in ('title', 'summary', 'requirements', 'quality', 'constraints')}})" | api -X POST "$API/v1/specifications" -H 'Content-Type: application/json' -d @- | json "d.get('id', '')")
check "its specification is approved" test "$(api -X POST "$API/v1/specifications/$WSPEC/approve" | json "d['status']")" = approved
WPLAN=$(api -X POST "$API/v1/plan_sprint" -H 'Content-Type: application/json' -d "{\"company_id\": $WCID, \"scope_size\": \"S\", \"specification_id\": $WSPEC}")
NEW6=$(api -X POST "$API/v1/start_sprint" -H 'Content-Type: application/json' -d "{
  \"company_id\": $WCID, \"sprint_name\": \"Web 1\", \"start_date\": \"2026-01-07\", \"scope_size\": \"S\", \"specification_id\": $WSPEC,
  \"backlog_items\": $(echo "$WPLAN" | json "json.dumps(d['tasks'])")}")
S6=$(echo "$NEW6" | json "d.get('sprint_id', '')")
WGREETING=$(echo "$NEW6" | json "d['backlog_item_ids'][2]")
web_board() { api "$API/v1/sprints/$S6/board" | json "' '.join(sorted(f\"{i['id']}={i['status']}\" for c in d['columns'].values() for i in c))"; }
tests_done() { api "$API/v1/sprints/$S6/board" | json "sum(1 for c in d['columns'].values() for i in c if i['kind'] == 'acceptance_tests' and i['status'] == 'done')"; }
# QA's tests are verified and close on QA's approval at autonomy level 2.
# No browser observed the greeting, so QA's approval does not close it: it
# waits for a person, who accepts it having read the evidence.
check "QA's two test-writing tasks are done" wait_value "$TIMEOUT" 2 tests_done
web_status() { api "$API/v1/sprints?company_id=$WCID" | json "next((s['status'] for s in d if s['id'] == $S6), '')"; }
check "Web 1 closes around the greeting waiting for a person" wait_value "$TIMEOUT" completed web_status
check "the greeting waits for a person at autonomy level 2, QA having approved it, because no browser observed it" test "$(api "$API/v1/inbox?company_id=$WCID" | json "[t['risk_hold'] for t in d['blocked_tasks'] if t['id'] == $WGREETING]")" = "[True]" -a "$(api "$API/v1/sprints/$S6/board" | json "sum(1 for c in d['columns'].values() for i in c if i['id'] == $WGREETING for m in i['comments'] if 'no browser observed it' in m['text'])")" -ge 1
check "a person accepts it" test "$(api -X PATCH "$API/v1/backlog/$WGREETING" -H 'Content-Type: application/json' -d '{"status": "done", "comment": "Accepted by a person who read the evidence."}' | json "d.get('status', '')")" = done
echo "     board: $(web_board)"
check "QA was asked for a browser test per criterion here, and not in the project that serves no page" test "$(grep '## Task: Acceptance tests for REQ-1' "$PROMPTS" | tail -1 | grep -c 'Browser checks to write.*REQ-1.1 → e2e/req_1_1.spec.ts.*REQ-1.2 → e2e/req_1_2.spec.ts')" = 1 -a "$(grep '## Task: Acceptance tests for REQ-1' "$PROMPTS" | head -1 | grep -c 'Browser checks to write')" = 0
check "QA wrote one Playwright smoke test per criterion, titled with its id" test "$(cat "$WORK"/web/e2e/req_*.spec.ts | grep -c "test('REQ-[12]\.[12] shows")" = 3 -a ! -e "$WORK/project/e2e"
WRUN=$(api "$API/v1/agent_runs?company_id=$WCID&external_ref=task-$WGREETING" | json "max((r['id'] for r in d['agent_runs']), default='')")
web_check() { api "$API/v1/agent_runs/$WRUN/verifications?company_id=$WCID" | json "(lambda c: ($2))(next(c for c in d['verifications'][-1]['checks'] if c['name'] == '$1'))"; }
check "the greeting's application was started and answered on its port" test "$(web_check application_started "c['outcome']")" = pass
check "the daemon sent it the security probe: ten WSTG items, HSTS unverifiable over plain http, nothing refuted" test "$(web_check security_probe "c['outcome'], c['observed_by'], len(c['items']), next(i['status'] for i in c['items'] if i['id'] == 'WSTG-v42-CONF-07')")" = "('pass', 'daemon', 10, 'unverifiable')"
check "the smoke suite ran as the e2e command, and the missing browser is unverifiable with its reason, never a pass or a refutation" test "$(web_check e2e_run "c['outcome'], c.get('runtime_missing'), 'npx --no-install playwright test' in c['observation'], 'observed nothing in a browser' in c['observation']")" = "('unverifiable', True, True, True)"
check "the daemon probed for a browser where the smoke suite ran and found none: browser present: no, from its observation" test "$(web_check e2e_run "c['browser']['present'], c['browser']['observed_by'], 'browser present: no (' in c['observation']")" = "(False, 'daemon', True)"
check "the unit tests still decided the greeting's criteria" test "$(web_check criteria_tests "c['outcome'], c['results']")" = "('pass', {'REQ-1.1': 'pass', 'REQ-1.2': 'pass'})"

# 9d. the factory builds itself (issue #329), in a file of its own.
. "$REPO/scripts/e2e/self_host_step.sh"
. "$REPO/scripts/e2e/invented_package_step.sh"  # 9e (issue #549)
. "$REPO/scripts/e2e/wiki_step.sh"  # 9f (issue #445)

echo "10. every task's history, read independently"
# app/history_check.py imports none of the production readers it checks.
HISTORY=$(cd "$REPO/backend" && POSTGRES_HOST=$PG_HOST POSTGRES_PORT=$PG_PORT POSTGRES_USER=$PG_USER \
  POSTGRES_PASSWORD=$PG_PASSWORD POSTGRES_DB=$PG_DB PYTHONPATH=.:app "$PY" app/history_check.py 2>&1)
check "no illegal history (done without approval or verified delivery, carried twice, stray decision)" test "$(echo "$HISTORY" | tail -1)" = "0 illegal history(ies)"
echo "$HISTORY" | grep -v "illegal history" | sed 's/^/       /'

echo "11. the loop's order, seen from the model"
check "QA only reviewed delivered work, the files that delivery wrote" test ! -s "$VIOLATIONS"
[ -s "$VIOLATIONS" ] && sed 's/^/       /' "$VIOLATIONS"

echo "backend errors (Neo4j aside): $(grep '"level": "ERROR"' "$WORK/backend.log" | grep -vc Neo4j)"
if [ "$FAILED" = 0 ]; then echo "E2E PASSED"; else echo "E2E FAILED (logs in $WORK)"; fi
exit $FAILED
