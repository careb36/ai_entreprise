"""The Verifier's ``company_standards`` check, the hold on the standards file
and its guards, and the exceptions in force (issue #700, part 2;
``docs/archive/design/COMPANY_STANDARDS.md`` §3.2, §3.3, §4, §10 T2/T3/T9,
§12 decisions 1 and 5).

The loop records, for a delivery of a task that pinned a set
(``loop/company_standards_delivery.py``), ``evidence["company_standards"]``:
the pinned version, the bytes it read back at the delivery's commit for the
files the byte-reading kinds need (only those the backend cannot already
confirm from what it sent and the daemon read back), each guard re-hashed
here from bytes the daemon sent, and each ``command`` standard's run in the
delivery's sandbox. ``check`` judges that record with the evaluation of
``company_standards_check`` (pure), and never reads what a producer said
about a standard (rules 1 and 2): no claim field is read.

- ``refuted`` when an applicable ``blocking`` standard failed and no
  exception in force covers it; the gate sends the task back with
  ``company standard violated`` and the failing ids (a code problem).
- ``unverifiable`` when none failed and a blocking standard could not be
  judged: a file not read back, a spent budget, a command that could not run
  (or did not run: the delivery tests off, no isolated sandbox), a guard the
  delivery changed (``guard_changed``) or that could not be re-hashed
  (``guard_unread``). It never collapses into ``pass`` (rule 3).
- ``pass`` otherwise, listing the ``finding`` failures and the skipped
  standards.

A failure or an unverifiable standard covered by an exception in force
(``platform/standard_exceptions.py``: approved by a second Owner, not lapsed)
stays listed, marked ``excepted`` with the exception's id and expiry, and does
not decide the outcome. The same reading applies to the catalogue's
``standards`` check (``except_catalogue``): a company never relaxes the
catalogue, but a time-boxed exception approved by two Owners is the recorded
risk acceptance decision 1 provides.

Holds (``risk_tier`` raised to ``high``, area ``company_standard``, so a
person decides at every autonomy level): a delivery that writes or deletes
``.fabrique/standards.toml`` or a file under a guard of the pinned set
(observed paths; declared ones may add, never remove), and a guard changed or
not re-hashable (§10 T2, T3). The edited file never changes the delivery's
own verdict: the set is the activated one, read from the platform's record.

Each check reads the record; nothing here calls the daemon, a model, the
network or a clock beyond the exceptions' expiry the platform compares.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

from sqlmodel import Session

from services.contracts import company_standards as schema
from services.contracts import roles as role_catalogue
from services.contracts.standards_catalogue import DISCIPLINES
from services.contracts.verdict_gaps import NOTHING_TO_CHECK
from services.evidence import claimed_paths, context_read
from services.evidence import company_standards_check as judge
from services.platform import company_standards_setting as setting
from services.platform import standard_exceptions

CHECK_NAME = judge.CHECK_NAME
EVIDENCE_KEY = "company_standards"
HOLD_AREA = "company_standard"
GUARD_CHANGED = "guard_changed"
GUARD_UNREAD = "guard_unread"
_QUOTED = 20


def for_role(standards: list[dict[str, Any]], role: str | None) -> list[dict]:
    """The standards that bind *role*: ``*``, the role, or a discipline it
    specialises (a ``BackendDeveloper`` is bound by what binds ``Developer``)."""
    name = role_catalogue.canonical(role) if role else ""
    bound = {name, *DISCIPLINES.get(name, ())} - {""}
    return [
        s
        for s in standards
        if schema.ALL_ROLES in (s.get("binds") or [])
        or bound & set(s.get("binds") or [])
    ]


def prompt_section(standards: list[dict[str, Any]], role: str | None) -> str:
    """The "Company standards" section for *role*, after the catalogue's and
    before the procedures (§3.3); empty when none binds it."""
    bound = for_role(standards, role)
    if not bound:
        return ""
    lines = [
        "\n\n## Company standards",
        (
            "This company adds these standards to the catalogue above; they "
            "never relax it. Each is [checked] on every delivery without a "
            "model, from what the platform observes: what you say about them "
            "is not how they are judged."
        ),
        "",
    ]
    for s in bound:
        lines.append(f"- {s.get('id')} {s.get('title')} [checked]: {s.get('rule')}")
    return "\n".join(lines)


def _under(path: str, guard: dict[str, Any]) -> bool:
    root = str(guard.get("path") or "")
    inside = path == root or path.startswith(root.rstrip("/") + "/")
    return inside and not schema.excluded(path, guard.get("exclude") or [])


def touched_guards(
    paths: list[str], guards: list[dict[str, Any]]
) -> tuple[list[str], list[str]]:
    """Pure: ``(standards file paths, guard paths)`` among *paths*."""
    own = [p for p in paths if p == schema.PATH]
    guarded = [p for p in paths if any(_under(p, g) for g in guards)]
    return own, guarded


def _paths(evidence: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """``(written, added, deleted)`` as the daemon reported them."""
    written, added, deleted = [], [], []
    for w in evidence.get("workspace_writes") or []:
        if not isinstance(w, dict) or not isinstance(w.get("path"), str):
            continue
        if w.get("status") == "written":
            written.append(w["path"])
            if w.get("change") == "added":
                added.append(w["path"])
        elif w.get("status") == "deleted":
            deleted.append(w["path"])
    return written, added, deleted


def autofixed(evidence: dict[str, Any]) -> set[str]:
    """The paths the platform's autofix changed after the delivery wrote them
    (``loop/delivery_autofix.py``): their write report is no longer the file."""
    fixed = (evidence.get("autofix") or {}).get("fixed") or []
    return {p for p in fixed if isinstance(p, str)}


def confirmed_texts(
    evidence: dict[str, Any], delivered: list[dict[str, Any]]
) -> dict[str, str]:
    """path → a text whose sha256, computed here, equals the sha256 of the
    daemon's **last** write report for that path: the answer's block or the
    edit tool's read-back, whichever the disk holds (never the first one by
    precedence). A path the autofix changed afterwards has none: its bytes
    are read again (#790)."""
    final: dict[str, Any] = {}
    for w in evidence.get("workspace_writes") or []:
        if isinstance(w, dict) and isinstance(w.get("path"), str):
            final[w["path"]] = w.get("sha256") if w.get("status") == "written" else None
    candidates = [*context_read.edited_texts(evidence)]
    candidates += [f for f in delivered if "edits" not in f]
    skip, texts = autofixed(evidence), {}
    for f in candidates:
        path, text = f.get("path"), f.get("content")
        if not isinstance(text, str) or path in skip or not final.get(path):
            continue
        if schema.sha256_hex(text.encode("utf-8")) == final[path]:
            texts[path] = text
    return texts


def _files(
    record: dict[str, Any], evidence: dict[str, Any], delivered: list[dict[str, Any]]
) -> dict[str, bytes | None]:
    """The bytes confirmed on disk: what the backend sent and the daemon read
    back with the same sha256, then what the loop read at the commit (each
    re-hashed here against the sha256 the loop computed)."""
    texts = confirmed_texts(evidence, delivered)
    files: dict[str, bytes | None] = {p: t.encode("utf-8") for p, t in texts.items()}
    for path, entry in (record.get("read") or {}).items():
        data = read_bytes(entry)
        if data is not None or path not in files:
            files[path] = data
    return files


def read_bytes(entry: Any) -> bytes | None:
    """The bytes of one ``read`` entry when its sha256 holds, else None."""
    if not isinstance(entry, dict) or entry.get("status") != "present":
        return None
    try:
        data = base64.b64decode(str(entry.get("content_b64") or ""), validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if schema.sha256_hex(data) == entry.get("sha256") else None


def _guards_of(standard: dict[str, Any], record: dict[str, Any]) -> tuple[str, list]:
    """``("", [])``, or the guard problem of a command standard and its paths."""
    seen = record.get("guards") or {}
    changed, unread = [], []
    for guard in standard.get("guards") or []:
        state = (seen.get(guard.get("path")) or {}).get("status")
        if state == "changed":
            changed.append(guard["path"])
        elif state != "same":
            unread.append(guard["path"])
    if changed:
        return GUARD_CHANGED, changed
    return (GUARD_UNREAD, unread) if unread else ("", [])


def _settle(entry: dict, standard: dict, record: dict) -> dict:
    """A command standard's entry given its guards and why it did not run."""
    if standard.get("kind") != "command" or entry["outcome"] == "skipped":
        return entry
    problem, guards = _guards_of(standard, record)
    if problem:
        observation = {"reason": problem, "guards": guards}
        return {**entry, "outcome": "unverifiable", "observation": observation}
    if entry["outcome"] == "not_run":
        why = (record.get("not_run") or {}).get(standard.get("id")) or "not run"
        return {**entry, "observation": {"reason": why}}
    return entry


def _excepting(entries: list[dict], exceptions: dict[str, Any]) -> list[dict]:
    out = []
    for e in entries:
        row = exceptions.get(e.get("id"))
        if row is not None and e["outcome"] in ("fail", "unverifiable", "not_run"):
            e = {**e, "excepted": _exception(row)}
        out.append(e)
    return out


def _exception(row: Any) -> dict[str, Any]:
    return {
        "exception_id": row.id,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


def exceptions_in_force(session: Session, company_id: int | None) -> dict[str, Any]:
    return {r.standard_id: r for r in standard_exceptions.in_force(session, company_id)}


def _detail(entry: dict[str, Any]) -> str:
    """Pure: where one failure is, from the platform's observation, for the
    send-back (at most three places)."""
    obs = entry.get("observation") or {}
    where: list[str] = []
    if obs.get("matches"):
        where = [f"{m['path']}:{m['line']}" for m in obs["matches"][:3]]
    elif obs.get("over"):
        where = [f"{o['path']} has {o['lines']} lines" for o in obs["over"][:3]]
        where.append(f"limit {obs.get('limit')}")
    elif obs.get("missing") is not None:
        when = ", ".join((obs.get("when") or [])[:3])
        where = [f"{when} without {', '.join(obs['missing'][:3])}"]
    elif obs.get("paths"):
        where = list(obs["paths"][:3])
    elif isinstance(obs.get("run"), dict):
        run = obs["run"]
        where = [
            f"`{run.get('run') or run.get('command')}` exited {run.get('exit_code')}"
        ]
    return f"{entry.get('id')}: {', '.join(where)}" if where else str(entry.get("id"))


def verdict(entries: list[dict], summary: dict[str, Any]) -> dict[str, Any]:
    """Pure: the check from the settled entries (module docstring)."""
    live = [e for e in entries if not e.get("excepted")]
    blocking = [e for e in live if e.get("severity") == "blocking"]
    failed = [e["id"] for e in blocking if e["outcome"] == "fail"]
    unjudged = [
        e["id"] for e in blocking if e["outcome"] in ("unverifiable", "not_run")
    ]
    findings = [
        e["id"]
        for e in live
        if e.get("severity") == "finding" and e["outcome"] == "fail"
    ]
    by = {o: [e["id"] for e in entries if e["outcome"] == o] for o in judge.OUTCOMES}
    excepted = [e["id"] for e in entries if e.get("excepted")]
    if failed:
        details = "; ".join(_detail(e) for e in blocking if e["outcome"] == "fail")
        outcome = "refuted"
        text = f"company standard violated: {', '.join(failed[:_QUOTED])} ({details})"
    elif unjudged:
        outcome = "unverifiable"
        text = f"company standards not judged: {', '.join(unjudged[:_QUOTED])}"
    else:
        outcome = "pass"
        text = f"{len(by['pass'])} company standard(s) passed"
        if findings:
            text += f"; findings: {', '.join(findings[:_QUOTED])}"
    if excepted:
        text += f"; excepted: {', '.join(excepted[:_QUOTED])}"
    return {
        "name": CHECK_NAME,
        "outcome": outcome,
        # Every standard of the set was skipped: none applied to the delivery.
        NOTHING_TO_CHECK: len(by["skipped"]) == len(entries),
        "observation": text,
        "set": summary,
        "failed": failed,
        "unjudged": unjudged,
        "findings": findings,
        "skipped": by["skipped"],
        "excepted": excepted,
        "entries": entries,
    }


def check(
    session: Session,
    company_id: int | None,
    evidence: dict[str, Any] | None,
    delivered: list[dict[str, Any]],
    declared: list[str],
    exceptions: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[tuple[str, str]]]:
    """``(the company_standards check or None, holds)`` for one delivery."""
    record = (evidence or {}).get(EVIDENCE_KEY)
    if not isinstance(record, dict):
        return None, []
    row = setting.by_id(session, company_id, record.get("set_id"))
    if row is None:
        reason = "the pinned standards version is not in the platform's record"
        if record.get("error"):
            reason = f"the task's standards pin could not be read: {record['error']}"
        unknown = {
            "name": CHECK_NAME,
            "outcome": "unverifiable",
            "observation": reason,
            "set": {"set_version_id": record.get("set_id")},
        }
        return unknown, [(reason, HOLD_AREA)]
    standards = (row.parsed or {}).get("standards") or []
    summary = {
        "set_version_id": row.id,
        "version": row.version,
        "sha256": row.sha256,
        "source_commit": row.source_commit,
    }
    written, added, deleted = _paths(evidence or {})
    obs = judge.Observation(
        written=written,
        added=added,
        deleted=deleted,
        declared=list(declared),
        files=_files(record, evidence or {}, delivered),
        baselines=row.baselines or {},
    )
    runs = {k: v for k, v in (record.get("runs") or {}).items() if isinstance(v, dict)}
    entries = [
        _settle(e, s, record)
        for e, s in zip(judge.evaluate(standards, obs, runs), standards, strict=True)
    ]
    if exceptions is None:
        exceptions = exceptions_in_force(session, company_id)
    result = verdict(_excepting(entries, exceptions), summary)
    holds: list[tuple[str, str]] = []
    own, guarded = touched_guards(
        sorted({*written, *deleted, *declared}), schema.guard_specs(standards)
    )
    if own or guarded:
        paths = ", ".join([*own, *guarded][:_QUOTED])
        holds.append(
            (
                f"the delivery edits the company's standards or a guard: {paths}",
                HOLD_AREA,
            )
        )
    # Every guard of the set, whether or not its standard applied (#790).
    seen = record.get("guards") or {}
    for spec in schema.guard_specs(standards):
        state = (seen.get(spec["path"]) or {}).get("status")
        if state != "same":
            reason = GUARD_CHANGED if state == "changed" else GUARD_UNREAD
            holds.append((f"guard {spec['path']}: {reason}", HOLD_AREA))
    result["held"] = [r for r, _a in holds]
    return result, holds


def except_catalogue(
    check_: dict[str, Any] | None, exceptions: dict[str, Any]
) -> dict[str, Any] | None:
    """The catalogue's ``standards`` check with each blocking finding an
    exception in force covers marked ``excepted``; refuted only while a
    blocking finding is not excepted. Nothing else changes."""
    if not check_ or check_.get("outcome") != "refuted" or not exceptions:
        return check_
    findings = []
    for f in check_.get("findings") or []:
        row = exceptions.get(f.get("standard"))
        findings.append({**f, "excepted": _exception(row)} if row is not None else f)
    live = [
        f for f in findings if f.get("severity") == "blocking" and not f.get("excepted")
    ]
    if live:
        return {**check_, "findings": findings}
    ids = sorted({f["standard"] for f in findings if f.get("excepted")})
    return {
        **check_,
        "outcome": "pass",
        "findings": findings,
        "observation": f"{check_.get('observation')} (excepted: {', '.join(ids)})",
    }


def checks(
    session: Session,
    run: Any,
    evidence: dict[str, Any] | None,
    catalogue_check: dict[str, Any] | None,
    delivered: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """The catalogue's check (exceptions applied) and the company's, with
    the holds, for ``verification.verify_agent_run``. The declared paths
    (``claimed_paths``) may add to a match or a hold, never remove one."""
    # Read only when an exception could change something: a refuted catalogue
    # check, or a pinned company set.
    needed = (catalogue_check or {}).get("outcome") == "refuted" or isinstance(
        (evidence or {}).get(EVIDENCE_KEY), dict
    )
    exceptions = exceptions_in_force(session, run.company_id) if needed else {}
    out = [c for c in [except_catalogue(catalogue_check, exceptions)] if c]
    declared = claimed_paths.declared_paths(run.claims, evidence)
    company, holds = check(
        session, run.company_id, evidence, delivered, declared, exceptions
    )
    if company is not None:
        out.append(company)
    return out, holds
