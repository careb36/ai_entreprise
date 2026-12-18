"""MCP tools in a task: discovery, the bounded loop, the record and the risk.

The server is a real MCP server in this process (``mcp.server.mcpserver``),
reached through the same client code production uses; the model is a fake
proxy that answers with tool calls and then with content.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import worker_stages
from llm_proxy_client import LLMProxyClient
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from models.agent_run import AgentRun
from models.company import Company
from models.mcp import McpServer
from services.evidence import risk
from services.evidence.verification import check_risk_tier, check_tools_used
from services.loop.worker import execute as worker_execute
from services.loop.worker import record as worker_record
from services.tools import mcp_config, mcp_tools, tool_history

SECRET = "s3cret-token-value"


def _server() -> MCPServer:
    srv = MCPServer("tracker")

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    def search_issues(query: str, limit: int = 5) -> str:
        """Search the tracker."""
        return f"found {limit} issues for {query} (token {SECRET})"

    @srv.tool()
    def create_issue(title: str) -> str:
        """Open an issue."""
        return "x" * 10_000

    @srv.tool()
    def boom(x: str) -> str:
        raise RuntimeError("nope")

    return srv


@pytest.fixture()
def toolbox():
    box = mcp_tools.Toolbox(
        [
            {
                "name": "tracker",
                "transport": "inproc",
                "server": _server(),
                "env": {"TOKEN": SECRET},
            }
        ],
        result_max_chars=500,
    )
    yield box
    box.close()


class _Model:
    """A fake proxy: answers in order, remembering what it was asked."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def chat(self, messages, model, role, bu_id=None, tools=None):
        self.requests.append({"messages": list(messages), "tools": tools})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return answer


def _call(name, **arguments):
    return {
        "id": f"call_{name}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _answer_with_calls(*calls):
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": list(calls),
                }
            }
        ]
    }


def _answer(text):
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "served_model": "m",
    }


def test_the_toolbox_lists_the_server_s_tools_in_openai_shape(toolbox):
    schemas = toolbox.schemas()
    names = [s["function"]["name"] for s in schemas]
    assert names == ["tracker__boom", "tracker__create_issue", "tracker__search_issues"]
    search = next(
        s for s in schemas if s["function"]["name"] == "tracker__search_issues"
    )
    assert search["type"] == "function"
    assert search["function"]["description"] == "Search the tracker."
    assert search["function"]["parameters"]["required"] == ["query"]
    assert toolbox.tools["tracker__search_issues"]["read_only"] is True
    assert toolbox.tools["tracker__create_issue"]["read_only"] is False
    assert toolbox.unavailable == {}


def test_the_loop_runs_the_calls_records_them_and_returns_the_final_answer(toolbox):
    model = _Model(
        [
            _answer_with_calls(_call("tracker__search_issues", query="auth")),
            _answer("done"),
        ]
    )
    rounds = []
    result, observations = mcp_tools.chat_with_tools(
        model,
        [{"role": "user", "content": "do it"}],
        "m",
        "Developer",
        toolbox,
        on_round=lambda r, calls: rounds.append(len(calls)),
    )
    assert result["choices"][0]["message"]["content"] == "done"
    assert rounds == [1]
    assert len(observations) == 1
    obs = observations[0]
    assert (obs["server"], obs["tool"], obs["arguments"]) == (
        "tracker",
        "search_issues",
        {"query": "auth"},
    )
    assert obs["is_error"] is False and obs["read_only"] is True and obs["round"] == 1
    assert (
        obs["result_sha256"] and obs["result_chars"] > 0 and obs["truncated"] is False
    )
    # The first request carried the tools, the second the call and its masked result.
    assert model.requests[0]["tools"] and model.requests[1]["tools"]
    tool_message = model.requests[1]["messages"][-1]
    assert (
        tool_message["role"] == "tool"
        and tool_message["tool_call_id"] == "call_tracker__search_issues"
    )
    assert "found 5 issues for auth" in tool_message["content"]
    assert SECRET not in tool_message["content"] and "***" in tool_message["content"]
    assert (
        model.requests[1]["messages"][-2]["tool_calls"][0]["id"]
        == "call_tracker__search_issues"
    )


