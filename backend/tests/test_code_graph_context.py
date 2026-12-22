"""The related code around what a task changes (issue #438, third slice).

The daemon's ``workspace.related`` (``vscode-daemon/code_graph.py``) runs for
real against ``tmp_path``. Covered here: the tests the section names (those
that use a starting file, then those that use a file that uses one), the
section's named outcome (``code_graph.related_outcome``) and the one line the
prompt carries when the daemon cannot be read, the seeds a task's own text
names (``loop/worker/related``), the outcome on the run's prompt measure
(``prompt_budget.fit``, ``section_outcomes``) and its count in the cost views
(``models/prompt_weight``). Sixth slice: the recent runs read from the stored
``touched`` and verdict edges (``code_graph_runs``), with the scan when none
is stored. Seventh slice: the names a task mentions, resolved through the
stored graph to the one file each names (``code_graph_names``).
"""

from __future__ import annotations

import code_graph as daemon_graph  # the daemon's module, on sys.path via conftest
import pytest
import repo_map
import worker_stages
from config import settings
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from models.company import Company
from models.sprint import BacklogItem, Sprint
from services.loop.worker import execute as worker_execute
from services.loop.worker import prompt_budget, related, sprint_notes
from services.models import prompt_weight
from services.tools import (
    code_graph,
    code_graph_edges,
    code_graph_names,
    code_graph_runs,
    code_graph_store,
    developer_tools,
)
from services.tools.developer_tools import DaemonReplyError
from sqlmodel import Session, select


@pytest.fixture(autouse=True)
def map_state(tmp_path, monkeypatch):
    monkeypatch.setenv("FABRIQUE_MAP_STATE", str(tmp_path / "map-state"))
    monkeypatch.setattr(settings, "CODE_GRAPH_STORE", "off")


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    for folder in ("pkg", "tests", "web"):
        (root / folder).mkdir(parents=True)
    (root / "pkg" / "db.py").write_text("def connect_database(url):\n    return url\n")
    (root / "pkg" / "store.py").write_text(
        "from pkg.db import connect_database\n\n\nclass Store:\n"
        "    def get_item(self, key):\n        return connect_database(key)\n"
    )
    (root / "pkg" / "api.py").write_text(
        "from pkg.store import Store\n\n\n"
        "def handle_request(key):\n    return Store().get_item(key)\n"
    )
    (root / "tests" / "test_store.py").write_text(
        "from pkg.store import Store\n\n\ndef test_get_item():\n"
        "    assert Store().get_item('k') == 'k'\n"
    )
    (root / "tests" / "test_api.py").write_text(
        "from pkg.api import handle_request\n\n\ndef test_handle():\n"
        "    assert handle_request('k') == 'k'\n"
    )
    (root / "web" / "util.ts").write_text(
        "export function formatName(name: string) {\n  return name;\n}\n"
    )
    (root / "web" / "util.test.ts").write_text(
        "import { formatName } from './util';\nformatName('a');\n"
    )
    return root


class _Requester:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error
        self.calls = []

    def __call__(self, subject, payload, timeout):
        self.calls.append((subject, payload))
        if subject != code_graph.SUBJECT:
            raise DaemonReplyError("no responders")
        if self.error:
            raise self.error
        if self.reply is not None:
            return self.reply
        return daemon_graph.related(payload["workspace_root"], payload)


def _outcome(requester, root, seeds, **kw):
    return code_graph.related_outcome(
        requester, root, seeds, company_id=None, engine=None, **kw
    )


# --- the tests the section names -----------------------------------------------


def test_the_test_rule_is_the_repository_maps():
    paths = [
        "tests/test_store.py", "pkg/store.py", "pkg/store_test.py", "web/util.test.ts",
        "web/util.spec.tsx", "src/__tests__/a.js", "test/helpers.py", "pkg/testing.py",
        "test_root.py", "pkg/contest.py", "docs/tests.md/x.py", "latest/a.py",
    ]  # fmt: skip
    for path in paths:
        assert code_graph.is_test_path(path) is repo_map._is_test(path), path


