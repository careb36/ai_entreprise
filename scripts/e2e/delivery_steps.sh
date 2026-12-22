# Steps 9, 9b and 9c of scripts/e2e/run.sh, sourced from it (the part
# `delivery`, which goes on with 9e and 9f): a specification and its
# architecture to a covered sprint, the Manager agent, and a web project. The
# steps are described at the top of run.sh. They need a company with a
# Developer, QA, a ScrumMaster and an Architect at autonomy level 3: the one
# the part `loop` left when both run, else one made here, whose foundation
# sprint stays planned. Uses run.sh's helpers and variables.

if [ -z "${CID:-}" ]; then
  CID=$(api -X POST "$API/v1/init_company" -H 'Content-Type: application/json' -d "{
    \"company_name\": \"E2E Co\", \"project_path\": \"$WORK/project\", \"autonomy_level\": 3, \"start_now\": false,
    \"agents\": [{\"role\": \"Developer\", \"name\": \"Dev Ana\"}, {\"role\": \"QA\", \"name\": \"QA Quinn\"}, {\"role\": \"ScrumMaster\", \"name\": \"Sam\"}, {\"role\": \"Architect\", \"name\": \"Ari\"}]}" | json "d.get('company_id', '')")
  [ -n "$CID" ] || { echo "init_company failed"; exit 2; }
  [ "$SANDBOX" = host ] && check "an Owner acknowledges the host sandbox in the company's record" test "$(acknowledge_host "$CID")" = True
fi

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
# The routes that ask an author reach the daemon from the API's process, whether
# or not it runs the workers (issue #1001): without it the reads vanish quietly.
check "the specification's, the architecture's and the plan's authors could read the project" test "$(prompt_seen 'Before you write you may read the project') $(prompt_seen 'Before you plan you may read the project')" = "yes yes"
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