def test_a_long_result_is_cut_for_the_model_and_the_record_says_so(toolbox):
    model = _Model(
        [_answer_with_calls(_call("tracker__create_issue", title="t")), _answer("ok")]
    )
    _result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", toolbox
    )
    assert observations[0]["truncated"] is True
    assert observations[0]["result_chars"] == 10_000
    content = model.requests[1]["messages"][-1]["content"]
    result, note = content.split(tool_history.ROUND_NOTE)
    assert len(result) < 600 and result.endswith("[result cut here]")
    assert note.startswith("1 of ")


def test_the_last_result_of_each_round_says_where_the_budget_stands(toolbox):
    model = _Model(
        [
            _answer_with_calls(_call("tracker__create_issue", title="a")),
            _answer_with_calls(
                _call("tracker__create_issue", title="b"),
                _call("tracker__create_issue", title="c"),
            ),
            _answer("ok"),
        ]
    )
    mcp_tools.chat_with_tools(model, [], "m", "Developer", toolbox, max_rounds=3)
    tools = [m for m in model.requests[2]["messages"] if m.get("role") == "tool"]
    # One note per round, on its last result: round 2's first result has none.
    assert tool_history.ROUND_NOTE not in tools[1]["content"]
    assert tools[2]["content"].endswith(
        "[Tool round 2 of 3: 1 left. Read only what the answer still needs, "
        "then give the complete deliverable.]"
    )


def test_the_round_note_warns_as_the_budget_closes():
    assert "When you have what you need" in mcp_tools.round_note(1, 15)
    assert "2 left" in mcp_tools.round_note(13, 15)
    assert "this was the last one" in mcp_tools.round_note(15, 15)


def test_a_failing_tool_an_unknown_tool_and_bad_arguments_are_error_results(toolbox):
    model = _Model(
        [
            _answer_with_calls(
                _call("tracker__boom", x="1"),
                _call("tracker__missing"),
                {
                    "id": "c3",
                    "function": {
                        "name": "tracker__search_issues",
                        "arguments": "{not json",
                    },
                },
            ),
            _answer("ok"),
        ]
    )
    _result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", toolbox
    )
    assert [o["is_error"] for o in observations] == [True, True, True]
    assert observations[1]["reason"] == "unknown tool"
    assert observations[2]["reason"].startswith("malformed arguments")
    texts = [m["content"] for m in model.requests[1]["messages"] if m["role"] == "tool"]
    assert "Error executing tool boom" in texts[0]
    assert texts[1].startswith("Unknown tool")
    assert texts[2].startswith("Error: malformed arguments")


def test_the_rounds_are_capped_and_the_last_request_carries_no_tools(toolbox):
    model = _Model([_answer_with_calls(_call("tracker__search_issues", query="q"))])
    result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", toolbox, max_rounds=2
    )
    assert len(observations) == 2
    assert [r["tools"] is not None for r in model.requests] == [True, True, False]
    assert model.requests[-1]["messages"][-1] == {
        "role": "user",
        "content": mcp_tools.ROUNDS_EXHAUSTED_NOTE,
    }
    # The capped answer is whatever the model said last, tool calls included.
    assert mcp_tools.tool_calls_of(result)


def test_an_unreachable_server_is_named_and_the_task_goes_on_without_tools():
    box = mcp_tools.Toolbox(
        [
            {
                "name": "gone",
                "transport": "stdio",
                "command": "/nonexistent/mcp-server",
                "args": [],
            }
        ],
        connect_timeout=5,
    )
    try:
        assert box.schemas() == []
        assert list(box.unavailable) == ["gone"]
        model = _Model([_answer("plain")])
        result, observations = mcp_tools.chat_with_tools(
            model, [{"role": "user", "content": "x"}], "m", "Dev", box
        )
        assert result["choices"][0]["message"]["content"] == "plain"
        assert observations == [] and model.requests[0]["tools"] is None
    finally:
        box.close()


