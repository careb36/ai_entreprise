"""The snapshot keys the ten audit-ready documents read (issue #697), for the
shared snapshot of ``project_docs_helpers`` and ``test_project_docs_audit.py``.

The same project as the shared snapshot: sprint 7, tasks 41 (done, verified,
released in integration 4) and 42 (blocked, refuted), approved by an Owner
who also started the sprint (a violation of the segregation of duties).
"""

from services.planning.project_docs.refs import digest


def _hashed(entry):
    return {**entry, "sha256": digest(entry)}


def _duties(**counts):
    duties = ("request", "plan", "deliver", "verify", "approve", "release")
    return {d: counts.get(d, 0) for d in duties}


def _row(audit_log_id, seq, action, at, digit):
    return {
        "audit_log_id": audit_log_id,
        "seq": seq,
        "action": action,
        "at": f"2026-{at}",
        "chain_hash": "hmac-sha256:" + digit * 64,
    }


def access():
    return {
        "members": {"Manager": 2, "Owner": 1},
        "tokens": [
            _hashed(
                {"id": 3, "role": "Manager", "scopes": [], "by": "Owner"}
                | {"created_at": "2026-11-01T09:00:00", "expires_at": None}
                | {"revoked_at": None}
            ),
            _hashed(
                {"id": 4, "role": "Viewer", "scopes": [], "by": "Manager"}
                | {"created_at": "2026-11-02T09:00:00"}
                | {"expires_at": "2027-02-01T09:00:00", "revoked_at": None}
            ),
        ],
        "reviews": [
            _hashed(
                {"id": 2, "due_at": "2026-11-01T00:00:00", "on_time": False}
                | {"completed_at": "2026-11-03T10:00:00", "by": "Owner"}
                | {
                    "summary": {
                        "members": 3,
                        "tokens": 2,
                        "confirmed": 4,
                        "removed": 1,
                        "inactive": 1,
                    }
                }
                | {
                    "audit_log_id": 81,
                    "seq": 40,
                    "chain_hash": "hmac-sha256:" + "a" * 64,
                }
            )
        ],
        "interval_days": 90,
        "inactive_days": 60,
        "changes": [
            _row(70, 12, "invitation_accepted", "10-29T09:30:00", "b"),
            _row(71, 13, "api_token_created", "11-01T09:00:00", "c"),
        ],
    }


def sod():
    refusal = _row(90, 45, "sod_refused", "11-04T11:05:00", "d")
    return {
        "policy": _hashed(
            {"saved": True, "mode": "high_risk", "solo_exception": False}
            | {"held": ["accept_held_delivery", "approve_specification", "release"]}
            | {"solo_in_force": False, "solo_granted_at": None, "approvers": 3}
        ),
        "approvals": [
            _hashed(
                {"action": "approve_specification", "subject_kind": "specification"}
                | {"subject_id": 3, "by": "Manager", "status": "separated"}
                | {"conflicts": [], "at": "2026-11-01T10:00:00"}
            ),
            _hashed(
                {"action": "release", "subject_kind": "sprint_integration_review"}
                | {"subject_id": 4, "by": "Owner", "status": "violation"}
                | {"conflicts": ["started_sprint"], "at": "2026-11-04T11:10:00"}
            ),
        ],
        "refusals": [
            _hashed(
                refusal
                | {"approval": "release", "subject_kind": "sprint_integration_review"}
                | {"subject_id": 4, "requesters": 1}
            )
        ],
        "duties": {
            "people": {
                "Manager": _duties(verify=1, approve=1),
                "Owner": _duties(request=1, release=1),
            },
            "agents": {
                "Architect": _duties(plan=1),
                "Developer": _duties(deliver=2),
                "PO": _duties(plan=1),
                "Verifier": _duties(verify=2),
            },
        },
    }


def chain():
    return {
        "broken": False,
        "first_break": None,
        "key_configured": True,
        "anchoring": True,
        "anchor_failures": [],
        "verified_kinds": ["tsa"],
    }


def observed():
    return {
        "status": "intact",
        "mode": "hmac-sha256",
        "breaks": [],
        "rows": 52,
        "head": {"seq": 52, "chain_hash": "hmac-sha256:" + "e" * 64},
        "coverage": "uncovered_tail",
        "verified_through": 48,
        "covered_through": 48,
        "anchors": 2,
        "newest_anchor": {"kind": "tsa", "seq": 48, "state": "verified"},
        "actions": {
            "access_review_completed": {"first": 40, "rows": 1},
            "sprint_published": {"first": 30, "rows": 1},
        },
    }


def sdlc():
    return [
        {"verification_id": 12, "run_id": 30, "task_id": 41, "verdict": "verified"}
        | {"artifact_sha256": "9" * 64, "observed_at": "2026-11-03T12:00:00"}
        | {
            "checks": {
                "secops.dependencies": "pass",
                "secops.secrets": "pass",
                "tests_run": "pass",
            },
            "findings": {"secops.dependencies": 0, "secops.secrets": 0},
        },
        {"verification_id": 13, "run_id": 31, "task_id": 42, "verdict": "refuted"}
        | {"artifact_sha256": "8" * 64, "observed_at": "2026-11-04T07:00:00"}
        | {
            "checks": {"secops.sast": "refuted", "tests_run": "refuted"},
            "findings": {"secops.sast": 2},
        },
    ]


def audit_keys():
    """Every snapshot key the audit documents add (``collect_audit.entries``)."""
    return {
        "access": access(),
        "sod": sod(),
        "audit_chain": chain(),
        "audit_chain_observed": observed(),
        "sdlc": sdlc(),
        "audit_seq": [_row(77, 30, "sprint_published", "11-04T11:30:00", "f")],
    }
