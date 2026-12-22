"""The company's project folder in Settings (issue #966).

``GET`` and ``PUT /v1/companies/{id}/project_folder`` against a daemon that
answers over a stand-in for NATS (``test_workspace_host``).
"""

import json

from models import AuditLog, BacklogItem, Sprint
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun
from models.company import Company, ProjectDiscovery
from services.release import project_folder
from sqlmodel import select
from test_workspace_host import (  # noqa: F401 - daemon is a fixture
    _DaemonNATS,
    _git_repo,
    _NoDaemonNATS,
    _with_nats,
    daemon,
)


def _folder_company(session, path=None, **fields):
    company = Company(company_name="Folder Corp", **fields)
    session.add(company)
    session.commit()
    if path:
        session.add(ProjectDiscovery(company_id=company.id, project_path=str(path)))
        session.commit()
    return company, f"/v1/companies/{company.id}/project_folder"


def _sprint_with_a_run(session, company, status):
    sprint = Sprint(company_id=company.id, sprint_name="S1", status=status)
    session.add(sprint)
    session.flush()
    item = BacklogItem(sprint_id=sprint.id, title="T", status="review")
    session.add(item)
    session.flush()
    session.add(
        AgentRun(
            company_id=company.id,
            producer=TASK_WORKER_PRODUCER,
            external_ref=f"task-{item.id}",
            artifact_digest="0" * 64,
            artifact_size=0,
        )
    )
    session.commit()
    return sprint


def test_the_folder_is_checked_recorded_and_audited(
    test_client,
    daemon,  # noqa: F811 - the fixture imported above
    sqlite_session,
    tmp_path,
):
    project = _git_repo(tmp_path / "shop", None)
    (project / "main.py").write_text("x = 1\n")
    _company, url = _folder_company(sqlite_session)
    client = _with_nats(test_client, _DaemonNATS(daemon))
    empty = client.get(f"{url}?check=true").json()
    assert (empty["path"], empty["check"]) == (None, None)
    gone = {"path": str(tmp_path / "gone")}
    assert client.put(url, json=gone).status_code == 422

    saved = client.put(url, json={"path": str(project)})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["changed"], body["git_workflow"]) == (True, True)
    assert body["path"] == str(project.resolve())
    assert body["check"]["project"]["is_dir"] is True
    assert "snapshot" not in body["check"]["project"]
    stored = sqlite_session.exec(select(ProjectDiscovery)).one()
    assert json.loads(stored.detected_stack)["language"] == "Python"
    assert client.put(url, json={"path": str(project)}).json()["changed"] is False
    [audit] = sqlite_session.exec(
        select(AuditLog).where(AuditLog.action == project_folder.CHANGED)
    ).all()
    assert audit.agent_id.startswith("human:")


def test_a_folder_nobody_can_check_is_not_recorded(test_client, sqlite_session):
    _company, url = _folder_company(sqlite_session, "/projects/old")
    client = _with_nats(test_client, _NoDaemonNATS())
    assert client.put(url, json={"path": "/projects/new"}).status_code == 503
    seen = client.get(f"{url}?check=true").json()
    assert (seen["path"], seen["check"]["state"]) == ("/projects/old", "unknown")


def test_running_work_holds_the_folder_and_open_work_asks(
    test_client,
    daemon,  # noqa: F811 - the fixture imported above
    sqlite_session,
    tmp_path,
):
    (tmp_path / "new").mkdir()
    company, url = _folder_company(
        sqlite_session,
        "/projects/old",
        git_workflow=True,
        git_base_branch="develop",
        dependency_installs={"host:.": {"package.json": "abc"}},
    )
    sprint = _sprint_with_a_run(sqlite_session, company, "active")
    client = _with_nats(test_client, _DaemonNATS(daemon))
    change = {"path": str(tmp_path / "new")}

    held = client.put(url, json=change | {"leave_open_work": True})
    assert held.status_code == 409
    assert held.json()["detail"]["code"] == "work_running"
    discover = {"company_id": company.id, "project_path": change["path"]}
    assert client.post("/v1/discover_team", json=discover).status_code == 409

    sprint.status = "paused"
    sqlite_session.add(sprint)
    sqlite_session.commit()
    asked = client.put(url, json=change)
    assert asked.status_code == 409
    assert asked.json()["detail"]["code"] == "open_work"
    assert [s["tasks"] for s in asked.json()["detail"]["sprints"]] == [1]

    assert client.put(url, json=change | {"leave_open_work": True}).status_code == 200
    sqlite_session.expire_all()
    company = sqlite_session.get(Company, company.id)
    # What was true of the old folder is forgotten with it.
    assert company.git_workflow is False
    assert company.git_base_branch is None
    assert company.dependency_installs is None