def test_without_a_toolbox_the_call_is_the_plain_one(monkeypatch):
    class _Plain:
        def chat(self, messages, model, role, bu_id=None):
            return _answer("plain")

    result, observations = mcp_tools.chat_with_tools(_Plain(), [], "m", "Dev", None)
    assert result["choices"][0]["message"]["content"] == "plain" and observations == []


def test_summary_counts_calls_per_tool_and_errors():
    calls = [
        {"server": "t", "tool": "a", "is_error": False},
        {"server": "t", "tool": "a", "is_error": True},
        {"server": "u", "tool": "b", "is_error": False},
    ]
    assert (
        mcp_tools.summarize(calls)
        == "3 MCP tool call(s): t.a ×2, u.b; 1 returned an error"
    )
    assert mcp_tools.summarize([]) == "no MCP tool calls"


def test_the_verifier_records_the_calls_and_a_writing_tool_raises_the_tier():
    run = AgentRun(
        company_id=1,
        external_ref="x",
        producer="p",
        artifact_digest="d",
        artifact_size=1,
        claims={"files": ["src/a.py"]},
    )
    calls = [
        {"server": "t", "tool": "search", "is_error": False, "read_only": True},
        {"server": "t", "tool": "create", "is_error": False, "read_only": False},
        {"server": "t", "tool": "delete", "is_error": True, "read_only": False},
    ]
    used = check_tools_used({"tool_calls": calls})
    assert used["outcome"] == "pass" and used["calls"] == calls
    assert used["observation"].startswith("3 MCP tool call(s)")
    tier = check_risk_tier(run, {"tool_calls": calls})
    assert tier["outcome"] == "pass" and tier["tier"] == "medium"
    assert tier["reasons"] == ["MCP tools without a read-only annotation ran: t.create"]
    read_only = check_risk_tier(run, {"tool_calls": calls[:1]})
    assert read_only["tier"] == "low" and read_only["reasons"] == []
    high = risk.raise_for_tool_calls(
        {"tier": "high", "reasons": ["authentication: app/auth.py"]}, calls
    )
    assert high["tier"] == "high" and len(high["reasons"]) == 2


def test_the_loader_takes_the_company_s_enabled_servers_for_the_role(
    sqlite_session, monkeypatch
):
    from egress_fakes import FakeResolver
    from services.platform import egress

    monkeypatch.setattr(egress, "RESOLVER", FakeResolver())
    company = Company(company_name="MCP Co")
    sqlite_session.add(company)
    sqlite_session.commit()
    rows = mcp_config.upsert_servers(
        sqlite_session,
        company.id,
        mcp_config.parse_mcp_servers(
            {
                "mcpServers": {
                    "docs": {"url": "https://docs.example/mcp"},
                    "qa-only": {"url": "https://qa.example/mcp", "roles": ["QA"]},
                    "off": {"url": "https://off.example/mcp", "enabled": False},
                }
            }
        ),
        "manager@example.com",
    )
    assert [r.name for r in rows] == ["docs", "qa-only", "off"]
    for_dev = mcp_config.servers_for_role(sqlite_session, company.id, "Developer")
    assert [r.name for r in for_dev] == ["docs"]
    for_qa = mcp_config.servers_for_role(sqlite_session, company.id, "qa")
    assert [r.name for r in for_qa] == ["docs", "qa-only"]
    box = mcp_tools.Toolbox.load(
        company.id, "Developer", engine=sqlite_session.get_bind()
    )
    assert box is not None and list(box.specs) == ["docs"]
    assert (
        mcp_tools.Toolbox.load(
            company.id + 999, "Developer", engine=sqlite_session.get_bind()
        )
        is None
    )
    assert mcp_tools.Toolbox.load(None, "Developer") is None
    assert isinstance(rows[0], McpServer)