def test_tests_are_listed_apart_and_callers_come_first(project):
    text, outcome = _outcome(_Requester(), str(project), ["pkg/store.py"])
    callers = text.index("### What uses them")
    tests = text.index("### Tests to run")
    uses = text.index("### What they use")
    assert callers < tests < uses
    assert "- pkg/api.py: Store, get_item" in text[callers:tests]
    assert "test_store" not in text[callers:tests]  # a test is not a caller
    assert "- tests/test_store.py: Store, get_item" in text[tests:uses]
    # A test of a caller: one hop further, read from the caller's own edges.
    assert "- tests/test_api.py (through pkg/api.py)" in text[tests:uses]
    assert outcome == {
        "status": "included", "reason": None, "seeds": 1, "origins": {},
        "source": "daemon", "seeds_matched": 1, "seeds_unmatched": 0,
        "partial": False, "files": 4, "callers": 1, "tests": 2,
    }  # fmt: skip


def test_javascript_tests_by_name_and_the_cap(project, monkeypatch):
    text, _ = _outcome(_Requester(), str(project), ["web/util.ts"])
    assert "### Tests to run" in text and "- web/util.test.ts: formatName" in text
    assert "### What uses them" not in text  # its only user is a test
    monkeypatch.setattr(code_graph, "TESTS_SHOWN", 1)
    text, outcome = _outcome(_Requester(), str(project), ["pkg/store.py"])
    assert "tests/test_store.py" in text and "tests/test_api.py" not in text
    assert outcome["tests"] == 2  # counted before the cap


# --- why the section is there or not -----------------------------------------------


@pytest.mark.parametrize(
    ("requester", "reason", "line"),
    [
        (_Requester(error=DaemonReplyError("no responders")), "daemon_absent", "no workspace daemon answered"),
        (_Requester(error=TimeoutError()), "daemon_timeout", "did not answer in time"),
        (_Requester(error=RuntimeError("boom")), "daemon_error", "could not walk the project"),
        (_Requester(reply=["not", "a", "dict"]), "reply_not_understood", "could not be read"),
    ],
)  # fmt: skip
def test_a_daemon_that_cannot_be_read_is_named_in_one_line(
    project, requester, reason, line
):
    text, outcome = _outcome(requester, str(project), ["pkg/store.py"])
    assert text.startswith("\n\n## Related code\nNot available for this task: ")
    assert line in text and "workspace tools" in text
    assert outcome == {"status": "omitted", "reason": reason, "seeds": 1, "origins": {}}
    assert len(text) < 400


def test_a_graph_that_answered_with_nothing_leaves_the_prompt_as_it_was(
    project, monkeypatch
):
    text, outcome = _outcome(
        _Requester(), str(project), ["docs/new.md", "pkg/missing.py"], origins={"x": 2}
    )
    assert text == ""
    assert outcome["reason"] == "seeds_not_in_project"
    assert (outcome["seeds_matched"], outcome["seeds_unmatched"]) == (0, 2)
    assert outcome["origins"] == {"x": 2} and outcome["source"] == "daemon"
    assert _outcome(_Requester(), str(project), [])[1]["reason"] == "no_seeds"
    assert _outcome(_Requester(), None, ["a.py"])[1]["reason"] == "no_project_folder"
    # A budget too small for the line: nothing, the cause still recorded.
    monkeypatch.setattr(settings, "CODE_GRAPH_MAX_CHARS", 50)
    absent = _Requester(error=TimeoutError())
    assert _outcome(absent, str(project), ["pkg/store.py"]) == (
        "",
        {"status": "omitted", "reason": "daemon_timeout", "seeds": 1, "origins": {}},
    )
    monkeypatch.setattr(settings, "CODE_GRAPH_MAX_CHARS", 0)
    unused = _Requester()
    assert _outcome(unused, str(project), ["pkg/store.py"])[1] == {
        "status": "omitted",
        "reason": "disabled",
    }
    assert unused.calls == []


# --- the seeds a task names, and the outcome on the prompt measure ------------------


