"""The documentation pack's COBIT 2019 control matrix (issue #695,
``project_docs/cobit_matrix.py`` over the control matrix of #697).

EARS criteria, each a test below:

- When a pack is compiled, the matrix shall list the COBIT 2019 objectives
  the factory's records bear on, by identifier and short name only, with no
  other text of COBIT.
- Each objective's status shall be computed from the statuses of the factory
  controls mapped to it: evidenced, partly evidenced, or no record; an
  objective no control bears on shall be a person's.
- A person's statement shall count as that person's attestation, a claim,
  never as evidence, and no capability level shall be computed.
- A change in a control's records shall make the matrix stale.
- The matrix shall be written in English and Spanish, ids and names unchanged.
"""

import copy
import re

from project_docs_helpers import _docs, _empty, _Pack, _snapshot
from services.planning.project_docs import (
    audit_controls,
    cobit_matrix,
    pack,
    statements,
)


def _status(snapshot) -> dict[str, str]:
    doc = _docs(snapshot)[0]["cobit_matrix"]
    return {o["id"]: o["status"] for o in doc["data"]["objectives"]}


def test_objectives_are_named_by_identifier_and_short_name_only():
    doc = _docs(_snapshot())[0]["cobit_matrix"]
    md = doc["markdown"]
    rows = [x for x in md.splitlines() if re.match(r"^\| [A-Z]{3}\d\d ", x)]
    assert len(rows) == len(cobit_matrix.OBJECTIVES)
    for ident, name in cobit_matrix.OBJECTIVES.items():
        assert re.fullmatch(r"(EDM|APO|BAI|DSS|MEA)\d\d", ident)
        assert len(name.split()) <= 6, name  # a short name, never a description
        assert f"| {ident} {name} |" in md, ident
    assert doc["domain"] == "" and doc["sources"]
    assert "| cobit_matrix.md |" in _docs(_snapshot())[0]["index"]["markdown"]
    assert "COBIT 2019 (ISACA)" in _docs(_snapshot())[0]["index"]["markdown"]


def test_the_mapping_names_only_known_controls_and_person_sections():
    known = {c[0] for c in audit_controls.CONTROLS}
    assert set(cobit_matrix.MAPPING) == set(cobit_matrix.OBJECTIVES)
    for ident, (controls, persons) in cobit_matrix.MAPPING.items():
        assert set(controls) <= known, ident
        assert set(persons) <= set(statements.SECTIONS), ident
        assert controls or persons, ident


def test_each_status_is_computed_from_the_mapped_controls():
    assert cobit_matrix.status_of([], {}) == "person"
    found = {"CM-1": "evidenced", "SD-1": "exceptions", "AC-1": "no record"}
    assert cobit_matrix.status_of(["CM-1"], found) == "evidenced"
    assert cobit_matrix.status_of(["CM-1", "SD-1"], found) == "partial"
    assert cobit_matrix.status_of(["SD-1"], found) == "partial"
    assert cobit_matrix.status_of(["AC-1", "LG-9"], found) == "no record"
    status = _status(_snapshot())
    assert status["BAI02"] == "evidenced"  # CM-1
    assert status["BAI03"] == status["BAI07"] == "evidenced"
    assert status["BAI06"] == "partial"  # SD-1 shows a violation
    assert status["DSS05"] == "partial"  # a late review, a token without expiry
    assert status["MEA02"] == "partial"
    assert {k for k, v in status.items() if v == "person"} == {
        "APO10",
        "APO14",
        "DSS04",
    }
    empty = _status(_empty())
    assert "evidenced" not in empty.values()
    assert empty["APO10"] == "person" and empty["BAI02"] == "no record"


def test_a_persons_statement_is_an_attestation_and_no_level_is_rated():
    snap = _snapshot()
    snap[statements.key_of("audit_scope")] = {
        "audit_scope.third_parties": {
            "id": 40,
            "section": "audit_scope.third_parties",
            "text": "The code host gave a SOC 2 report.",
            "author_role": "Owner",
            "created_at": "2026-11-21T09:00:00",
            "statement_sha256": "6" * 64,
        }
    }
    doc = _docs(snap)[0]["cobit_matrix"]
    row = next(x for x in doc["markdown"].splitlines() if x.startswith("| APO10 "))
    assert "a person's statement, a claim" in row and "| a person's |" in row
    assert _status(snap)["APO10"] == "person"  # never evidenced by a statement
    md = doc["markdown"]
    assert "No capability level is computed or shown." in md
    assert not re.search(r"capability level \d|level [0-5]\b", md)
    assert doc["persons"] == ["Objectives targeted and the capability aimed at"]


def test_a_change_in_a_controls_records_makes_the_matrix_stale():
    snapshot = _snapshot()
    stored = _Pack(*pack.build_documents(snapshot))
    changed = copy.deepcopy(snapshot)
    changed["sod"]["approvals"][1]["status"] = "separated"
    stale = {d["key"] for d in pack.lint(stored, changed)["documents"] if d["stale"]}
    assert "cobit_matrix" in stale
    assert _status(changed)["BAI06"] == "evidenced"


def test_the_matrix_in_spanish():
    snap = _snapshot()
    snap["language"] = "es"
    es = _docs(snap)[0]["cobit_matrix"]
    en = _docs(_snapshot())[0]["cobit_matrix"]
    assert es["title"] == "Matriz de control COBIT 2019"
    assert "| BAI06 Managed IT Changes |" in es["markdown"]
    assert "con evidencia parcial" in es["markdown"]
    assert es["input_sha256"] == en["input_sha256"]
    assert es["data"] == en["data"]