def test_the_worker_records_the_calls_as_evidence_beside_the_claims(
    monkeypatch, sqlite_session
):
    """``_execute_task`` keeps the observations on the agent, and the run's
    verification carries them as ``tools_used`` apart from the claims."""
    box = mcp_tools.Toolbox(
        [{"name": "tracker", "transport": "inproc", "server": _server()}]
    )
    monkeypatch.setattr(
        mcp_tools.Toolbox, "load", classmethod(lambda cls, *a, **k: box)
    )
    model = _Model(
        [
            _answer_with_calls(_call("tracker__search_issues", query="login")),
            _answer("```python path=src/login.py\nprint('hi')\n```\nDone."),
        ]
    )
    monkeypatch.setattr(worker_execute, "LLMProxyClient", lambda base_url=None: model)
    agent = {"role": "Developer", "model": "m"}
    content = worker_execute._execute_task(
        {"id": 7, "title": "Login", "description": "x"}, agent, "S1"
    )
    assert "Done." in content
    assert agent["tool_calls"][0]["tool"] == "search_issues"
    assert (
        model.requests[0]["tools"]
        and "Login" in model.requests[0]["messages"][1]["content"]
    )

    company = Company(company_name="Evidence Co")
    sqlite_session.add(company)
    sqlite_session.commit()
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    recorded = worker_record._record_task_run(
        {"id": 7, "title": "Login"},
        agent,
        {"id": 1, "company_id": company.id},
        content,
        [{"path": "src/login.py", "content": "print('hi')\n"}],
        None,
    )
    assert recorded is not None
    verification = worker_record._latest_task_verification(company.id, 7)
    names = [c["name"] for c in verification.checks]
    assert "tools_used" in names
    used = next(c for c in verification.checks if c["name"] == "tools_used")
    assert (
        used["calls"][0]["tool"] == "search_issues"
        and used["calls"][0]["read_only"] is True
    )
    assert verification.evidence["tool_calls"] == agent["tool_calls"]
    run = sqlite_session.get(AgentRun, recorded[0])
    assert "tool_calls" not in (run.claims or {})


# --- replayed transcripts (issue #892) ---------------------------------------
# The e2e fake model serves the committed sample (scripts/e2e/replay/,
# recorded through the real proxy from DeepSeek's documented answer shapes)
# by role and call order; the real client and the real loop run against it.

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "scripts" / "e2e" / "replay" / "deepseek_sample"


