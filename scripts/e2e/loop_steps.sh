# Steps 1 to 8 of scripts/e2e/run.sh, sourced from it (the part `loop`): one
# company from its foundation sprint through a blocked task, its triage, two
# carry-overs and a procedure; the help desk, the Reviewer agent, the company's
# own provider connection and a high-risk delivery. The steps are described at
# the top of run.sh. Sets CID, the company the part `delivery` continues with
# when both run. Uses run.sh's helpers and variables.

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
# The fake proxy plays the provider too: /provider/v1/models answers the key.
# It is on loopback, so run.sh lists its host and port in PROVIDER_PRIVATE_HOSTS.
check "a private address the operator did not list is refused, naming the setting" test "$(api -w ' %{http_code}' -X POST "$API/v1/companies/$CID/providers" -H 'Content-Type: application/json' -d '{"provider": "openai-compatible", "name": "Unlisted", "base_url": "http://127.0.0.1:1/v1"}' | grep -c 'PROVIDER_PRIVATE_HOSTS.* 422$')" = 1
CONN_BODY="{\"provider\": \"deepseek\", \"name\": \"E2E DeepSeek\", \"base_url\": \"http://127.0.0.1:$LLM_PORT/provider/v1\", \"api_key\": \"e2e-provider-key\"}"
CONN_JSON=$(api -X POST "$API/v1/companies/$CID/providers" -H 'Content-Type: application/json' -d "$CONN_BODY")
CONN=$(echo "$CONN_JSON" | json "d['id']")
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
