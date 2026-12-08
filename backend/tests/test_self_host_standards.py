"""The self-hosting harness imports La Fabrique's own company standards
(``scripts/self_host/own_standards.py``; issue #700, slice 7;
``docs/archive/design/COMPANY_STANDARDS.md`` §9, §11.4).

Through the real API (in-process test client) and the daemon's
``workspace.git.read_at`` behind a fake NATS over real git in ``tmp_path``.
Negative first: no file, no daemon and a Viewer's token import nothing, and
the harness never activates. Then a Manager's import gives a draft whose hash
the backend computed (matching the snapshot's, which is only compared), the
commands it would replace, and a second run that imports nothing; once a
second person, an Owner, activates it, the set in force replaces the
every-delivery commands and the platform's own migration has nothing left
to write.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
from pathlib import Path

import pytest
from models import CompanyStandardSet
from services.contracts import company_standards as cs
from services.contracts import company_standards_drafts as drafts
from sod_helpers import _person, auth_on  # noqa: F401 - an autouse fixture
from sqlmodel import select
from test_company_standards_import import _company, _Nats, _write, git

REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "self_host_standards_harness", REPO / "scripts" / "self_host" / "self_host.py"
)
self_host = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(self_host)
own_standards = self_host.own_standards

# The design's worked example (§9.1), the file the repository's own set grew from.
DESIGN_FILE = (
    REPO / "backend" / "tests" / "fixtures" / "company_standards" / "la_fabrique.toml"
)
EVERY_DELIVERY = [{"command": c} for c in self_host.EVERY_DELIVERY]


def _command(sid: str, command: str, guard: str) -> str:
    return f"""
[[standard]]
id = "{sid}"
title = "{sid}"
rule = "Runs on every delivery."
binds = ["Developer"]
kind = "command"
command = "{command}"
guards = ["{guard}"]
severity = "blocking"
owner = "Architect"
"""


# The three every-delivery commands as standards that replace them: blocking,
# on every delivery (no paths), as .fabrique/standards.toml writes them.
REPLACING = "format = 1\n" + "".join(
    _command(f"LF-CMD-{n}", c, c.split()[-1])
    for n, c in enumerate(self_host.EVERY_DELIVERY, start=1)
)


class _Nats2(_Nats):
    async def close(self):
        return None


class _Api:
    """The harness's ``Api`` over the test client, as one person."""

    def __init__(self, client, headers):
        self.client, self.headers = client, headers

    def call(self, method, path, body=None):
        response = self.client.request(method, path, json=body, headers=self.headers)
        if response.status_code >= 400:
            raise self_host.ApiError(method, path, response.status_code, response.text)
        return response.json()

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, body=None):
        return self.call("POST", path, body if body is not None else {})


def _repo(tmp_path, text: str | None) -> Path:
    root = tmp_path / f"la-fabrique-{len(list(tmp_path.iterdir()))}"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for name in (
        "scripts/check_architecture.py",
        "scripts/check_frontend_architecture.py",
        "scripts/check_file_sizes.py",
        "docs/architecture/contexts.json",
        "docs/architecture/frontend.json",
        "scripts/file_size_baseline.json",
        "scripts/test_file_size_baseline.json",
        "frontend/src/i18n/locales.test.ts",
        "frontend/src/i18n/coverage.test.ts",
        "frontend/src/i18n/en.json",
        "frontend/src/i18n/es.json",
        "backend/pyproject.toml",
        "CHANGELOG.md",
        "docs/TESTING.md",
    ):
        _write(root, name, b"{}\n")
    if text is not None:
        _write(root, cs.PATH, text.encode())
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "La Fabrique")
    return root


@pytest.fixture
def world(sqlite_session, test_client, monkeypatch, tmp_path):
    # Recorded once, so the app's client is restored after the test.
    monkeypatch.setattr(test_client.app.state, "nats_client", None, raising=False)

    def make(text: str | None = REPLACING, nats=True):
        root = _repo(tmp_path, text)
        company = _company(sqlite_session, root)
        company.stack_profile = {"every_delivery": EVERY_DELIVERY}
        company.delivery_sandbox = "container"
        sqlite_session.add(company)
        sqlite_session.commit()
        test_client.app.state.nats_client = _Nats2() if nats else None
        _, manager = _person(sqlite_session, company.id, "Manager")
        args = argparse.Namespace(
            checkout=str(root), snapshot=self_host.snapshot.Local(root, self_host._git)
        )
        return company, _Api(test_client, manager), args, {"company_id": company.id}

    return make


def _sets(session, company_id):
    return session.exec(
        select(CompanyStandardSet).where(CompanyStandardSet.company_id == company_id)
    ).all()


