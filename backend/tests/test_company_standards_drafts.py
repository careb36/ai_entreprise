"""Standards drafts nobody typed into the repository (issue #700, part 3;
``docs/archive/design/COMPANY_STANDARDS.md`` §7, §12 decisions 6 and 9).

Negative first: an agent's proposal of a ``command`` standard, of a
catalogue id, of an id already in force, of two standards at once, or one
that does not parse, is dropped with a named reason. Then the proposal that
adds one in-backend standard to the version in force, and the
every-delivery commands written as command standards, with and without the
guards the default branch holds.
"""

from __future__ import annotations

from services.contracts import company_standards as cs
from services.contracts import company_standards_drafts as drafts

BASE = b"""format = 1

[[standard]]
id = "ACME-SEC-1"
title = "No env file"
rule = "Never deliver a .env file."
binds = ["*"]
kind = "forbid_path"
files = ["**/.env"]
severity = "blocking"
owner = "SecOps"
"""

PROPOSED = """id = "ACME-DOC-1"
title = "Changelog with code"
rule = "A change under src changes CHANGELOG.md."
binds = ["Developer"]
kind = "require_together"
when = ["src/**"]
then = ["CHANGELOG.md"]
on = "changed"
severity = "finding"
owner = "TechWriter\""""


def _answer(
    body: str, why: str = "Two tasks shipped code without a changelog line."
) -> str:
    return f"NONE of the procedures.\n\nSTANDARD\n{body}\nWHY: {why}\nEND\n"


def _composed(body: str, base: bytes | None = BASE) -> tuple[bytes, cs.Parsed]:
    raw = drafts.compose(base, body, "Proposed by the ScrumMaster after sprint 7")
    return raw, cs.parse(raw)


def _base_ids() -> set[str]:
    return {s["id"] for s in cs.parse(BASE).standards}


# -- What an agent may not propose ---------------------------------------------


def test_an_agent_never_proposes_a_command_standard():
    body = (
        'id = "ACME-RUN-1"\ntitle = "Lint"\nrule = "Lint passes."\nbinds = ["*"]\n'
        'kind = "command"\ncommand = "make lint"\nguards = ["Makefile"]\n'
        'severity = "blocking"\nowner = "Architect"'
    )
    _raw, parsed = _composed(body)
    assert parsed.ok  # A person could write it; an agent may not.
    why = drafts.proposal_refusal(parsed, _base_ids())
    assert why is not None and why.startswith("agent_command")


def test_a_catalogue_id_or_an_id_in_force_or_two_standards_are_dropped():
    catalogue = PROPOSED.replace("ACME-DOC-1", "STD-SEC-1")
    assert drafts.proposal_refusal(_composed(catalogue)[1], _base_ids()).startswith(
        "catalogue_reference"
    )
    again = PROPOSED.replace("ACME-DOC-1", "ACME-SEC-1")
    assert drafts.proposal_refusal(_composed(again)[1], _base_ids()).startswith(
        "duplicate_id"
    )
    two = PROPOSED + "\n\n[[standard]]\n" + PROPOSED.replace("DOC-1", "DOC-2")
    assert "more than one" in drafts.proposal_refusal(_composed(two)[1], _base_ids())
    broken = PROPOSED.replace('kind = "require_together"', 'kind = "shell"')
    assert drafts.proposal_refusal(_composed(broken)[1], _base_ids()).startswith(
        "unknown_kind"
    )


def test_only_well_formed_blocks_are_read_and_at_most_two():
    text = (
        _answer(PROPOSED)
        + 'STANDARD\nid = "X-A-1"\nEND\n'  # No WHY: ignored.
        + _answer(PROPOSED.replace("DOC-1", "DOC-2"))
        + _answer(PROPOSED.replace("DOC-1", "DOC-3"))
    )
    found = drafts.parse_proposals(text)
    assert len(found) == drafts.MAX_PROPOSALS
    assert found[0]["why"].startswith("Two tasks")
    assert drafts.parse_proposals("") == [] and drafts.parse_proposals("NONE") == []


