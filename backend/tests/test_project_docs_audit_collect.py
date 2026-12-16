"""What the audit-ready documents read into the snapshot (issue #697,
``project_docs/collect_access.py`` and ``project_docs/collect_audit.py``).

EARS criteria, each a test below:

- The snapshot shall count members by role and reduce whoever did something
  to a code (a role now, a former member, an agent, no account), never
  holding a name, an address, a token's name or an exception's reason.
- It shall compute each approval's segregation-of-duties status from the
  records: an approver who started the sprint or drafted the work is a
  violation, unless the single-person exception's audit row covers it.
- It shall keep the chain's verification apart from what an appended row
  moves, and the Verifier's check outcomes without their text.
"""

import secrets
from datetime import datetime

from audit_chain import seal_audit_row


def _seal(session, company_id, action, details=None, result=None):
    from models import AuditLog

    row = seal_audit_row(
        session,
        AuditLog(
            company_id=company_id,
            action=action,
            details=details or {},
            result=result or {},
        ),
    )
    session.commit()
    return row


def test_the_snapshot_reads_access_duties_the_chain_and_the_checks(sqlite_session):
    from models import (
        AccessReview,
        AgentRun,
        ApiToken,
        Architecture,
        BacklogItem,
        Company,
        CompanyMember,
        IntegrationReview,
        Specification,
        Sprint,
        SprintIntegration,
        Verification,
    )
    from models.company import User
    from services.planning.project_docs import collect
    from services.tasks import task_events

    session = sqlite_session
    company = Company(company_name=f"Audit {secrets.token_hex(3)}", autonomy_level=2)
    session.add(company)
    session.commit()
    owner_mail, manager_mail = "olga" + "@example.test", "max" + "@example.test"
    owner = User(email=owner_mail, full_name="Olga Owner", password_hash="x")
    manager = User(email=manager_mail, full_name="Max Manager", password_hash="x")
    session.add_all([owner, manager])
    session.commit()
    session.add_all(
        [
            CompanyMember(company_id=company.id, user_id=owner.id, human_role="Owner"),
            CompanyMember(
                company_id=company.id, user_id=manager.id, human_role="Manager"
            ),
            ApiToken(
                company_id=company.id,
                name="CI token of Olga",
                token_hash=secrets.token_hex(16),
                created_by=owner_mail,
                created_by_user_id=owner.id,
                role="Manager",
            ),
        ]
    )
    spec = Specification(
        company_id=company.id,
        title="Board",
        status="approved",
        drafted_by=owner_mail,
        approved_by=owner_mail,
        approved_at=datetime(2026, 11, 1, 10, 0),
    )
    session.add(spec)
    session.commit()
    arch = Architecture(
        company_id=company.id,
        specification_id=spec.id,
        title="Board architecture",
        status="approved",
        drafted_by="Architect",
        approved_by=manager_mail,
        approved_at=datetime(2026, 11, 2, 10, 0),
    )
    sprint = Sprint(
        company_id=company.id,
        sprint_name="One",
        status="completed",
        started_by_user_id=owner.id,
    )
    session.add_all([arch, sprint])
    session.commit()
    item = BacklogItem(sprint_id=sprint.id, title="Build", status="done")
    session.add(item)
    session.commit()
    run = AgentRun(
        company_id=company.id,
        external_ref=f"audit:{secrets.token_hex(6)}",
        producer="test",
        agent_role="Developer",
        artifact_digest="9" * 64,
        artifact_size=1,
    )
    session.add(run)
    session.commit()
    hidden = "secret-tool-output-" + secrets.token_hex(4)
    reading = Verification(
        company_id=company.id,
        agent_run_id=run.id,
        verdict="refuted",
        checks=[
            {"name": "tests_run", "outcome": "pass", "observation": hidden},
            {
                "name": "secops",
                "scan": "dependencies",
                "outcome": "refuted",
                "observation": hidden,
                "findings": [{"id": "CVE-1"}, {"id": "CVE-2"}],
            },
            {"name": "risk_tier", "tier": "medium"},
        ],
    )
    session.add(reading)
    session.commit()
    task_events.record(
        session, item, "verified", "Verifier", run_id=run.id, verification_id=reading.id
    )
    session.commit()
    integration = SprintIntegration(
        company_id=company.id,
        sprint_id=sprint.id,
        trigger="sprint_closed",
        requested_by="system",
        status="tests_passed",
        branch="fabrique/sprint-1",
        base="main",
        commit="a" * 40,
        details={"local_merge": {"commit": "a" * 40, "merged_by_user_id": owner.id}},
    )
    session.add(integration)
    session.commit()
    session.add(
        IntegrationReview(
            company_id=company.id,
            sprint_id=sprint.id,
            integration_id=integration.id,
            event="approve",
            outcome="approved",
            commit="a" * 40,
            diff_sha256="d" * 64,
            author_name=manager_mail,
            author_user_id=manager.id,
        )
    )
    session.commit()
    _seal(session, company.id, "invitation_accepted", {"email": manager_mail})
    completed = _seal(session, company.id, "access_review_completed")
    session.add(
        AccessReview(
            company_id=company.id,
            completed_by=owner_mail,
            completed_by_user_id=owner.id,
            on_time=True,
            items=[{"label": "Olga Owner", "decision": "confirmed"}],
            summary={"members": 2, "tokens": 1, "confirmed": 3, "removed": 0},
            note="All fine, says " + owner_mail,
            audit_log_id=completed.id,
        )
    )
    session.commit()
    _seal(
        session,
        company.id,
        "sod_refused",
        {
            "action": "release",
            "subject": {"kind": "sprint_integration", "id": integration.id},
            "actor_user_id": owner.id,
            "requesters": [{"user_id": owner.id, "why": "started the sprint"}],
        },
        {"outcome": "refused", "conflict": "started the sprint"},
    )
    _seal(session, company.id, "documentation_pack_compiled")

    snap = collect.snapshot(session, company)

    access = snap["access"]
    assert access["members"] == {"Manager": 1, "Owner": 1}
    [token] = access["tokens"]
    assert token["by"] == "Owner" and token["role"] == "Manager"
    assert token["expires_at"] is None and token["sha256"]
    [review] = access["reviews"]
    assert review["by"] == "Owner" and review["seq"] == completed.chain_seq
    assert review["summary"] == {
        "members": 2,
        "tokens": 1,
        "confirmed": 3,
        "removed": 0,
    }
    assert [c["action"] for c in access["changes"]] == [
        "invitation_accepted",
        "access_review_completed",
    ]

    sod = snap["sod"]
    status = {(a["action"], a["subject_kind"]): a for a in sod["approvals"]}
    spec_approval = status[("approve_specification", "specification")]
    assert spec_approval["status"] == "violation" and spec_approval["by"] == "Owner"
    assert spec_approval["conflicts"] == ["drafted_specification"]
    assert status[("approve_architecture", "architecture")]["status"] == "unattributed"
    merged = status[("release", "sprint_integration")]
    assert merged["status"] == "violation" and merged["conflicts"] == ["started_sprint"]
    assert status[("release", "sprint_integration_review")]["status"] == "separated"
    [refusal] = sod["refusals"]
    assert refusal["subject_id"] == integration.id and refusal["seq"]
    assert sod["policy"]["mode"] == "high_risk" and not sod["policy"]["saved"]
    people, agents = sod["duties"]["people"], sod["duties"]["agents"]
    assert people["Owner"]["request"] == 1 and people["Owner"]["plan"] == 1
    assert people["Owner"]["approve"] == 1 and people["Owner"]["release"] == 1
    assert people["Manager"]["approve"] == 1 and people["Manager"]["release"] == 1
    assert agents["Architect"]["plan"] == 1 and agents["Developer"]["deliver"] == 1
    assert agents["Verifier"]["verify"] == 1

    chain, seen = snap["audit_chain"], snap["audit_chain_observed"]
    assert chain["broken"] is False and chain["first_break"] is None
    assert "rows" not in chain and "head" not in chain and "actions" not in chain
    assert seen["status"] == "intact" and seen["rows"] == 4
    assert set(seen["actions"]) == {
        "invitation_accepted",
        "access_review_completed",
        "sod_refused",
    }  # the pack's own row is left out

    [entry] = snap["sdlc"]
    assert entry["task_id"] == item.id and entry["artifact_sha256"] == "9" * 64
    assert entry["checks"] == {"secops.dependencies": "refuted", "tests_run": "pass"}
    assert entry["findings"] == {"secops.dependencies": 2}

    text = repr(snap)
    for private in (owner_mail, manager_mail, "Olga", "Max", "CI token", hidden):
        assert private not in text, private