def test_no_file_no_daemon_and_a_viewer_import_nothing(
    sqlite_session, test_client, world
):
    company, api, args, state = world(text=None)
    report: dict = {}
    self_host.step_standards(api, args, state, report)
    assert report["standards"] == {"path": cs.PATH, "file": "missing"}

    company, api, args, state = world(nats=False)
    report = {}
    self_host.step_standards(api, args, state, report)
    assert "409" in report["standards"]["import_refused"]
    assert (
        report["standards"]["imported"] is True
        and _sets(sqlite_session, company.id) == []
    )

    _, viewer = _person(sqlite_session, company.id, "Viewer")
    with pytest.raises(self_host.ApiError) as refused:
        self_host.step_standards(_Api(test_client, viewer), args, state, {})
    assert refused.value.status == 403


def test_a_manager_imports_a_draft_that_replaces_the_every_delivery_commands(
    sqlite_session, test_client, world
):
    company, api, args, state = world()
    report: dict = {}
    self_host.step_standards(api, args, state, report)
    out = report["standards"]
    assert out["imported"] is True and out["status"] == "draft"
    assert out["awaiting_owner"] is True and out["activate_by"]
    [row] = _sets(sqlite_session, company.id)
    assert row.status == "draft" and row.origin == "import"  # never activated
    # The backend's hash is the record; the snapshot's is only compared with it.
    assert out["sha256"] == row.sha256 == hashlib.sha256(REPLACING.encode()).hexdigest()
    assert out["sha256_matches_snapshot"] is True
    assert out["source_commit"] == git(Path(args.checkout), "rev-parse", "main")
    assert (out["refusals"], out["fails_on_source"], out["ready"]) == ([], [], True)
    assert out["not_run"] == ["LF-CMD-1", "LF-CMD-2", "LF-CMD-3"]
    assert [e["replaced_by"] for e in out["every_delivery"]] == [
        "LF-CMD-1",
        "LF-CMD-2",
        "LF-CMD-3",
    ]
    assert {e["replaced_in_force_by"] for e in out["every_delivery"]} == {None}
    assert out["replaces_every_delivery"] is True and out["in_force_version"] is None
    assert state["standards_version"] == row.version

    # Run again: the same file is found, nothing imported twice.
    again: dict = {}
    self_host.step_standards(api, args, state, again)
    assert again["standards"]["imported"] is False
    assert again["standards"]["version"] == row.version
    assert len(_sets(sqlite_session, company.id)) == 1

    # A second person, an Owner, puts it in force (the harness cannot).
    _, owner = _person(sqlite_session, company.id, "Owner")
    url = f"/v1/companies/{company.id}/standards/versions/{row.version}/activate"
    assert test_client.post(url, headers=owner).status_code == 200
    after: dict = {}
    self_host.step_standards(api, args, state, after)
    out = after["standards"]
    assert (out["imported"], out["status"], out["awaiting_owner"]) == (
        False,
        "active",
        False,
    )
    assert out["in_force_version"] == row.version
    assert [e["replaced_in_force_by"] for e in out["every_delivery"]] == [
        "LF-CMD-1",
        "LF-CMD-2",
        "LF-CMD-3",
    ]
    # The platform's migration has nothing left to write.
    migrate = f"/v1/companies/{company.id}/standards/every_delivery/migrate"
    refused = test_client.post(migrate, headers=owner)
    assert refused.status_code == 409 and "left to migrate" in refused.text


def test_a_scoped_command_does_not_replace_an_every_delivery_command(world):
    """The design's worked example scoped LF-ARCH-1 and LF-ARCH-2 by paths:
    a delivery outside them would run neither, so they replace nothing
    (the loop's rule), and the repository's own file has no paths on them."""
    text = DESIGN_FILE.read_text(encoding="utf-8")
    _company_row, api, args, state = world(text=text)
    report: dict = {}
    self_host.step_standards(api, args, state, report)
    out = report["standards"]
    assert out["refusals"] == [] and out["fails_on_source"] == []
    assert [e["replaced_by"] for e in out["every_delivery"]] == [
        None,
        None,
        "LF-SIZE-1",
    ]
    assert out["replaces_every_delivery"] is False


def test_the_harness_reads_the_loop_s_own_rule():
    standard = {
        "id": "X-RUN-1",
        "kind": "command",
        "command": "python3 scripts/check_file_sizes.py",
        "severity": "blocking",
    }
    entry = {"command": "python3 scripts/check_file_sizes.py"}
    assert (
        own_standards.drafts().replaces_every_delivery is drafts.replaces_every_delivery
    )
    assert own_standards.replacements([entry], [standard]) == ["X-RUN-1"]
    for weaker in ({"severity": "finding"}, {"paths": ["src/**"]}, {"folder": "web"}):
        assert own_standards.replacements([entry], [{**standard, **weaker}]) == [None]
    assert "standards" in self_host.STEPS
    assert self_host.STEPS.index("standards") == self_host.STEPS.index("company") + 1