# -- What a proposal becomes ----------------------------------------------------


def test_a_proposal_is_the_version_in_force_plus_one_standard():
    block = drafts.parse_proposals(_answer(PROPOSED))[0]
    raw, parsed = _composed(block["body"])
    assert raw.startswith(BASE.rstrip())
    assert drafts.proposal_refusal(parsed, _base_ids()) is None
    assert [s["id"] for s in parsed.standards] == ["ACME-SEC-1", "ACME-DOC-1"]
    # The agent's reason is not part of the file: it is kept apart, a claim.
    assert block["why"].encode() not in raw


def test_a_proposal_without_a_set_in_force_starts_a_file():
    raw, parsed = _composed(PROPOSED, base=None)
    assert raw.startswith(b"format = 1")
    assert drafts.proposal_refusal(parsed, set()) is None


# -- The every-delivery migration -----------------------------------------------


def test_guard_candidates_name_the_files_then_the_folder_manifests():
    named, manifests = drafts.guard_candidates(
        "python3 scripts/check.py --config ../outside.toml -x", None
    )
    assert named == ["scripts/check.py"]
    assert manifests[0] == "pyproject.toml" and "package.json" in manifests
    named, manifests = drafts.guard_candidates("npm run lint", "web")
    assert named == [] and "web/package.json" in manifests


def test_every_delivery_commands_become_command_standards_with_their_guards():
    commands = [
        {"command": 'python3 scripts/check.py --name "a \\"b\\""'},
        {"command": "npm run lint", "folder": "web"},
    ]
    raw = drafts.every_delivery_file(
        commands, [["scripts/check.py"], ["web/package.json"]]
    )
    parsed = cs.parse(raw)
    assert parsed.ok, parsed.refusals
    first, second = parsed.standards
    assert first["id"] == "ED-CMD-1" and first["kind"] == "command"
    assert first["command"] == commands[0]["command"]  # Escaped, not changed.
    assert first["severity"] == "blocking" and first["binds"] == ["*"]
    assert second["folder"] == "web"
    assert [g["path"] for g in second["guards"]] == ["web/package.json"]


def test_a_command_without_a_guard_found_cannot_be_activated():
    raw = drafts.every_delivery_file([{"command": "make check"}], [[]])
    parsed = cs.parse(raw)
    assert "command_without_guards" in {r["code"] for r in parsed.refusals}


def test_migrated_commands_join_the_set_in_force_without_reusing_an_id():
    base = BASE.replace(b'id = "ACME-SEC-1"', b'id = "ED-CMD-1"')
    raw = drafts.every_delivery_file(
        [{"command": "make check"}], [["Makefile"]], base=base, taken={"ED-CMD-1"}
    )
    parsed = cs.parse(raw)
    assert parsed.ok, parsed.refusals
    assert [s["id"] for s in parsed.standards] == ["ED-CMD-1", "ED-CMD-2"]
    assert parsed.standards[0]["kind"] == "forbid_path"  # Kept, not replaced.


def test_only_an_equivalent_blocking_standard_replaces_an_every_delivery_command():
    entry = {"command": "make check"}
    full = {"kind": "command", "command": "make check", "severity": "blocking"}
    assert drafts.replaces_every_delivery(full, entry)
    assert not drafts.replaces_every_delivery({**full, "severity": "finding"}, entry)
    assert not drafts.replaces_every_delivery({**full, "paths": ["src/**"]}, entry)
    assert not drafts.replaces_every_delivery({**full, "folder": "web"}, entry)


def test_a_proposal_has_the_same_bytes_whatever_the_sprint():
    first = drafts.compose(BASE, PROPOSED, drafts.PROPOSAL_NOTE)
    assert first == drafts.compose(BASE, PROPOSED, drafts.PROPOSAL_NOTE)
    assert b"sprint" not in first.split(BASE.rstrip())[1]