def test_the_trail_extract_carries_coverage_and_proofs_an_auditor_checks_alone(
    sqlite_session, monkeypatch, tmp_path
):
    """Issue #872: coverage of the rows shown, every anchor, and each export
    verified here with the customer's own key, as an auditor would, without
    the product; an endpoint's answer cannot leave its fenced block."""
    import base64
    import hashlib
    import json

    from services.planning.project_docs import audit_access_docs, collect_audit
    from services.platform import audit_anchors
    from test_audit_anchors import company, customer_key, customer_signs, write

    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path))
    session, cid = sqlite_session, company()
    write(session, cid, 3)
    private, fingerprint = customer_key(session, cid)
    anchor = customer_signs(session, cid, private)
    claim = audit_anchors.create(
        session,
        cid,
        "webhook",
        audit_anchors.head(session, cid),
        reason="cadence",
        status="delivered",
        receipt={"body": "```\n# injected", "signature": "```\n# injected"},
    )
    session.commit()

    stable, seen = collect_audit.chain(session, cid)
    doc = audit_access_docs.trail(
        {collect_audit.CHAIN: stable, collect_audit.OBSERVED: seen}
    )
    data, md = doc["data"], doc["markdown"]
    assert data["coverage"]["from"] == 1 and data["coverage"]["to"] == 3
    assert data["coverage"]["segments"] == [
        {"from": 1, "to": 3, "strength": "verified", "authorities": [fingerprint]}
    ]
    assert [a["id"] for a in data["anchors"]] == [anchor.id, claim.id]
    exported = {e["id"]: e for e in data["exports"]}
    proof = exported[anchor.id]
    statement = proof["statement"].encode()
    private.public_key().verify(base64.b64decode(proof["signature"]), statement)
    assert json.loads(statement)["chain_hash"] == anchor.chain_hash
    assert (
        data["anchors"][0]["statement_sha256"] == hashlib.sha256(statement).hexdigest()
    )
    assert proof["statement"] in md and proof["signature"][:76] in md
    assert exported[claim.id]["signature"] is None and "injected" not in md
    assert "## Every anchor" in md and data["anchors"][0]["statement_sha256"] in md