@pytest.fixture()
def replayed(tmp_path):
    """Start the fake model in replay mode; yields ``start(override=None)``."""
    spec = importlib.util.spec_from_file_location(
        "e2e_fake_llm_892", REPO / "scripts" / "e2e" / "fake_llm.py"
    )
    fake = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fake)
    fake.VIOLATIONS_LOG = str(tmp_path / "violations.log")
    servers = []

    def start(override=None):
        fake.REPLAY = fake.llm_replay.Replay.from_dir(SAMPLE, override)
        server = ThreadingHTTPServer(("127.0.0.1", 0), fake.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        client = LLMProxyClient(base_url=f"http://127.0.0.1:{server.server_port}")
        client.max_retries = 0
        return fake, client

    yield start
    for server in servers:
        fake.REPLAY.release.set()
        server.shutdown()
        server.server_close()


def _violations(fake) -> str:
    path = Path(fake.VIOLATIONS_LOG)
    return path.read_text() if path.exists() else ""


def _sample_user(role: str) -> list[dict]:
    line = (SAMPLE / f"{role}.jsonl").read_text().splitlines()[0]
    return json.loads(line)["request"]["messages"]


def test_a_replayed_round_sends_deepseek_s_reasoning_back(toolbox, replayed):
    fake, client = replayed()
    result, observations = mcp_tools.chat_with_tools(
        client, _sample_user("Developer"), "deepseek-flash", "Developer", toolbox
    )
    assert result["choices"][0]["message"]["content"].startswith("Fix the first issue")
    assert [o["tool"] for o in observations] == ["search_issues"]
    first = fake.REPLAY.received[0][2]["messages"]
    second = fake.REPLAY.received[1][2]["messages"]
    assert len(first) == 1
    sent = next(m for m in second if m["role"] == "assistant")
    assert sent["reasoning_content"].startswith(
        "The task asks for the open login issue"
    )
    assert fake.REPLAY.remaining().get("Developer") is None
    assert _violations(fake) == ""


def test_a_request_that_drops_the_reasoning_is_refused_not_answered(toolbox, replayed):
    fake, client = replayed()
    user, tools = _sample_user("Developer"), toolbox.schemas()
    first = client.chat(user, "deepseek-flash", "Developer", tools=tools)
    assistant = dict(first["choices"][0]["message"])
    assistant.pop("reasoning_content")
    call = assistant["tool_calls"][0]["id"]
    tool = {"role": "tool", "tool_call_id": call, "content": "found"}
    answer = client.chat(
        [*user, assistant, tool], "deepseek-flash", "Developer", tools=tools
    )
    assert answer["status_code"] == 500
    assert answer["detail"]["error"] == "replay_mismatch"
    assert "assistant+tool_calls" in _violations(fake)
    answer = client.chat(_sample_user("Developer"), "deepseek-flash", "Nobody")
    assert answer["status_code"] == 500 and answer["detail"]["error"] == "unknown_role"


def test_replayed_tool_arguments_cut_at_the_length_limit_are_an_error_result(
    toolbox, replayed
):
    fake, client = replayed()
    result, observations = mcp_tools.chat_with_tools(
        client, _sample_user("Architect"), "deepseek-flash", "Architect", toolbox
    )
    assert observations[0]["is_error"] is True
    assert observations[0]["reason"].startswith("malformed arguments")
    tool = next(
        m for m in fake.REPLAY.received[1][2]["messages"] if m["role"] == "tool"
    )
    assert tool["content"].startswith("Error: malformed arguments")
    assert result["choices"][0]["message"]["content"].startswith("Search for")
    assert _violations(fake) == ""


def test_a_replayed_empty_answer_after_a_length_cut_is_a_named_error(replayed):
    _fake, client = replayed()
    answer = client.chat(_sample_user("PO"), "deepseek-flash", "PO")
    assert answer["ok"] is False and answer["status_code"] == 502
    assert answer["detail"]["reason"] == "empty_content_reasoning_exhausted"


def test_the_sidecar_injects_a_5xx_before_the_recorded_call_and_a_hang(
    replayed, tmp_path
):
    ready = tmp_path / "hanging"
    override = tmp_path / "replay.override.json"
    override.write_text(
        json.dumps(
            {
                "patches": [
                    {
                        "role": "Developer",
                        "at": 0,
                        "mode": "insert",
                        "entry": {"kind": "http_error", "status": 503},
                    },
                    {
                        "role": "PO",
                        "at": 0,
                        "entry": {
                            "kind": "hang",
                            "seconds": 30,
                            "ready_file": str(ready),
                        },
                    },
                ]
            }
        )
    )
    fake, client = replayed(override)
    failed = client.chat(_sample_user("Developer"), "deepseek-flash", "Developer")
    assert failed["status_code"] == 503
    retried = client.chat(
        _sample_user("Developer"),
        "deepseek-flash",
        "Developer",
        tools=[
            {"type": "function", "function": {"name": n}}
            for n in (
                "tracker__boom",
                "tracker__create_issue",
                "tracker__search_issues",
            )
        ],
    )
    assert retried["choices"][0]["message"]["tool_calls"]
    client.timeout = 1
    hung = client.chat(_sample_user("PO"), "deepseek-flash", "PO")
    assert hung["reason"] == "proxy_read_timeout" and ready.exists()
    assert fake.REPLAY.remaining() == {"Architect": 2, "Developer": 1, "SecOps": 1}
    with pytest.raises(fake.llm_replay.ReplayError, match="replay_unconsumed"):
        fake.REPLAY.assert_consumed()
