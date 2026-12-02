"""The ten audit-ready documents of the documentation pack (issue #697,
``project_docs/audit_*.py`` over ``collect_access`` and ``collect_audit``).

EARS criteria, each a test below:

- When a pack is compiled, it shall hold the ten documents an IT audit asks
  for, each citing its records with a digest the backend computed, listed in
  the index, and citing PCI DSS requirements by number only.
- The control matrix shall compute each control's status from the records:
  evidenced, with exceptions, or with no record.
- The change report shall list every change a release delivered with its
  verdict, approval and release, tie the count to the audit chain's sequence
  numbers, and list the exceptions apart; an emergency path it does not
  record shall be said, not filled.
- The segregation-of-duties matrix shall count duties by role, list the
  violations and refusals, and name nobody.
- The access review shall list the tokens and reviews the platform recorded;
  access outside the factory shall be a person's section.
- The audit-trail extract shall show the chain's verification; a new row
  (the pack's own included) shall not make it stale, a break shall.
- The findings register shall keep the cause the platform observed and the
  cause a party stated (a claim) in separate columns.
- What only a person can decide (data handled, third parties, risks, the
  response to findings) shall be a person's section, quoted as a claim once
  filled.
- Where no record exists, each document shall say so.
- The documents shall be written in English and Spanish.
"""

import copy
import re

from audit_docs_helpers import chain, observed
from project_docs_helpers import _docs, _empty, _Pack, _snapshot
from services.planning.project_docs import audit_controls, pack, statements

AUDIT = (
    "audit_controls",
    "audit_changes",
    "audit_sod",
    "audit_access",
    "audit_trail",
    "audit_sdlc",
    "audit_findings",
    "audit_risk",
    "audit_scope",
    "audit_tests",
)


def _row(md: str, start: str) -> list[str]:
    """The cells of the first table row of *md* that starts with *start*."""
    line = next(x for x in md.splitlines() if x.startswith(start))
    return [c.strip() for c in line.strip("|").split(" | ")]


def _stale(stored, snapshot) -> set[str]:
    return {d["key"] for d in pack.lint(stored, snapshot)["documents"] if d["stale"]}


def test_the_ten_documents_are_compiled_cited_and_indexed():
    docs, _ = _docs(_snapshot())
    index = docs["index"]["markdown"]
    for key in AUDIT:
        doc = docs[key]
        assert doc["sources"] and "## Sources" in doc["markdown"], key
        assert "One of the ten audit-ready documents" in doc["markdown"], key
        assert doc["domain"] == "" and doc["focus_area"] == "", key
        assert f"| {key}.md |" in index, key
        assert "@" not in doc["markdown"], key
    assert "The audit set: the ten documents an IT audit asks for" in index
    changes = docs["audit_changes"]["markdown"]
    assert "PCI DSS v4.0.1, by number only: 6.5.1." in changes
    # No hash a producer handed in: every digest is one the backend computed or observed.
    for key in AUDIT:
        for source in docs[key]["sources"]:
            assert source.get("sha256") or source["kind"] == "rule", (key, source)


def test_the_control_matrix_computes_each_status_from_the_records():
    doc = _docs(_snapshot())[0]["audit_controls"]
    status = {c["id"]: c["status"] for c in doc["data"]["controls"]}
    assert list(status) == [c[0] for c in audit_controls.CONTROLS]
    assert {k for k, v in status.items() if v == "exceptions"} == {
        "SD-1",  # the Owner who started the sprint approved its release
        "AC-1",  # the access review was late
        "AC-2",  # a token never expires
        "DV-3",  # applicable WSTG tests not run
    }
    assert set(status.values()) == {"evidenced", "exceptions"}
    md = doc["markdown"]
    assert "| SD-1 | Segregation of duties |" in md and "1 violations" in md
    assert "2 active API tokens, 1 without an expiry" in md
    assert "11 controls evidenced, 4 with exceptions, 0 with no record yet." in md
    assert doc["persons"] == ["Controls performed outside the factory"]
    empty = _docs(_empty())[0]["audit_controls"]
    statuses = {c["status"] for c in empty["data"]["controls"]}
    assert "evidenced" not in statuses and "no record" in statuses
    assert empty["missing"]


def test_the_change_report_lists_each_change_and_its_exceptions_apart():
    doc = _docs(_snapshot())[0]["audit_changes"]
    md = doc["markdown"]
    cells = _row(md, "| T-41 ")
    assert cells[1:4] == ["REQ-1.1", "high", "Developer"]
    assert cells[4].startswith("verified") and cells[5].startswith(
        "an Owner, 2026-11-04"
    )
    assert cells[6].startswith("`bbbbbbbbbbbb` 2026-11-04")
    assert "their audit rows run from sequence number 30 to 30 (1 rows)" in md
    exceptions = md.split("## Exceptions")[1]
    assert "Approver asked for the work" in exceptions
    assert "Released over a failed check" not in exceptions  # high risk is no failure
    assert "no emergency change path" in exceptions
    assert doc["missing"] == ["emergency changes"]

    snap = _snapshot()
    release = snap["transition"][0]
    release["review"]["event"] = "request_changes"
    release["suite"].update(exit_code=1, status="tests_failed")
    release["readings"][0]["verdict"] = "refuted"
    md = _docs(snap)[0]["audit_changes"]["markdown"].split("## Exceptions")[1]
    for exception in (
        "No approval by a person",
        "Suite not passing",
        "Released over a failed check",
    ):
        assert f"| {exception} |" in md, exception