def _task(session, title, description):
    company = Company(company_name="Context Co", autonomy_level=2)
    session.add(company)
    session.commit()
    session.refresh(company)
    sprint = Sprint(
        company_id=company.id, sprint_name="S", scope_size="M", status="active"
    )
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    item = BacklogItem(
        sprint_id=sprint.id, title=title, description=description, status="todo"
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return company, item


def test_task_paths_keep_the_sprint_boards_rule():
    item = BacklogItem(
        title="Fix ./pkg/store.py.",
        description="See `web/util.ts`, docs/notes.md and README; not 1.5 or v2.",
    )
    assert related.task_paths(item) == ["pkg/store.py", "web/util.ts", "docs/notes.md"]
    assert not hasattr(sprint_notes, "_task_paths")  # one rule, in related


@pytest.fixture()
def bound(project, monkeypatch, sqlite_session):
    engine = sqlite_session.get_bind()
    worker_stages.use_engine(monkeypatch, engine)
    requester = _Requester()
    developer_tools.bind(object(), object(), lambda company_id: str(project))
    monkeypatch.setattr(developer_tools, "_request_from_thread", requester)
    yield requester, engine
    developer_tools.unbind()


def _developer_prompt(company_id, item, role="Developer"):
    return worker_execute._developer_prompt(
        {"id": item.id, "title": item.title, "description": item.description},
        {"role": role}, "S", None, None, None, company_id, None, None, None,
    )  # fmt: skip


def test_the_paths_a_task_names_seed_its_related_code(bound, sqlite_session):
    requester, engine = bound
    company, item = _task(
        sqlite_session,
        "Cache the store",
        "Change pkg/store.py and keep docs/cache.md current.",
    )
    with Session(engine) as session:
        origins = related.seeds_by_origin(session, company.id, item.id)
        # The sprint board's notes read the recorded seeds only (they take
        # the text's paths apart, through ``task_paths``).
        assert related.seeds_for(session, company.id, item.id) == []
    assert origins == {
        "architecture": [], "rework": [], "task_text": ["pkg/store.py", "docs/cache.md"],
    }  # fmt: skip
    text, _feedback, measure = _developer_prompt(company.id, item)
    asked = [c[1] for c in requester.calls if c[0] == code_graph.SUBJECT]
    assert asked[0]["seeds"] == ["pkg/store.py", "docs/cache.md"]
    assert "### Starting files\n- pkg/store.py" in text
    assert "- tests/test_store.py: Store, get_item" in text
    outcome = measure["section_outcomes"]["related_code"]
    assert outcome["status"] == "included" and outcome["reason"] is None
    assert outcome["origins"] == {
        "architecture": 0, "rework": 0, "task_text": 2, "task_names": 0,
    }  # fmt: skip
    assert (outcome["seeds_matched"], outcome["seeds_unmatched"]) == (1, 1)


def test_each_reason_the_worker_gives_reaches_the_measure(
    bound, sqlite_session, monkeypatch
):
    requester, _engine = bound
    company, item = _task(sqlite_session, "Polish", "Nothing named here.")

    def reason():
        measure = _developer_prompt(company.id, item)[2]
        return measure["section_outcomes"]["related_code"]["reason"]

    assert reason() == "no_seeds"
    with monkeypatch.context() as patch:
        patch.setattr(settings, "DEVELOPER_TOOLS_ENABLED", False)
        assert reason() == "role_without_workspace_tools"
    developer_tools.unbind()
    assert reason() == "no_daemon_connection"
    monkeypatch.setattr(settings, "CODE_GRAPH_MAX_CHARS", 0)
    assert reason() == "disabled"
    assert not [c for c in requester.calls if c[0] == code_graph.SUBJECT]


def test_unreadable_seeds_are_named(bound, sqlite_session, monkeypatch):
    company, item = _task(sqlite_session, "T", "d")

    def broken(*_a):
        raise RuntimeError("database gone")

    monkeypatch.setattr(related, "seeds_by_origin", broken)
    text, outcome = related.related_code(
        {"id": item.id}, {"role": "Developer"}, company.id, engine=bound[1]
    )
    assert (text, outcome) == ("", {"status": "omitted", "reason": "seeds_unreadable"})
    assert related.related_code({"id": None}, {}, company.id, engine=bound[1]) == (
        "",
        None,
    )


def test_fit_keeps_an_outcome_whatever_the_budget_did():
    Section = prompt_budget.Section
    why = {"status": "included", "reason": None}
    sections = [
        Section("task", "the task " * 10),
        Section("related_code", "x" * 400, 3, outcome=why),
        Section("memory", "", 5, outcome={"status": "omitted", "reason": "r"}),
    ]
    _text, measure = prompt_budget.fit(sections, budget=40)
    assert measure["cut"] == ["related_code"]
    assert measure["section_outcomes"] == {
        "related_code": why,
        "memory": {"status": "omitted", "reason": "r"},
    }
    _text, off = prompt_budget.fit(sections, off=frozenset({"related_code"}))
    assert off["off_dropped"] == ["related_code"] and off["section_outcomes"]
    assert "section_outcomes" not in prompt_budget.fit([Section("task", "t")])[1]


def test_the_cost_views_count_why_the_section_was_left_out():
    def measure(outcome):
        return {
            "tokens": 1,
            "sections": [],
            "section_outcomes": {"related_code": outcome},
        }

    weight = prompt_weight.summarize(
        [
            measure({"status": "included", "reason": None}),
            measure({"status": "omitted", "reason": "no_seeds"}),
            measure({"status": "omitted", "reason": "no_seeds"}),
            measure({"status": "omitted", "reason": "daemon_timeout"}),
            {"tokens": 1, "sections": []},  # a run from before the outcomes
            {"tokens": 1, "sections": [], "section_outcomes": "x"},
        ]
    )
    assert weight["calls"] == 6
    assert weight["outcomes"] == {
        "related_code": {
            "included": 1,
            "omitted": {"no_seeds": 2, "daemon_timeout": 1},
        }
    }
    assert prompt_weight.summarize([])["outcomes"] == {}


def test_the_cost_views_count_the_project_instructions_included():
    """The project instructions record ``{"included": true}``, not a status:
    a prompt that carried them is counted in, never left out as "unknown"."""
    weight = prompt_weight.summarize(
        [
            {
                "tokens": 1,
                "sections": [],
                "section_outcomes": {"project_instructions": outcome},
            }
            for outcome in (
                {"included": True, "files": []},
                {"included": False, "reason": "no_instruction_files"},
                {"included": False},
            )
        ]
    )
    assert weight["outcomes"] == {
        "project_instructions": {
            "included": 1,
            "omitted": {"no_instruction_files": 1, "unknown": 1},
        }
    }


# --- the recent runs from the stored edges (sixth slice) -----------------------


def _delivery(session, company_id, item, verdict, writes):
    run = AgentRun(
        company_id=company_id, external_ref=f"task-{item.id}",
        version=len(session.exec(select(AgentRun)).all()) + 1,
        producer=TASK_WORKER_PRODUCER, artifact_digest="0" * 64, artifact_size=0,
        subject={"backlog_item_id": item.id, "title": f"old {item.title}"},
    )  # fmt: skip
    session.add(run)
    session.commit()
    session.refresh(run)
    written = [{"path": p, "status": "written", "sha256": h} for p, h in writes]
    session.add(
        Verification(
            company_id=company_id, agent_run_id=run.id, verdict=verdict,
            evidence={"workspace_writes": written},
        )
    )  # fmt: skip
    session.commit()
    return run


def test_the_recent_runs_come_from_the_stored_edges(sqlite_session, monkeypatch):
    monkeypatch.setattr(settings, "CODE_GRAPH_STORE", "postgres")
    company, item = _task(sqlite_session, "Store", "")
    engine = sqlite_session.get_bind()
    _delivery(sqlite_session, company.id, item, "refuted", [("pkg/a.py", "1" * 64)])
    _delivery(
        sqlite_session, company.id, item, "unverifiable", [("pkg/b.py", "2" * 64)]
    )
    last = _delivery(
        sqlite_session, company.id, item, "verified",
        [("pkg/a.py", "3" * 64), ("pkg/c.py", "4" * 64)],
    )  # fmt: skip
    store = code_graph_store.SqlStore(engine)
    code_graph_edges.record_edges(store, engine, company.id, "/proj", None)
    reply = {
        "files": [
            {"path": "pkg/a.py", "sha256": "3" * 64},  # as the last run left it
            {"path": "pkg/b.py", "sha256": "9" * 64},  # changed since
        ]
    }
    runs, note, found = code_graph_runs.recent(reply, company.id, engine, "/proj", 2)
    assert found == {"source": "stored", "found": 3}
    assert "edges stored at the last sync" in note
    assert [(r["run_id"], r["title"], r["verdict"], r["written"]) for r in runs] == [
        (last.id, "Store", "verified", ["pkg/a.py"]),  # c.py is not in the section
        (last.id - 1, "Store", "neither verified nor refuted",
         ["pkg/b.py (changed since)"]),
    ]  # fmt: skip
    # The section's note says where they were read; the outcome keeps the count.
    text = code_graph.render(
        {"files": [{"path": "pkg/a.py", "seed": True}]}, runs, 4000, "", note
    )
    assert code_graph._RUNS_NOTE + note + "\n" in text
    # Nothing stored for the folder: the scan of the records, and it says so.
    runs, note, found = code_graph_runs.recent(reply, company.id, engine, "/x", 5)
    assert found == {"source": "records", "found": 3}
    assert note == " Read from the latest runs' records now."
    assert [r["verdict"] for r in runs] == ["verified", "unverifiable", "refuted"]
    # Off: the scan, with the note as it was.
    monkeypatch.setattr(settings, "CODE_GRAPH_TASK_EDGES", False)
    off, note, found = code_graph_runs.recent(reply, company.id, engine, "/proj", 5)
    assert (note, found) == ("", None) and off == runs


# --- the names a task mentions (seventh slice) ---------------------------------


class _NamesStore:
    """The two reads ``code_graph_names`` makes of a stored graph."""

    def __init__(self, files, defines):
        self.files, self.defines = files, defines

    def known(self, company_id, root):
        return {path: "0" * 64 for path in self.files}

    def definers(self, company_id, root, names):
        return [
            (p, n) for p, names_ in self.defines.items() for n in names_ if n in names
        ]


def test_the_names_a_task_mentions_are_read_from_its_text():
    text = (
        "Fix `Store.get_item()` and `pkg/db.py`; the `x` var, `store.py` too.\n"
        "Rename connect_database in PromptWeight, not Python or the_end. GitHub"
    )
    assert code_graph_names.task_names(text) == [
        "get_item", "connect_database", "PromptWeight", "the_end", "GitHub",
    ]  # fmt: skip
    assert code_graph_names.bare_files(["pkg/db.py", "store.py", "README"]) == [
        "store.py"
    ]


def test_each_name_gives_the_one_file_that_defines_it_or_nothing():
    store = _NamesStore(
        ["pkg/db.py", "pkg/store.py", "web/store.py", "pkg/api.py"],
        {"pkg/db.py": ["connect_database", "run"], "pkg/api.py": ["run"]},
    )
    seeds, found = code_graph_names.seeds(
        store, 1, "/proj", "Use connect_database, not run_all; `run`.",
        ["api.py", "store.py", "gone.py"],
    )  # fmt: skip
    assert seeds == ["pkg/db.py", "pkg/api.py"]
    assert found == {
        "names": 3, "files": 3, "resolved": 2, "ambiguous": 2, "unknown": 2,
        "stored": True,
    }  # fmt: skip
    # No store, no folder, nothing stored, nothing named, or a store that fails.
    assert code_graph_names.seeds(None, 1, "/p", "run_all", [])[0] == []
    assert code_graph_names.seeds(store, 1, None, "run_all", [])[0] == []
    empty = _NamesStore([], {})
    assert code_graph_names.seeds(empty, 1, "/p", "run_all", [])[1]["stored"] is False
    assert code_graph_names.seeds(store, 1, "/p", "nothing here", []) == (
        [], {"names": 0, "files": 0, "stored": False},
    )  # fmt: skip

    class Broken(_NamesStore):
        def known(self, company_id, root):
            raise RuntimeError("store gone")

    assert code_graph_names.seeds(Broken([], {}), 1, "/p", "run_all", []) == (
        [], {"names": 1, "files": 0, "error": True},
    )  # fmt: skip


def test_a_name_the_task_mentions_seeds_its_related_code(
    bound, sqlite_session, monkeypatch
):
    requester, engine = bound
    company, item = _task(sqlite_session, "Faster", "Make connect_database pool.")
    store = _NamesStore(["pkg/db.py"], {"pkg/db.py": ["connect_database"]})
    monkeypatch.setattr(code_graph_store, "store_for", lambda engine: store)
    monkeypatch.setattr(code_graph, "persist_soon", lambda *a, **k: None)
    text, outcome = related.related_code(
        {"id": item.id}, {"role": "Developer"}, company.id, engine=engine
    )
    asked = [c[1] for c in requester.calls if c[0] == code_graph.SUBJECT]
    assert asked[-1]["seeds"] == ["pkg/db.py"]
    assert "### Starting files\n- pkg/db.py" in text
    assert outcome["origins"]["task_names"] == 1
    assert outcome["names"]["resolved"] == 1
    # Off: the name gives no seed, and the task has none.
    monkeypatch.setattr(settings, "CODE_GRAPH_TASK_NAMES", False)
    _text, off = related.related_code(
        {"id": item.id}, {"role": "Developer"}, company.id, engine=engine
    )
    assert off["reason"] == "no_seeds" and "task_names" not in off["origins"]
    # While a sync of the folder is part way through, no name is resolved.
    key = (company.id, "/proj")
    assert code_graph.name_seeds(engine, *key, "connect_database", [])[0] == [
        "pkg/db.py"
    ]
    monkeypatch.setitem(code_graph._SYNCS, key, {"partial": True})
    assert code_graph.name_seeds(engine, *key, "connect_database", []) == (
        [], {"stored": False, "sync_running": True},
    )  # fmt: skip
