"""What the platform and the agents may do to a company's standards without
an Owner: record a measurement, flag a version and prepare its revert, and
tell the Owners a draft waits (issue #700, part 3;
``docs/archive/design/COMPANY_STANDARDS.md`` §7, §8, §12 decisions 2, 6
and 9).

None of it changes what is in force. A control changes only through a
recorded human decision (ISO/IEC 27001:2022 A.8.32): the platform flags and
prepares, an Owner activates (``company_standards_setting.activate``).

- ``flag``: the version in force passed a tolerance. Its ``result`` becomes
  ``flagged`` with the measurement; a ``revert`` draft is written as a copy
  of the version it replaced (the same bytes, sha256, commit, guards and dry
  run the platform recorded when that one was imported), unless one is
  already open; the Owners get a ``standards_flagged`` notice. A first
  version has nothing to revert to: the flag alone, and an Owner may
  deactivate it. Audited as ``company_standards_flagged``.
- ``measured``: the running measurement, or a final ``kept`` /
  ``owner_decision``, stored on the version.
- ``announce``: a draft no person wrote (``agent``, ``every_delivery``)
  waits; the Owners get a ``standards_proposed`` notice.
- ``already_decided``: whether the bytes were already reverted or rejected,
  or wait as an open draft, so the same proposal is dropped (§7, T11).
- ``set_unverifiable_tolerance``: a signed-in Owner's, audited with both
  values.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from models import Company, CompanyStandardSet, User
from sqlmodel import Session, select

from services.contracts import refusals
from services.platform import company_standards_setting as setting
from services.platform import notifications

PLATFORM = "platform:standards"
FINAL_RESULTS = ("kept", "flagged", "owner_decision")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _owners(session: Session, company_id: int) -> list[int]:
    return notifications.owners(session, company_id)


def open_revert(session: Session, row: CompanyStandardSet) -> CompanyStandardSet | None:
    """The open ``revert`` draft of *row*, if one waits."""
    return session.exec(
        select(CompanyStandardSet).where(
            CompanyStandardSet.company_id == row.company_id,
            CompanyStandardSet.origin == "revert",
            CompanyStandardSet.reverts_id == row.id,
            CompanyStandardSet.status == "draft",
        )
    ).first()


def measured(
    session: Session,
    row: CompanyStandardSet,
    measurement: dict[str, Any],
    result: str | None = None,
) -> None:
    """Store the measurement, and a final *result* when there is one."""
    row.measurement = measurement
    if result is not None:
        if result not in FINAL_RESULTS:
            raise ValueError(f"unknown result {result!r}")
        row.result = result
    session.add(row)


def flag(
    session: Session,
    row: CompanyStandardSet,
    measurement: dict[str, Any],
    reasons: list[str],
) -> CompanyStandardSet | None:
    """Flag *row* to the Owners and prepare its revert (module docstring);
    the revert draft, or None when there is nothing to revert to. Commits."""
    row.measurement = {**measurement, "reasons": reasons}
    row.result, row.flagged_at = "flagged", _now()
    session.add(row)
    previous = (
        session.get(CompanyStandardSet, row.supersedes_id)
        if row.supersedes_id
        else None
    )
    setting.audit(
        session,
        row.company_id,
        PLATFORM,
        "company_standards_flagged",
        version=row.version,
        sha256=row.sha256,
        reasons=reasons,
        baseline=row.baseline,
        measurement=measurement,
        revert_to=previous.version if previous else None,
    )
    session.commit()
    draft = open_revert(session, row)
    if draft is None and previous is not None:
        draft = setting.create_draft(
            session,
            row.company_id,
            raw=bytes(previous.raw),
            source_commit=previous.source_commit,
            source_base=previous.source_base,
            parsed=previous.parsed or {},
            guard_hashes=previous.guard_hashes or {},
            baselines=previous.baselines or {},
            import_refusals=list(previous.import_refusals or []),
            dry_run=previous.dry_run or {},
            sandbox_seen=previous.sandbox_seen,
            by=PLATFORM,
            user_id=None,
            origin="revert",
            source_path=previous.source_path,
            origin_evidence={
                "flagged_version": row.version,
                "restores_version": previous.version,
                "reasons": reasons,
                "measurement": measurement,
                "baseline": row.baseline,
            },
            reverts_id=row.id,
        )
    notifications.notify(
        session,
        row.company_id,
        _owners(session, row.company_id),
        "standards_flagged",
        row.id,
        dedupe_key=f"standards_flagged:{row.id}",
    )
    session.commit()
    return draft


def announce(session: Session, row: CompanyStandardSet) -> None:
    """Tell the Owners a draft no person wrote waits for one of them."""
    notifications.notify(
        session,
        row.company_id,
        _owners(session, row.company_id),
        "standards_proposed",
        row.id,
        dedupe_key=f"standards_proposed:{row.id}",
    )
    session.commit()


def already_decided(session: Session, company_id: int, sha256: str) -> str | None:
    """Why a draft with these bytes is dropped, or None: the same sha256 was
    reverted or rejected before, or waits as an open draft."""
    for status in session.exec(
        select(CompanyStandardSet.status).where(
            CompanyStandardSet.company_id == company_id,
            CompanyStandardSet.sha256 == sha256,
        )
    ).all():
        if status in ("reverted", "rejected"):
            return refusals.say("standards_file_before", status=status)
        if status in ("draft", "active"):
            return refusals.say("standards_file_already", status=status)
    return None


def tolerance_of(company: Company | None, default: float) -> float:
    value = getattr(company, "standards_unverifiable_tolerance", None)
    return float(value) if value is not None else default


def set_unverifiable_tolerance(
    session: Session,
    company: Company,
    value: float | None,
    actor: User,
    bounds: tuple[float, float],
) -> Company:
    """Set or clear (None: the default) the company's tolerance; audited."""
    if value is not None and not (bounds[0] <= value <= bounds[1]):
        raise setting.StandardsRefused(
            422,
            refusals.say("standards_tolerance", minimum=bounds[0], maximum=bounds[1]),
        )
    before = company.standards_unverifiable_tolerance
    company.standards_unverifiable_tolerance = value
    session.add(company)
    setting.audit(
        session,
        company.id,
        actor.email,
        "company_standards_tolerance_set",
        **{"from": before, "to": value},
    )
    session.commit()
    session.refresh(company)
    return company