def test_the_sod_matrix_compares_accounts_and_names_nobody():
    doc = _docs(_snapshot())[0]["audit_sod"]
    md = doc["markdown"]
    assert "Mode high-risk approvals (set by an Owner)" in md
    assert "| people | an Owner | 1 | 0 | 0 | 0 | 0 | 1 |" in md
    assert "| agents | Verifier | 0 | 0 | 0 | 2 | 0 | 0 |" in md
    assert _row(md, "| release | review of integration 4")[2:5] == [
        "an Owner",
        "started the sprint",
        "violation",
    ]
    refusal = next(s for s in doc["sources"] if s["kind"] == "audit_row")
    assert refusal["id"] == "45" and refusal["sha256"] == "hmac-sha256:" + "d" * 64
    assert "@" not in md
    snap = _snapshot()
    snap["sod"]["approvals"] = []
    assert "approvals" in _docs(snap)[0]["audit_sod"]["missing"]


def test_the_access_review_lists_tokens_reviews_and_a_persons_sign_off():
    doc = _docs(_snapshot())[0]["audit_access"]
    md = doc["markdown"]
    assert "Members by company role now" in md and "Manager 2, Owner 1" in md
    assert _row(md, "| 3 | Manager ")[2:6] == ["an Owner", "2026-11-01", "never", "-"]
    assert _row(md, "| 2 | 2026-11-01 ")[2:7] == [
        "2026-11-03",
        "no",
        "an Owner",
        "3 / 2",
        "4 / 1 / 1",
    ]
    assert "every 90 days, and access unused for 60 days is flagged" in md
    assert doc["persons"] == ["Access outside the factory and the Owner's sign-off"]
    assert "**For a person to complete.**" in md

    snapshot = _snapshot()
    stored = _Pack(*pack.build_documents(snapshot))
    changed = copy.deepcopy(snapshot)
    changed["access"]["tokens"][0]["revoked_at"] = "2026-11-20T09:00:00"
    stale = _stale(stored, changed)
    assert {"audit_access", "audit_controls", "audit_trail"} <= stale
    assert "audit_changes" not in stale and "charter" not in stale


def test_the_trail_shows_the_verification_and_a_new_row_moves_no_digest():
    doc = _docs(_snapshot())[0]["audit_trail"]
    md = doc["markdown"]
    assert "The chain is intact; its hashes are hmac-sha256" in md
    assert "head at sequence number 52 with hash `eeeeeeeeeeee`" in md
    assert "| access\\_review\\_completed | 40 | 1 |" in md
    assert "| 45 | sod\\_refused | 2026-11-04 |" in md
    assert "signing key identifier" in doc["missing"]

    snapshot = _snapshot()
    stored = _Pack(*pack.build_documents(snapshot))
    grown = copy.deepcopy(snapshot)
    grown["audit_chain_observed"] = observed() | {
        "rows": 60,
        "head": {"seq": 60, "chain_hash": "hmac-sha256:" + "7" * 64},
        "actions": {"person_statement_set": {"first": 59, "rows": 1}},
    }
    assert _stale(stored, grown) == set()
    broken = copy.deepcopy(snapshot)
    broken["audit_chain"] = chain() | {
        "broken": True,
        "first_break": {"seq": 7, "reason": "hash_mismatch"},
    }
    assert _stale(stored, broken) == {
        "audit_trail",
        "audit_controls",
        "cobit_matrix",  # #695 reads the control matrix
        "index",
    }
    md = _docs(broken)[0]["audit_trail"]["markdown"]
    assert "The chain is broken" in md
    assert "Break at sequence number 7: the row or its place was altered" in md


def test_the_findings_keep_the_observed_and_the_stated_cause_apart():
    doc = _docs(_snapshot())[0]["audit_findings"]
    md = doc["markdown"]
    blocked = _row(md, "| F-1 ")
    assert blocked[1] == "task T-42 was blocked (QA)"
    assert blocked[3] == "-" and blocked[4] == "as recorded by QA: Tests fail on CI."
    refuted = _row(md, "| F-3 ")
    assert refuted[3] == "the Verifier's checks not passed: secops.sast, tests\\_run"
    assert refuted[4] == "-"
    statuses = [f["status"] for f in doc["data"]["findings"]]
    assert statuses == ["carried", "carried", "carried"]  # task 42 went to sprint 8
    assert doc["persons"] == ["Recommendations and management response"]

    claim = _snapshot()
    claim["events"][0]["reason"] = "The QA agent says the CI is down."
    md2 = _docs(claim)[0]["audit_findings"]["markdown"]
    assert _row(md2, "| F-1 ")[3] == "-"
    assert "the CI is down" in _row(md2, "| F-1 ")[4]
    assert _row(md2, "| F-3 ") == refuted

    open_snap = _snapshot()
    open_snap["carries"] = []
    found = _docs(open_snap)[0]["audit_findings"]["data"]["findings"]
    assert [f["status"] for f in found] == ["open", "open", "open"]  # nothing decided


