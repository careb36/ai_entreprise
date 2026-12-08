"""The every-delivery commands migrated into command standards (issue #700,
part 3; ``docs/archive/design/COMPANY_STANDARDS.md`` §11.4 slice 7, §12
decision 6: "one mechanism, one audit trail").

``stack_profile.every_delivery`` named commands without an id, a version, an
owner or a hash of their source. ``migrate`` writes them as a standards
draft (``contracts.company_standards_drafts.every_delivery_file``) for an
Owner to activate, read at the default branch's head like any import
(``company_standards_import.draft_from_bytes``), appended to the set in force
so activating it removes no standard (an id in force is never reused, a
command the set already runs is not written again): each command's guards are
the files its command line names that exist there, else its folder's
manifests that exist there, hashed by the backend; the dry run runs on that
tree. A command with no guard found is refused by the parser
(``command_without_guards``), so the draft cannot be activated until the
Owner writes the guards in ``.fabrique/standards.toml`` and imports it.

A company that moved its commands into that file itself (slice 7: La
Fabrique's own ``.fabrique/standards.toml``) has an imported draft waiting
for an Owner: while one without refusals runs any of the commands, the
migration is deferred (a 409, nothing marked migrated), so the platform
never writes a draft competing with the person's and no command is lost if
the Owner rejects it.

It changes nothing in force. ``every_delivery`` keeps running, with a
deprecation notice, until the company's pinned set carries the same command
(``loop/delivery_suites``), and is removed in the release after this one.
"""

from __future__ import annotations

from typing import Any

from models import CompanyStandardSet
from sqlmodel import Session, select

from services.contracts import company_standards as schema
from services.contracts import company_standards_drafts as drafts
from services.planning import company_standards_import as importer
from services.platform import company_standards_proposals as proposals
from services.platform import company_standards_setting as setting

SOURCE = "stack_profile.every_delivery"
BY = "platform:every_delivery_migration"


def migrated(session: Session, company_id: int) -> bool:
    """Whether the company already has a draft or version from the migration."""
    return (
        session.exec(
            select(CompanyStandardSet.id).where(
                CompanyStandardSet.company_id == company_id,
                CompanyStandardSet.origin == "every_delivery",
            )
        ).first()
        is not None
    )


def waiting_imports(session: Session, company_id: int) -> list[tuple[int, dict]]:
    """``(version, standard)`` for each standard of the company's drafts
    imported from ``.fabrique/standards.toml`` that carry no refusal."""
    return [
        (row.version, standard)
        for row in setting.versions(session, company_id)
        if row.status == "draft"
        and row.origin == "import"
        and not setting.refusals_of(row)
        for standard in (row.parsed or {}).get("standards") or []
    ]


def guards_for(named: list[str], manifests: list[str], present: set[str]) -> list[str]:
    """Pure: the files the command line names that exist, else the
    folder's manifests that exist."""
    found = [c for c in named if c in present]
    return found or [c for c in manifests if c in present]


async def migrate(
    session: Session,
    nats_client: Any,
    company: Any,
    commands: list[dict[str, Any]],
    by: str = BY,
) -> CompanyStandardSet:
    """Write the draft (module docstring). Raises ``ImportUnavailable`` (409)
    when the company was already migrated, there is nothing to migrate, the
    same draft already exists or the daemon cannot read the repository."""
    if migrated(session, company.id):
        raise importer.ImportUnavailable(
            409, "The every-delivery commands were already migrated once"
        )
    current = setting.in_force(session, company.id)
    in_force = list(((current.parsed or {}).get("standards") or []) if current else [])
    # A command the set in force already runs is not written twice.
    commands = [
        e for e in commands if not any(drafts.same_command(s, e) for s in in_force)
    ]
    if not commands:
        raise importer.ImportUnavailable(
            409, "No every-delivery command is left to migrate"
        )
    # Deferred while a draft imported from the repository's own file runs
    # one of them: the company moved it there itself (slice 7), and the
    # Owner decides that draft first. Activated, the set in force then
    # filters it out above at the next close; rejected, it is migrated
    # with the others. Nothing is marked migrated meanwhile, so no command
    # is lost, and the platform never writes a draft competing with a
    # person's. A refused draft cannot be activated: it defers nothing.
    waiting = sorted(
        {
            version
            for version, standard in waiting_imports(session, company.id)
            if any(drafts.same_command(standard, e) for e in commands)
        }
    )
    if waiting:
        raise importer.ImportUnavailable(
            409,
            "Deferred: the imported draft "
            f"{', '.join(f'v{v}' for v in waiting)} already runs an "
            "every-delivery command and waits for an Owner's decision",
        )
    per_command = [
        drafts.guard_candidates(str(e.get("command") or ""), e.get("folder"))
        for e in commands
    ]
    wanted = sorted({p for named, more in per_command for p in [*named, *more]})
    present = set(await importer.present_at_head(session, nats_client, company, wanted))
    guards = [guards_for(named, more, present) for named, more in per_command]
    # On top of the set in force: activating the draft removes nothing, and
    # its ids are never reused. Read at the head like an import (guards
    # hashed, dry run) as one combined set.
    raw = drafts.every_delivery_file(
        commands,
        guards,
        base=bytes(current.raw) if current is not None else None,
        taken={str(s.get("id")) for s in in_force},
    )
    why = proposals.already_decided(session, company.id, schema.sha256_hex(raw))
    if why:
        raise importer.ImportUnavailable(409, f"Not written again: {why}")
    row = await importer.draft_from_bytes(
        session,
        nats_client,
        company,
        raw,
        origin="every_delivery",
        by=by,
        source_path=SOURCE,
        origin_evidence={
            "every_delivery": commands,
            "guards_found": guards,
            "base_version": current.version if current is not None else None,
        },
    )
    proposals.announce(session, row)
    return row
