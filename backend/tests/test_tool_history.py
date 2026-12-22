"""Compressed history in the tool loop (issue #359, A.5): results older than
the last ``TOOL_HISTORY_KEEP_ROUNDS`` rounds reach the model as one line
each (``services/tool_history.py``), while the observations on the evidence
stay whole.

The daemon's read functions run for real against ``tmp_path``; the model is
a fake that records every request.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import workspace_read  # the daemon's module, on sys.path via conftest
from config import settings
from services.tools import (
    developer_tools,
    mcp_tools,
    repeat_guard,
    result_spill,
    tool_history,
)

_DAEMON_PATH = Path(__file__).resolve().parents[2] / "vscode-daemon" / "daemon.py"


def _load_daemon():
    spec = importlib.util.spec_from_file_location("fabrique_daemon_hist", _DAEMON_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _every_round(monkeypatch):
    """These tests pin what a compaction does; a watermark of 0 compacts every
    round. When it happens (issue #933) is in ``test_tool_observability.py``."""
    monkeypatch.setattr(settings, "TOOL_HISTORY_COMPACT_AT_CHARS", 0)


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    for n in range(1, 6):
        (root / "src" / f"m{n}.py").write_text(
            "".join(f"value_{n}_{i} = {i}\n" for i in range(150))
        )
    return root


class _Requester:
    def __init__(self, daemon):
        self.daemon = daemon

    def __call__(self, subject, payload, timeout):
        root, resolve = payload["workspace_root"], self.daemon._resolve_target_path
        if subject == "workspace.read":
            return workspace_read.read_file(
                root,
                payload.get("path"),
                payload.get("start_line"),
                resolve,
                payload.get("lines"),
            )
        if subject == "workspace.search":
            return workspace_read.search(
                root, payload.get("pattern"), payload.get("path"), resolve
            )
        raise AssertionError(subject)


class _Model:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def chat(self, messages, model, role, bu_id=None, tools=None, tool_choice=None):
        self.requests.append({"messages": list(messages), "tools": tools})
        return self.answers.pop(0)


def _calls(*calls):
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


def _call(n, name, **arguments):
    return {
        "id": f"c{n}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _final(text="Done."):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _tool_messages(request):
    return [m for m in request["messages"] if m.get("role") == "tool"]


def test_old_results_go_to_the_model_as_one_line_and_the_evidence_stays_whole(
    project, monkeypatch
):
    monkeypatch.setattr(settings, "TOOL_HISTORY_KEEP_ROUNDS", 2)
    # A budget nothing fits: old reads are summarized too.
    monkeypatch.setattr(settings, "TOOL_HISTORY_MAX_CHARS", 1)
    box = developer_tools.WorkspaceToolbox(_Requester(_load_daemon()), str(project))
    model = _Model(
        [
            _calls(_call(1, "workspace__read", path="src/m1.py")),
            _calls(_call(2, "workspace__search", pattern="value_2_77 ")),
            _calls(_call(3, "workspace__read", path="src/m3.py")),
            _calls(_call(4, "workspace__read", path="src/m4.py")),
            _final(),
        ]
    )
    result, observations = mcp_tools.chat_with_tools(
        model, [{"role": "user", "content": "go"}], "m", "Developer", box
    )
    assert result["choices"][0]["message"]["content"] == "Done."
    # Round 3 sees rounds 1 and 2 whole; round 4 sees round 1 summarized.
    assert all(
        not m["content"].startswith(tool_history.PREFIX)
        for m in _tool_messages(model.requests[2])
    )
    round4 = _tool_messages(model.requests[3])
    first = observations[0]
    assert round4[0]["content"] == (
        tool_history.PREFIX
        + f"read src/m1.py lines 1–150 of 150 (sha256 {first['sha256'][:12]}…); "
        "workspace__read path=src/m1.py start_line=1 lines=150 shows it again"
    )
    assert "src/m2.py:78: value_2_77 = 77" in round4[1]["content"]
    # The final request: round 2 is old too, but its result is shorter than
    # its line would be, so it stays; the last two rounds are whole.
    final = _tool_messages(model.requests[4])
    assert final[0]["content"] == round4[0]["content"]
    assert final[1]["content"] == "src/m2.py:78: value_2_77 = 77"
    assert "value_3_0" in final[2]["content"] and "value_4_0" in final[3]["content"]
    # The calls themselves (the assistant messages) are never changed.
    assistants = [
        m for m in model.requests[4]["messages"] if m.get("role") == "assistant"
    ]
    assert [m["tool_calls"][0]["id"] for m in assistants] == ["c1", "c2", "c3", "c4"]
    # The evidence keeps every observation as the call made it.
    assert [o["tool"] for o in observations] == ["read", "search", "read", "read"]
    assert observations[0]["result_chars"] > len(round4[0]["content"])
    assert observations[0]["sha256"] and observations[0]["last_line"] == 150


def test_with_zero_every_result_stays_whole_and_the_exhausted_loop_compresses_too(
    project, monkeypatch
):
    box = developer_tools.WorkspaceToolbox(_Requester(_load_daemon()), str(project))
    box.max_rounds = 3
    answers = [
        _calls(_call(n, "workspace__read", path=f"src/m{n}.py")) for n in (1, 2, 3)
    ] + [_final()]
    monkeypatch.setattr(settings, "TOOL_HISTORY_KEEP_ROUNDS", 0)
    model = _Model(list(answers))
    mcp_tools.chat_with_tools(
        model, [{"role": "user", "content": "go"}], "m", "QA", box
    )
    assert all(
        not m["content"].startswith(tool_history.PREFIX)
        for m in _tool_messages(model.requests[-1])
    )
    monkeypatch.setattr(settings, "TOOL_HISTORY_KEEP_ROUNDS", 1)
    monkeypatch.setattr(settings, "TOOL_HISTORY_MAX_CHARS", 1)
    model = _Model(list(answers))
    mcp_tools.chat_with_tools(
        model, [{"role": "user", "content": "go"}], "m", "QA", box
    )
    last = model.requests[-1]
    assert last["tools"] == model.requests[0]["tools"]  # The prefix kept (#938).
    assert last["messages"][-1]["content"] == mcp_tools.ROUNDS_EXHAUSTED_NOTE
    summarized = [
        m["content"].startswith(tool_history.PREFIX) for m in _tool_messages(last)
    ]
    assert summarized == [True, True, False]


def test_each_kind_of_call_has_its_line():
    line = tool_history.summary_line
    assert (
        line(
            {
                "server": "workspace",
                "tool": "edit",
                "path": "a.py",
                "sha256_before": "a" * 64,
                "sha256_after": "b" * 64,
                "lint": {"ran": True, "exit_code": 1},
            }
        )
        == "edited a.py (sha256 aaaaaaaaaaaa…) → bbbbbbbbbbbb…; lint exited 1"
    )
    assert (
        line(
            {
                "server": "workspace",
                "tool": "run_tests",
                "command": "pytest -q",
                "exit_code": 0,
            }
        )
        == "ran `pytest -q`: exit 0"
    )
    assert (
        line(
            {
                "server": "workspace",
                "tool": "find_file",
                "arguments": {"pattern": "*.py"},
                "match_count": 4,
            }
        )
        == "looked for files '*.py': 4 found"
    )
    assert line({"server": "workspace", "tool": "list", "arguments": {}}) == "listed ."
    assert (
        line(
            {
                "server": "research",
                "tool": "fetch",
                "url": "https://docs.python.org/3/",
                "status": 200,
                "sha256": "c" * 64,
            }
        )
        == "research.fetch https://docs.python.org/3/: status 200 (sha256 cccccccccccc…)"
    )
    assert (
        line(
            {
                "server": "github",
                "tool": "get_issue",
                "arguments": {"n": 1},
                "result_chars": 900,
                "result_sha256": "d" * 64,
            }
        )
        == "github.get_issue({'n': 1}): 900 characters (sha256 dddddddddddd…)"
    )
    assert (
        line(
            {
                "server": "workspace",
                "tool": "read",
                "is_error": True,
                "reason": "unknown tool",
            }
        )
        == "workspace.read returned an error: unknown tool"
    )
    # A result already shorter than its line is left as it was.
    history = [{"role": "tool", "content": "ok"}]
    assert (
        tool_history.compress(history, [(0, 1, {"server": "x", "tool": "y"})], 5, 1)
        == 0
    )
    assert history[0]["content"] == "ok"


def test_a_compressed_history_keeps_each_tool_call_s_extra_content(
    project, monkeypatch
):
    """The proxy carries Gemini's thought signature inside each tool call
    (``extra_content.google.thought_signature``); a replayed call without it
    is refused, so compression never touches the assistant messages."""
    monkeypatch.setattr(settings, "TOOL_HISTORY_KEEP_ROUNDS", 1)
    monkeypatch.setattr(settings, "TOOL_HISTORY_MAX_CHARS", 1)
    box = developer_tools.WorkspaceToolbox(_Requester(_load_daemon()), str(project))
    signed = []
    answers = []
    for n in (1, 2, 3):
        call = _call(n, "workspace__read", path=f"src/m{n}.py")
        call["extra_content"] = {"google": {"thought_signature": f"sig-{n}=="}}
        answer = _calls(call)
        signed.append(json.loads(json.dumps(answer["choices"][0]["message"])))
        answers.append(answer)
    model = _Model(answers + [_final()])
    mcp_tools.chat_with_tools(
        model, [{"role": "user", "content": "go"}], "m", "Developer", box
    )
    last = model.requests[-1]["messages"]
    assert [
        m["content"].startswith(tool_history.PREFIX)
        for m in _tool_messages(model.requests[-1])
    ] == [True, True, False]
    assistants = [m for m in last if m.get("role") == "assistant"]
    assert assistants == signed
    assert assistants[0]["tool_calls"][0]["extra_content"] == {
        "google": {"thought_signature": "sig-1=="}
    }


def test_old_reads_stay_whole_within_the_budget_and_other_results_go_first(
    project, monkeypatch
):
    """Issue #766: 16% of 1063 reads re-read the very window the history had
    summarized. A read that is still the latest view of its lines stays whole
    while every result fits ``TOOL_HISTORY_MAX_CHARS``; a search does not."""
    monkeypatch.setattr(settings, "TOOL_HISTORY_KEEP_ROUNDS", 1)
    box = developer_tools.WorkspaceToolbox(_Requester(_load_daemon()), str(project))
    answers = [
        _calls(_call(1, "workspace__read", path="src/m1.py")),
        _calls(_call(2, "workspace__search", pattern="value_2_")),
        _calls(_call(3, "workspace__read", path="src/m3.py")),
        _final(),
    ]
    model = _Model(list(answers))
    mcp_tools.chat_with_tools(
        model, [{"role": "user", "content": "go"}], "m", "Developer", box
    )
    final = _tool_messages(model.requests[-1])
    assert "value_1_149 = 149" in final[0]["content"]
    assert final[1]["content"].startswith(tool_history.PREFIX + "searched 'value_2_'")
    assert "value_3_149 = 149" in final[2]["content"]
    # Past the budget the oldest read goes first, its line saying how to
    # read it again; the next one fits and stays whole.
    whole = sum(len(m["content"]) for m in final)
    monkeypatch.setattr(settings, "TOOL_HISTORY_MAX_CHARS", whole - 1)
    model = _Model(list(answers))
    mcp_tools.chat_with_tools(
        model, [{"role": "user", "content": "go"}], "m", "Developer", box
    )
    final = _tool_messages(model.requests[-1])
    assert final[0]["content"].startswith(tool_history.PREFIX + "read src/m1.py")
    assert final[0]["content"].endswith(
        "workspace__read path=src/m1.py start_line=1 lines=150 shows it again"
    )
    assert "value_3_149 = 149" in final[2]["content"]


def test_a_read_made_stale_or_repeated_by_a_later_call_is_summarized():
    def read(path, first, last):
        return {
            "server": "workspace",
            "tool": "read",
            "path": path,
            "first_line": first,
            "last_line": last,
            "lines": 300,
        }

    observations = [
        (1, read("a.py", 1, 100)),
        (1, read("b.py", 1, 50)),
        (1, read("c.py", 1, 80)),
        (1, read("d.py", 1, 80)),
        (2, {"server": "workspace", "tool": "edit", "path": "a.py"}),
        (2, {"server": "workspace", "tool": "edit", "path": "c.py", "is_error": True}),
        (2, read("b.py", 1, 200)),
        (2, read("d.py", 50, 200)),
        (2, {"server": "workspace", "tool": "move", "path": "e.py", "to_path": "d.py"}),
    ]
    history = [{"role": "tool", "content": "x" * 5000} for _ in observations]
    results = [(i, r, o) for i, (r, o) in enumerate(observations)]
    assert tool_history.compress(history, results, 4, 1, 10**9) > 0
    texts = [m["content"] for m in history]
    assert texts[0].endswith("shows it again (the file changed after this read)")
    assert texts[1].endswith("shows it again (a later read shows these lines)")
    # A failed edit changes nothing: c.py's read is still the latest view.
    assert texts[2] == "x" * 5000
    # d.py lines 50–200 do not cover 1–80, but the move into d.py does.
    assert texts[3].endswith("(the file changed after this read)")
    assert texts[6] == "x" * 5000
    assert texts[4].startswith(tool_history.PREFIX + "edited a.py")


# -- long results kept whole and repeated calls (issue #897) ----------------


def test_retain_keeps_a_head_and_a_tail_within_the_budget():
    text = "HEAD" + "m" * 1000 + "TAIL"
    head, tail, omitted = result_spill.retain(text, 101)
    assert head.startswith("HEAD") and tail.endswith("TAIL")
    assert (len(head), len(tail)) == (51, 50)
    assert omitted == len(text) - 101
    assert result_spill.retain("short", 10) == ("short", "", 0)


def test_fit_shows_head_tail_and_a_handle_and_keeps_the_whole_text():
    text = "first line\n" + "x" * 5000 + "\nFAILED test_z - AssertionError"
    observation = {}
    with result_spill.run_scope():
        shown = result_spill.fit(text, 600, observation)
        spill = observation["spill"]
        assert len(shown) <= 600 and observation["truncated"] is True
        assert shown.startswith("first line") and "[...]" in shown
        assert "FAILED test_z - AssertionError" in shown
        assert spill["handle"] in shown and spill["chars"] == len(text)
        read = {
            "function": {
                "name": "results__read",
                "arguments": json.dumps(
                    {"handle": spill["handle"], "offset": 11, "length": 100}
                ),
            }
        }
        obs, reply = result_spill.read_call(read, 2, 600)
        assert reply.splitlines()[1] == "x" * 100 and not obs["is_error"]
        assert obs["spill_read"]["sha256"] == spill["sha256"]
        assert obs["read_only"] is True and "characters follow" in reply
        whole, more = "", 0  # Paging through returns the exact text.
        while more < len(text):
            read["function"]["arguments"] = json.dumps(
                {"handle": spill["handle"], "offset": more}
            )
            obs, reply = result_spill.read_call(read, 3, 600)
            assert len(reply) <= 600
            whole += (
                reply.split("\n", 1)[1].split("\n[", 1)[0]
                if obs["spill_read"]["end"] < len(text)
                else reply.split("\n", 1)[1]
            )
            more = obs["spill_read"]["end"]
        assert whole == text
    # The loop is over: the text is gone, and another loop cannot read it.
    with result_spill.run_scope():
        obs, reply = result_spill.read_call(read, 1, 600)
    assert obs["is_error"] and reply.startswith("Error: no kept result")
    assert len(result_spill.STORE) == 0


def test_without_a_loop_or_a_store_the_cut_is_head_only_as_before(monkeypatch):
    observation = {}
    assert result_spill.fit("y" * 900, 500, observation) == "y" * 500 + (
        "\n[result cut here]"
    )
    assert observation == {"truncated": True}
    monkeypatch.setattr(settings, "TOOL_RESULT_SPILL_MAX_CHARS", 100)
    with result_spill.run_scope():
        assert result_spill.fit("y" * 900, 500, observation).endswith(
            "[result cut here]"
        )
    assert "spill" not in observation


def test_a_fault_in_keeping_cuts_as_before_and_is_logged(monkeypatch, caplog):
    """An unexpected error while keeping a result (issue #901) still gives
    the head-only cut, and is logged with its traceback, not swallowed."""

    def broken(*_args, **_kwargs):
        raise RuntimeError("store fault")

    monkeypatch.setattr(result_spill.STORE, "put", broken)
    observation = {}
    with result_spill.run_scope(), caplog.at_level("ERROR"):
        shown = result_spill.fit("y" * 900, 500, observation)
    assert shown == "y" * 500 + "\n[result cut here]"
    assert "spill" not in observation
    record = next(r for r in caplog.records if "Keeping a tool result" in r.message)
    assert record.exc_info and "store fault" in str(record.exc_info[1])


def test_the_store_drops_the_oldest_past_its_bound(monkeypatch):
    monkeypatch.setattr(settings, "TOOL_RESULT_SPILL_MAX_CHARS", 3000)
    with result_spill.run_scope():
        first, second = {}, {}
        result_spill.fit("a" * 2000, 500, first)
        result_spill.fit("b" * 2000, 500, second)
        assert len(result_spill.STORE) == 1
        read = {
            "function": {
                "name": "results__read",
                "arguments": {"handle": first["spill"]["handle"]},
            }
        }
        assert result_spill.read_call(read, 1, 500)[0]["is_error"]


def test_a_summarized_result_names_its_handle():
    line = tool_history.summary_line(
        {
            "server": "tracker",
            "tool": "x",
            "result_chars": 9000,
            "spill": {"handle": "r1-abc"},
        }
    )
    assert "results__read handle=r1-abc" in line


def _repeat(name, **arguments):
    return {"function": {"name": name, "arguments": json.dumps(arguments)}}


def test_canonical_arguments_ignore_key_order_at_every_depth():
    a = repeat_guard.canonical({"b": 1, "a": {"y": [{"q": 1, "p": 2}], "x": 0}})
    b = repeat_guard.canonical({"a": {"x": 0, "y": [{"p": 2, "q": 1}]}, "b": 1})
    assert a == b == '{"a":{"x":0,"y":[{"p":2,"q":1}]},"b":1}'
    assert repeat_guard.preview("z" * 600).endswith("… (+100 more chars)")


def test_reminders_escalate_at_three_five_and_eight():
    guard = repeat_guard.RepeatGuard((3, 5, 8))
    texts = [
        guard.observe(_repeat("workspace__search", pattern="foo", path="."), False, n)[
            1
        ]
        for n in range(1, 10)
    ]
    assert [bool(t) for t in texts] == [0, 0, 1, 0, 1, 0, 0, 1, 0]
    assert texts[2] == repeat_guard.GENTLE_REMINDER
    assert "consecutive_calls: 5" in texts[4] and '"pattern":"foo"' in texts[4]
    record = guard.record()
    assert record["longest"]["count"] == 9
    assert [r["level"] for r in record["reminders"]] == [
        "gentle",
        "detailed",
        "detailed",
    ]


def test_other_arguments_and_successful_polls_end_the_run():
    guard = repeat_guard.RepeatGuard((3,))
    assert guard.observe(_repeat("t__a", x=1), False, 1)[0] == 1
    assert guard.observe(_repeat("t__a", x=1), False, 1)[0] == 2
    assert guard.observe(_repeat("t__a", x=2), False, 1)[0] == 1
    guard.observe(_repeat("t__a", x=2), False, 2)
    assert guard.observe(_repeat("jobs__wait", id=1), False, 2) == (0, "")
    assert guard.observe(_repeat("t__a", x=2), False, 2)[0] == 1
    assert repeat_guard.RepeatGuard(()).observe(_repeat("t__a"), False, 1) == (0, "")
    assert repeat_guard.thresholds("5, 3, 1, x, 3") == (3, 5)
    assert repeat_guard.RepeatGuard((3,)).record() is None


# --- recorded transcripts (issue #892) ---------------------------------------
_E2E = Path(__file__).resolve().parents[2] / "scripts" / "e2e"
SAMPLE = _E2E / "replay" / "deepseek_sample"


def _load_replay():
    spec = importlib.util.spec_from_file_location(
        "e2e_llm_replay_892", _E2E / "llm_replay.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclass looks the module up
    spec.loader.exec_module(module)
    return module


def test_a_recording_with_an_impossible_result_is_refused_at_load(tmp_path):
    """A refreshed fixture must not lock in a regression (DeepSeek Harness,
    postmortem 0002): an unknown-tool reply, or a call of a tool the turn
    did not offer, is refused when the recording loads."""
    replay = _load_replay()
    offered = ["tracker__boom", "tracker__search_issues"]
    for asked in ("tracker__missing", "", "it's"):
        assert replay.UNKNOWN_TOOL_REPLY.match(
            mcp_tools.unknown_tool_note(asked, offered)
        )
    lines = (SAMPLE / "Developer.jsonl").read_text().splitlines()
    second = json.loads(lines[1])
    tool = next(m for m in second["request"]["messages"] if m["role"] == "tool")
    tool["content"] = mcp_tools.unknown_tool_note("tracker__missing", offered)
    first = json.loads(lines[0])
    call = first["response"]["body"]["choices"][0]["message"]["tool_calls"][0]
    call["function"]["name"] = "tracker__delete_everything"
    for broken, name in ((second, "unknown-tool note"), (first, "did not offer")):
        folder = tmp_path / name.replace(" ", "_")
        folder.mkdir()
        rows = [json.loads(line) for line in lines]
        rows[broken["call"]] = broken
        (folder / "Developer.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows)
        )
        with pytest.raises(replay.ReplayError, match=name) as refused:
            replay.Replay.from_dir(folder)
        assert refused.value.code == "impossible_recording"
    # A dropped server prefix is what the loop resolves, so it stays allowed.
    call["function"]["name"] = "search_issues"
    assert replay.impossible(first) is None
