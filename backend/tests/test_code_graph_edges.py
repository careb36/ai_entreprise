"""The code graph's edges from records (issue #438, fourth slice).

``services/tools/code_graph_edges.py``: the architecture's and the plan's
claims, a confirmed task relation, the daemon's ``touched`` and the
Verifier's ``verified`` / ``refuted`` observations, each stored with its
source and the record it was copied from, and read back by ref with its
class. Both stores (Postgres, Neo4j through a fake driver) answer the read.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from config import settings
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from models.code_graph import EDGE_KINDS, EDGE_SOURCES, CodeGraphEdge
from models.company import Company
from models.sprint import BacklogItem, Sprint
from models.task_relation import TaskRelation
from services.tools import (
    code_graph,
    code_graph_edges,
    code_graph_neo4j,
    code_graph_store,
    code_graph_tasks,
)
from sqlmodel import select

ROOT = "/projects/shop"
ARCH = {
    "modules": [
        {
            "id": "MOD-1",
            "name": "Store",
            "path": "pkg/store.py",
            "covers": ["REQ-1"],
            "depends_on": ["Db"],
        },
        {"id": "MOD-2", "name": "Db", "path": "pkg/db.py", "covers": ["REQ-2"]},
    ]
}


def _company(session, name="Edges Co"):
    company = Company(company_name=name, autonomy_level=2)
    session.add(company)
    session.commit()
    session.refresh(company)
    return company


def _run(session, company_id, item_id, verdict, writes):
    earlier = session.exec(
        select(AgentRun).where(
            AgentRun.company_id == company_id,
            AgentRun.external_ref == f"task-{item_id}",
        )
    ).all()
    run = AgentRun(
        company_id=company_id,
        external_ref=f"task-{item_id}",
        version=len(earlier) + 1,
        producer=TASK_WORKER_PRODUCER,
        subject={"backlog_item_id": item_id, "title": "Store"},
        artifact_digest="0" * 64,
        artifact_size=0,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    session.add(
        Verification(
            company_id=company_id,
            agent_run_id=run.id,
            verdict=verdict,
            evidence={
                "workspace_writes": [
                    {"path": p, "status": "written", "sha256": sha} for p, sha in writes
                ]
            },
        )
    )
    session.commit()
    return run


def _tasks(session, company_id):
    sprint = Sprint(
        company_id=company_id, sprint_name="S", scope_size="M", status="active"
    )
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    first = BacklogItem(sprint_id=sprint.id, title="Db", covers=["REQ-2.1"])
    session.add(first)
    session.commit()
    session.refresh(first)
    second = BacklogItem(
        sprint_id=sprint.id,
        title="Store",
        covers=["REQ-1.1", " ", 3],
        depends_on=[first.id, "x", first.id],
    )
    session.add(second)
    session.commit()
    session.refresh(second)
    return first, second


def _relation(session, company_id, task, related, **extra):
    low, high = sorted((task.id, related.id))
    row = TaskRelation(
        company_id=company_id,
        task_id=task.id,
        related_task_id=related.id,
        pair_low=low,
        pair_high=high,
        proposed_by="someone@example.test",
        proposed_role="person",
        **extra,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _store(session):
    return code_graph_store.SqlStore(session.get_bind())


def _got(rows):
    return {(r.kind, r.from_ref, r.to_ref, r.source) for r in rows}


def test_every_record_gives_its_edges_with_its_source(sqlite_session):
    company = _company(sqlite_session)
    other = _company(sqlite_session, "Other Co")
    first, second = _tasks(sqlite_session, company.id)
    good = _run(
        sqlite_session, company.id, second.id, "verified", [("pkg/store.py", "b" * 64)]
    )
    bad = _run(
        sqlite_session, company.id, first.id, "refuted", [("pkg/db.py", "c" * 64)]
    )
    unsure = _run(
        sqlite_session, company.id, first.id, "unverifiable", [("pkg/x.py", "d" * 64)]
    )
    _run(sqlite_session, other.id, 99, "verified", [("pkg/other.py", "e" * 64)])
    relation = _relation(
        sqlite_session,
        company.id,
        first,
        second,
        kind="blocked_by",
        state="confirmed",
        confirmed_by="someone@example.test",
    )
    counts = code_graph_edges.record_edges(
        _store(sqlite_session),
        sqlite_session.get_bind(),
        company.id,
        ROOT,
        ARCH,
        architecture_id=3,
    )
    rows = sqlite_session.exec(select(CodeGraphEdge)).all()
    got = _got(rows)
    # The architecture: claims a person approved.
    assert ("implements", "module:MOD-1", "requirement:REQ-1", "architecture") in got
    assert ("implements", "module:MOD-1", "file:pkg/store.py", "architecture") in got
    assert ("depends_on", "module:MOD-1", "module:MOD-2", "architecture") in got
    # The plan: each task's criteria and the tasks it waits for, once each.
    t1, t2 = f"task:{first.id}", f"task:{second.id}"
    assert ("implements", t2, "requirement:REQ-1.1", "plan") in got
    assert ("implements", t1, "requirement:REQ-2.1", "plan") in got
    assert ("depends_on", t2, t1, "plan") in got
    assert sum(1 for r in rows if r.source == "plan") == 3
    # A confirmed relation, its confirmer named only as a person.
    assert ("depends_on", t1, t2, "task_relations") in got
    rel = next(r for r in rows if r.source == "task_relations")
    assert rel.source_ref == f"task_relation:{relation.id}"
    assert rel.detail == {"confirmed_by": "person"}
    assert "example.test" not in json.dumps([r.detail for r in rows])
    # The daemon's observations: every run touched what it wrote ...
    for run, path in ((good, "pkg/store.py"), (bad, "pkg/db.py"), (unsure, "pkg/x.py")):
        assert ("touched", f"run:{run.id}", f"file:{path}", "workspace") in got
    # ... and the Verifier's verdicts, unverifiable giving none.
    assert ("verified", "file:pkg/store.py", f"run:{good.id}", "verification") in got
    assert ("refuted", "file:pkg/db.py", f"run:{bad.id}", "verification") in got
    assert not [r for r in rows if r.source == "verification" and "x.py" in r.from_ref]
    refuted = next(r for r in rows if r.kind == "refuted")
    assert refuted.detail == {"sha256": "c" * 64, "backlog_item_id": first.id}
    # Another company's runs are not this company's edges.
    assert not [r for r in rows if "other.py" in r.to_ref + r.from_ref]
    assert {r.source for r in rows} == set(EDGE_SOURCES)
    assert {r.kind for r in rows} == set(EDGE_KINDS)
    assert counts == {
        "architecture": 5,
        "plan": 3,
        "task_relations": 1,
        "workspace": 3,
        "verification": 2,
    }
    # Recording again replaces each source's edges; nothing is duplicated.
    code_graph_edges.record_edges(
        _store(sqlite_session),
        sqlite_session.get_bind(),
        company.id,
        ROOT,
        {"modules": []},
        architecture_id=4,
    )
    sqlite_session.expire_all()
    again = sqlite_session.exec(select(CodeGraphEdge)).all()
    assert len(again) == len(rows) - 5
    assert not [r for r in again if r.source == "architecture"]


def test_only_a_confirmed_blocked_by_is_a_dependency():
    def rel(rid, task, related, kind, state, by=None):
        return SimpleNamespace(
            id=rid,
            task_id=task,
            related_task_id=related,
            kind=kind,
            state=state,
            confirmed_by=by,
        )

    edges = code_graph_edges.relation_edges(
        [
            rel(1, 1, 2, "blocked_by", "proposed"),
            rel(2, 2, 1, "duplicate", "confirmed", "someone@example.test"),
            rel(3, 3, 3, "blocked_by", "confirmed", "someone@example.test"),
            rel(4, 1, 2, "blocked_by", "confirmed", "rule:carry_over"),
        ]
    )
    assert edges == [
        {
            "kind": "depends_on",
            "from_ref": "task:1",
            "to_ref": "task:2",
            "source_ref": "task_relation:4",
            "detail": {"confirmed_by": "rule:carry_over"},
        }
    ]


def test_the_edges_are_read_by_ref_with_their_class(sqlite_session):
    company = _company(sqlite_session)
    first, second = _tasks(sqlite_session, company.id)
    good = _run(
        sqlite_session, company.id, second.id, "verified", [("pkg/store.py", "b" * 64)]
    )
    store = _store(sqlite_session)
    code_graph_edges.record_edges(
        store, sqlite_session.get_bind(), company.id, ROOT, ARCH, architecture_id=3
    )
    around = code_graph_edges.around(store, company.id, ROOT, ["file:pkg/store.py"])
    assert [(e["kind"], e["from_ref"], e["to_ref"], e["class"]) for e in around] == [
        ("implements", "module:MOD-1", "file:pkg/store.py", "claim"),
        ("touched", f"run:{good.id}", "file:pkg/store.py", "observation"),
        ("verified", "file:pkg/store.py", f"run:{good.id}", "observation"),
    ]
    assert around[2]["detail"]["sha256"] == "b" * 64
    task = code_graph_edges.around(
        store, company.id, ROOT, [f"task:{second.id}"], kinds=("depends_on",)
    )
    assert [(e["from_ref"], e["to_ref"], e["source"]) for e in task] == [
        (f"task:{second.id}", f"task:{first.id}", "plan")
    ]
    # Another folder, another company, or no refs: nothing.
    assert (
        code_graph_edges.around(store, company.id, "/elsewhere", ["file:pkg/store.py"])
        == []
    )
    assert (
        code_graph_edges.around(store, company.id + 1, ROOT, ["file:pkg/store.py"])
        == []
    )
    assert code_graph_edges.around(store, company.id, ROOT, []) == []


def test_the_writes_carry_the_latest_verdict_and_the_daemons_sha256(sqlite_session):
    company = _company(sqlite_session)
    good = _run(sqlite_session, company.id, 1, "refuted", [("a.py", "A" * 64)])
    # A later verification of the same run, with no report of its own: its
    # verdict is the run's, the earlier report still says what was written.
    sqlite_session.add(
        Verification(
            company_id=company.id,
            agent_run_id=good.id,
            verdict="verified",
            evidence={},
        )
    )
    sqlite_session.commit()
    bad = _run(sqlite_session, company.id, 2, "refuted", [("b.py", "b" * 64)])
    bad_report = sqlite_session.exec(
        select(Verification).where(Verification.agent_run_id == bad.id)
    ).one()
    bad_report.evidence = {
        "workspace_writes": [
            {"path": "b.py", "status": "written", "sha256": "b" * 64},
            {"path": "c.py", "status": "refused"},
            "not a write",
        ]
    }
    sqlite_session.add(bad_report)
    sqlite_session.commit()
    every = code_graph_edges.recorded_writes(sqlite_session, company.id)
    assert [(w["run_id"], w["path"], w["verdict"], w["sha256"]) for w in every] == [
        (bad.id, "b.py", "refuted", "b" * 64),
        (good.id, "a.py", "verified", "a" * 64),
    ]
    assert every[1]["backlog_item_id"] == 1
    assert code_graph_edges.recorded_writes(sqlite_session, company.id + 1) == []


class _FakeNeo4j:
    def __init__(self, rows=None):
        self.runs, self.rows = [], rows or {}

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, cypher, **params):
        self.runs.append((" ".join(cypher.split()), params))
        for key, rows in self.rows.items():
            if key in cypher:
                return rows
        return []

    def close(self):
        pass


def test_the_neo4j_store_reads_the_edges_scoped_with_their_detail(monkeypatch):
    fake = _FakeNeo4j(
        rows={
            "RETURN e.kind AS kind": [
                {
                    "kind": "refuted",
                    "from_ref": "file:a.py",
                    "to_ref": "run:4",
                    "source": "verification",
                    "source_ref": "verification:9",
                    "detail": json.dumps({"sha256": "a" * 64}),
                    "recorded_at": "2026-12-07T10:00:00",
                },
                {
                    "kind": "depends_on",
                    "from_ref": "task:2",
                    "to_ref": "task:1",
                    "source": "plan",
                    "source_ref": "task:2",
                    "detail": "not json",
                    "recorded_at": "2026-12-07T10:00:00",
                },
            ]
        }
    )
    monkeypatch.setattr(code_graph_neo4j, "_driver", lambda: fake)
    store = code_graph_neo4j.Neo4jStore()
    assert store.edges(1, ROOT, []) == [] and fake.runs == []
    around = code_graph_edges.around(store, 1, ROOT, ["file:a.py", "task:2"])
    assert [(e["kind"], e["class"], e["detail"]) for e in around] == [
        ("depends_on", "claim", None),
        ("refuted", "observation", {"sha256": "a" * 64}),
    ]
    cypher, params = fake.runs[-1]
    assert params == {"company_id": 1, "root": ROOT, "refs": ["file:a.py", "task:2"]}
    assert cypher.count("company_id: $company_id, root: $root") == 2


# --- the tasks around a task in its related code (fifth slice) -----------------


def _around_tasks(session, company_id):
    """A covers REQ-1.1 and waits for E; B covers REQ-1.1 too, C the whole
    REQ-1, D only REQ-2.1. B's latest run is verified, C's refuted, E has none."""
    sprint = Sprint(
        company_id=company_id, sprint_name="S", scope_size="M", status="active"
    )
    session.add(sprint)
    session.commit()
    session.refresh(sprint)

    def item(title, covers, depends_on=None):
        row = BacklogItem(
            sprint_id=sprint.id, title=title, covers=covers, depends_on=depends_on
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return row

    e = item("Schema", ["REQ-3.1"])
    a = item("Checkout", ["REQ-1.1"], [e.id])
    b = item("Cart", ["REQ-1.1", "REQ-1.2"])
    c = item("Orders", ["REQ-1"])
    d = item("Mail", ["REQ-2.1"])
    _run(session, company_id, b.id, "refuted", [("pkg/cart.py", "1" * 64)])
    _run(session, company_id, b.id, "verified", [("pkg/cart.py", "2" * 64)])
    _run(session, company_id, c.id, "refuted", [("pkg/orders.py", "3" * 64)])
    return SimpleNamespace(a=a, b=b, c=c, d=d, e=e, sprint=sprint)


def _lines_of(text):
    return [line for line in text.splitlines() if line.startswith("- task")]


def test_the_tasks_around_come_from_the_stored_edges(sqlite_session):
    company = _company(sqlite_session)
    other = _company(sqlite_session, "Other Co")
    t = _around_tasks(sqlite_session, company.id)
    _around_tasks(sqlite_session, other.id)  # Another company's REQ-1.1.
    engine = sqlite_session.get_bind()
    code_graph_edges.record_edges(
        _store(sqlite_session), engine, company.id, ROOT, None
    )
    text, found = code_graph_tasks.section(engine, company.id, ROOT, t.a.id)
    assert found == {
        "source": "stored", "same_criteria": 2, "depends_on": 1, "dependents": 0,
    }  # fmt: skip
    assert text.startswith(code_graph_tasks.HEADING)
    assert "as recorded at the last sync" in text
    assert _lines_of(text) == [
        # The latest run's verdict, not an earlier one.
        f'- task {t.c.id} "Orders" (REQ-1): latest run refuted — its delivery did not hold',
        f'- task {t.b.id} "Cart" (REQ-1.1): latest run verified',
        f'- task {t.e.id} "Schema": no run yet',
    ]
    assert "Mail" not in text  # REQ-2.1 is not this task's.
    # The plan's claim and the Verifier's record are named apart.
    assert "plan's claim" in text and "Verifier's record" in text


def test_without_stored_edges_the_records_give_the_same_tasks(sqlite_session):
    company = _company(sqlite_session)
    t = _around_tasks(sqlite_session, company.id)
    engine = sqlite_session.get_bind()
    code_graph_edges.record_edges(
        _store(sqlite_session), engine, company.id, ROOT, None
    )
    stored, _ = code_graph_tasks.section(engine, company.id, ROOT, t.a.id)
    # Nothing stored for this folder: the same edges from the records now.
    text, found = code_graph_tasks.section(engine, company.id, "/elsewhere", t.a.id)
    assert found["source"] == "records"
    assert "as the plan holds it now" in text
    assert _lines_of(text) == _lines_of(stored)
    # A task planned after the sync is not in the store: read from the records.
    late = BacklogItem(sprint_id=t.sprint.id, title="Refunds", covers=["REQ-1.2"])
    sqlite_session.add(late)
    sqlite_session.commit()
    sqlite_session.refresh(late)
    text, found = code_graph_tasks.section(engine, company.id, ROOT, late.id)
    assert found == {
        "source": "records", "same_criteria": 2, "depends_on": 0, "dependents": 0,
    }  # fmt: skip
    assert [line.split('"')[1] for line in _lines_of(text)] == ["Orders", "Cart"]


def test_the_tasks_around_are_left_out_when_off_or_alone(sqlite_session, monkeypatch):
    company = _company(sqlite_session)
    t = _around_tasks(sqlite_session, company.id)
    engine = sqlite_session.get_bind()
    alone, found = code_graph_tasks.section(engine, company.id, ROOT, t.d.id)
    assert alone == "" and found == {
        "source": "records", "same_criteria": 0, "depends_on": 0, "dependents": 0,
    }  # fmt: skip
    assert code_graph_tasks.section(None, company.id, ROOT, t.a.id) == ("", None)
    assert code_graph_tasks.section(engine, company.id, ROOT, "7") == ("", None)
    monkeypatch.setattr(settings, "CODE_GRAPH_TASK_EDGES", False)
    assert code_graph_tasks.section(engine, company.id, ROOT, t.a.id) == ("", None)


def test_the_tasks_waiting_for_a_task_are_named_newest_first(sqlite_session):
    company = _company(sqlite_session)
    t = _around_tasks(sqlite_session, company.id)
    pay = BacklogItem(sprint_id=t.sprint.id, title="Pay", covers=["REQ-4.1"])
    sqlite_session.add(pay)
    sqlite_session.commit()
    sqlite_session.refresh(pay)
    # A confirmed blocked_by, across the plan: Pay waits for Schema too.
    _relation(
        sqlite_session, company.id, pay, t.e, kind="blocked_by", state="confirmed"
    )
    engine = sqlite_session.get_bind()
    code_graph_edges.record_edges(
        _store(sqlite_session), engine, company.id, ROOT, None
    )
    text, found = code_graph_tasks.section(engine, company.id, ROOT, t.e.id)
    assert found == {
        "source": "stored", "same_criteria": 0, "depends_on": 0, "dependents": 2,
    }  # fmt: skip
    waiting = text.split("Tasks that wait for this one")[1]
    assert _lines_of(waiting) == [
        f'- task {pay.id} "Pay": no run yet',
        f'- task {t.a.id} "Checkout": no run yet',
    ]
    assert "which wait for it is the plan's claim" in text
    # The same tasks from the records when nothing is stored for the folder.
    records, found = code_graph_tasks.section(engine, company.id, "/x", t.e.id)
    assert found["source"] == "records" and _lines_of(records) == _lines_of(text)
    # The list is bounded.
    many = {"same": {}, "depends_on": [], "dependents": list(range(10, 0, -1))}
    names = {n: f"T{n}" for n in range(1, 11)}
    shown = _lines_of(code_graph_tasks.render(many, names, {}, ""))
    assert len(shown) == code_graph_tasks.DEPENDENTS_SHOWN


def test_the_tasks_come_last_in_the_section_and_are_cut_first(monkeypatch):
    reply = {
        "files": [
            {
                "path": "pkg/a.py",
                "seed": True,
                "used_by": [{"path": "pkg/b.py", "names": ["run"]}],
            },
            {"path": "pkg/b.py"},
        ]
    }
    tasks = code_graph_tasks.HEADING + '\n- task 2 "Cart": latest run verified'
    text = code_graph.render(reply, [], 4000, tasks)
    assert text.endswith(tasks)
    assert text.index("### What uses them") < text.index(code_graph_tasks.HEADING)
    short = code_graph.render(reply, [], len(text) - 10, tasks)
    assert code_graph_tasks.HEADING not in short and "pkg/b.py" in short
    # The outcome says what was found and whether the budget kept it.
    monkeypatch.setattr(
        code_graph_tasks,
        "section",
        lambda engine, company_id, root, task_id: (
            tasks,
            {"source": "stored", "same_criteria": 1, "depends_on": 0, "root": root},
        ),
    )
    monkeypatch.setattr(settings, "CODE_GRAPH_MAX_CHARS", 4000)
    out, outcome = code_graph.related_outcome(
        lambda subject, payload, timeout: reply,
        "/wt/task-2",
        ["pkg/a.py"],
        company_id=None,
        engine=None,
        task_id=2,
        edges_root=ROOT,
    )
    assert out.endswith(tasks)
    assert outcome["tasks"] == {
        "source": "stored",
        "same_criteria": 1,
        "depends_on": 0,
        "root": ROOT,
        "shown": True,
    }