def test_the_risk_assessment_and_the_scope_leave_decisions_to_a_person():
    docs, _ = _docs(_snapshot())
    risk = docs["audit_risk"]
    assert "1 high, 1 medium, 0 low, 0 with no tier" in risk["markdown"]
    assert risk["persons"] == [
        "Project risks beyond each delivery",
        "Targeted risk analysis",
    ]
    scope = docs["audit_scope"]
    md = scope["markdown"]
    assert _row(md, "| IF-2 Public API ")[3] == (
        "outside the system, since no module consumes it"
    )
    for party in (
        "the company's notification webhook endpoint",
        "the chat platform slack",
        "the code host github, where releases were published",
        "the model providers the LLM proxy calls",
    ):
        assert party in md, party
    assert "inside that project's PCI DSS scope (12.5.2)" in md
    assert scope["persons"] == [
        "Data the project handles",
        "Third parties and their attestations",
    ]


def test_the_sdlc_report_says_what_the_factory_does_not_record():
    doc = _docs(_snapshot())[0]["audit_sdlc"]
    md = doc["markdown"]
    assert doc["missing"] == [
        "Triage of scan findings",
        "Inventory of components (SBOM)",
        "Integrity of payment page scripts",
        "Scan of test data for card numbers",
    ]
    assert "| Threat model | no threat model is recorded for the project | 6.2 |" in md
    assert "| Code scan (SAST) | failed 1 | 6.2 |" in md
    assert "| sprint 7, integration 4 | 1 | passed 1 | passed 1 | passed 1 |" in md


def test_the_test_index_links_criteria_to_tests_verdicts_and_sign_off():
    doc = _docs(_snapshot())[0]["audit_tests"]
    md = doc["markdown"]
    cells = _row(md, "| REQ-1.1 ")
    assert cells[1:4] == ["T-41 done", "passed", "verified"]
    assert cells[4].startswith("passed (exit code 0) at `bbbbbbbbbbbb`")
    assert cells[5].startswith("an Owner, 2026-11-04")
    assert _row(md, "| REQ-2 ")[1] == "no task covers it"
    assert doc["data"]["tests"] == [
        {"criterion": "REQ-1.1", "tasks": [41]},
        {"criterion": "REQ-2", "tasks": []},
    ]


def test_a_persons_statement_fills_an_audit_section_as_a_claim():
    snap = _snapshot()
    snap[statements.key_of("audit_risk")] = {
        "audit_risk.register": {
            "id": 31,
            "section": "audit_risk.register",
            "text": "Supplier risk: one model provider. Owner: the CTO.",
            "author_role": "Owner",
            "created_at": "2026-11-20T09:00:00",
            "statement_sha256": "5" * 64,
        }
    }
    doc = _docs(snap)[0]["audit_risk"]
    assert (
        "Statement by a person (Owner), recorded 2026-11-20 09:00 UTC"
        in (doc["markdown"])
    )
    assert "> Supplier risk: one model provider." in doc["markdown"]
    [summary] = doc["statements"]
    assert summary["section"] == "audit_risk.register"
    source = next(s for s in doc["sources"] if s["kind"] == "statement")
    assert source["claim"] is True and source["sha256"] == "5" * 64
    # The other section stays a template, and no figure reads the statement.
    assert doc["markdown"].count("**For a person to complete.**") == 1
    assert "1 high, 1 medium" in doc["markdown"]


def test_without_records_each_audit_document_says_so():
    docs, _ = _docs(_empty())
    for key in AUDIT:
        md = docs[key]["markdown"]
        assert "_No source recorded:" in md or docs[key]["persons"], key
    for key in ("audit_changes", "audit_sod", "audit_access", "audit_trail"):
        assert docs[key]["missing"], key
    for key in ("audit_findings", "audit_scope", "audit_tests", "audit_sdlc"):
        assert docs[key]["missing"], key


def test_the_audit_set_in_spanish():
    snap = _snapshot()
    snap["language"] = "es"
    es, _ = _docs(snap)
    en, _ = _docs(_snapshot())
    assert es["audit_controls"]["title"] == "Matriz de controles"
    assert "PCI DSS v4.0.1, solo por número: 6.5.4." in es["audit_sod"]["markdown"]
    assert "| SD-1 | Segregación de funciones |" in es["audit_controls"]["markdown"]
    assert "según lo registró QA: Tests fail on CI." in es["audit_findings"]["markdown"]
    for key in AUDIT:
        assert es[key]["input_sha256"] == en[key]["input_sha256"], key
        assert [
            (s["mark"], s["kind"], s.get("sha256")) for s in es[key]["sources"]
        ] == [(s["mark"], s["kind"], s.get("sha256")) for s in en[key]["sources"]], key
        marks = re.findall(r"\\\[S[\d, S]+\\\]", en[key]["markdown"])
        assert marks == re.findall(r"\\\[S[\d, S]+\\\]", es[key]["markdown"]), key
