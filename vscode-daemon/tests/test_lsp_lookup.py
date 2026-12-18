"""Language-server lookups (issue #893): the wire, the settings, the process
and the reply, against a tiny fake server (``fake_lsp_server.py``)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

import abilities
import code_graph
import lsp_lookup
import lsp_server
import lsp_wire
import workspace_read

FAKE = Path(__file__).resolve().parent / "fake_lsp_server.py"
APP = "from util import greet\n\n\ndef main():\n    print(greet('World'))\n"
UTIL = "def greet(name):\n    return f'Hello, {name}'\n"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ("FABRIQUE_LSP_SERVERS", "FABRIQUE_LSP_CONFINE", "FABRIQUE_SANDBOX_REQUIRED",
                 "FABRIQUE_COMMAND_DENY", "FABRIQUE_LSP_MAX_SERVERS", "FABRIQUE_LSP_REQUEST_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    yield
    lsp_server.stop_all()


def _project(tmp_path: Path, name: str = "project") -> Path:
    root = tmp_path / name
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text(APP)
    (root / "src" / "util.py").write_text(UTIL)
    return root


def _server(tmp_path: Path, monkeypatch, script: dict, exe: str = "pyright-langserver", where: Path | None = None) -> Path:
    """An executable named *exe* that runs the fake server with *script*; configured for Python."""
    folder = where or tmp_path / "bin"
    folder.mkdir(parents=True, exist_ok=True)
    script = {"log": str(tmp_path / "lsp.log"), **script}
    (tmp_path / "script.json").write_text(json.dumps(script))
    wrapper = folder / exe
    wrapper.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv = [{str(FAKE)!r}, {str(tmp_path / 'script.json')!r}]\n"
                       f"runpy.run_path({str(FAKE)!r}, run_name='__main__')\n")
    wrapper.chmod(0o755)
    monkeypatch.setenv("FABRIQUE_LSP_SERVERS", json.dumps({"python": str(wrapper)}))
    return wrapper


def _log(tmp_path: Path) -> list:
    return [json.loads(line) for line in (tmp_path / "lsp.log").read_text().splitlines()]


def _ask(root: Path, **lookup) -> dict:
    reply = code_graph.related(str(root), {"workspace_root": str(root), "seeds": [], "lookup": {"source": "lsp", **lookup}})
    return reply["lookup"]


def _location(path: str, line: int, start: int, end: int) -> dict:
    return {"uri": f"$ROOT/{path}", "range": {"start": {"line": line, "character": start}, "end": {"line": line, "character": end}}}


posix_only = pytest.mark.skipif(os.name == "nt", reason="the fake server is started through a shebang")


# The wire.

def test_frames_round_trip_across_chunks():
    framed = lsp_wire.encode({"id": 1, "result": "é"}) + lsp_wire.encode({"id": 2})
    decoder = lsp_wire.Decoder()
    out = []
    for index in range(len(framed)):
        out += decoder.push(framed[index:index + 1])
    assert out == [{"id": 1, "result": "é"}, {"id": 2}]


@pytest.mark.parametrize("chunk,code", [
    (b"Content-Length: 99999999\r\n\r\n", "message_too_large"),
    (b"Content-Length: x\r\n\r\n{}", "protocol_error"),
    (b"Content-Type: json\r\n\r\n{}", "protocol_error"),
    (b"Content-Length: 2\r\n\r\n{x", "protocol_error"),
    (b"x" * (lsp_wire.MAX_HEADER_BYTES + 1), "protocol_error"),
])
def test_a_broken_stream_is_refused(chunk, code):
    with pytest.raises(lsp_wire.LspError) as caught:
        lsp_wire.Decoder(max_message_bytes=1024).push(chunk)
    assert caught.value.code == code


def test_locations_and_hover_are_normalized():
    span = {"start": {"line": 1, "character": 2}, "end": {"line": 1, "character": 5}}
    assert lsp_wire.locations(None) == []
    assert lsp_wire.locations({"uri": "file:///a", "range": span}) == [{"uri": "file:///a", "range": span}]
    link = {"targetUri": "file:///b", "targetRange": span, "targetSelectionRange": span}
    assert lsp_wire.locations([link]) == [{"uri": "file:///b", "range": span}]
    for bad in ([1], [{"uri": "file:///a"}], [{"uri": "x", "range": {"start": {"line": -1, "character": 0}, "end": span["end"]}}]):
        with pytest.raises(lsp_wire.LspError):
            lsp_wire.locations(bad)
    assert lsp_wire.hover(None) is None
    assert lsp_wire.hover({"contents": {"kind": "markdown", "value": "**x**"}}) == "**x**"
    assert lsp_wire.hover({"contents": ["a", {"language": "py", "value": "b"}]}) == "a\n\n```py\nb\n```"
    with pytest.raises(lsp_wire.LspError):
        lsp_wire.hover({"contents": 3})


def test_capabilities_and_encoding():
    caps = lsp_wire.capabilities({"capabilities": {"definitionProvider": {}, "hoverProvider": False, "textDocumentSync": {"openClose": True}}})
    assert lsp_wire.supports(caps, "definition") and not lsp_wire.supports(caps, "hover")
    assert lsp_wire.transient_open(caps) and not lsp_wire.transient_open({"textDocumentSync": 0})
    with pytest.raises(lsp_wire.LspError):
        lsp_wire.capabilities({"capabilities": {"positionEncoding": "utf-8"}})


def test_lines_are_split_as_the_protocol_counts_them():
    assert lsp_lookup._lines("a\fb\r\nc\rd\u2028e\n") == ["a\fb", "c", "d\u2028e"]
    assert lsp_lookup._from_utf16("x😀y", 3) == 2 and lsp_lookup._utf16("x😀") == 3


# The settings: off by default, only allow-listed executables.

def test_off_by_default_and_not_announced():
    assert lsp_server.settings() == {"servers": {}, "problems": [], "confine": None}
    assert "lsp" not in abilities.features()["workspace.related"]


@posix_only
def test_configured_server_is_announced(tmp_path, monkeypatch):
    _server(tmp_path, monkeypatch, {})
    assert lsp_server.enabled()
    assert "lsp" in abilities.features()["workspace.related"]
    assert "lsp" not in abilities.FEATURES["workspace.related"]


@posix_only
@pytest.mark.parametrize("config,problem", [
    ({"python": "pyright-langserver --stdio"}, "one executable"),
    ({"python": "bin/pyright-langserver"}, "absolute or a bare name"),
    ({"python": "no-such-server-anywhere"}, "not an installed executable"),
    ({"cobol": "x"}, "not a language"),
    ({"python": {"command": 3}}, "one executable"),
])
def test_bad_settings_serve_nothing(monkeypatch, config, problem):
    monkeypatch.setenv("FABRIQUE_LSP_SERVERS", json.dumps(config))
    got = lsp_server.settings()
    assert got["servers"] == {} and problem in got["problems"][0]


@posix_only
def test_only_allow_listed_executables_run(tmp_path, monkeypatch):
    _server(tmp_path, monkeypatch, {}, exe="bash-langserver")
    got = lsp_server.settings()
    assert got["servers"] == {} and "not an allowed server" in got["problems"][0]


@posix_only
def test_typescript_needs_a_typescript_outside_the_project(tmp_path, monkeypatch):
    wrapper = _server(tmp_path, monkeypatch, {}, exe="typescript-language-server")
    monkeypatch.setenv("FABRIQUE_LSP_SERVERS", json.dumps({"typescript": str(wrapper)}))
    assert "tsserver_path" in lsp_server.settings()["problems"][0]
    monkeypatch.setenv("FABRIQUE_LSP_SERVERS", json.dumps({"typescript": {"command": str(wrapper), "tsserver_path": str(tmp_path)}}))
    assert lsp_server.settings()["servers"]["typescript"]["tsserver_path"] == str(tmp_path)


@posix_only
def test_the_sandbox_floor_and_the_deny_list_apply(tmp_path, monkeypatch):
    _server(tmp_path, monkeypatch, {})
    monkeypatch.setenv("FABRIQUE_SANDBOX_REQUIRED", "container")
    assert "FABRIQUE_LSP_CONFINE=bwrap" in lsp_server.settings()["problems"][0]
    monkeypatch.delenv("FABRIQUE_SANDBOX_REQUIRED")
    monkeypatch.setenv("FABRIQUE_COMMAND_DENY", "pyright-langserver")
    assert "FABRIQUE_COMMAND_DENY" in lsp_server.settings()["problems"][0]
    monkeypatch.setenv("FABRIQUE_LSP_CONFINE", "chroot")
    assert "none or bwrap" in lsp_server.settings()["problems"][0]


# The lookup.

def test_not_configured_and_other_languages_fall_back(tmp_path, monkeypatch):
    root = _project(tmp_path)
    got = _ask(root, kind="definition", path="src/app.py", name="greet")
    assert got["state"] == "not_configured" and got["locations"] == [] and got["source"] == "lsp"


@posix_only
def test_a_definition_with_snippet_hash_and_hover(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _server(tmp_path, monkeypatch, {
        "textDocument/definition": [_location("src/util.py", 0, 4, 9)],
        "textDocument/hover": {"contents": {"kind": "plaintext", "value": "(function) def greet(name) -> str"}},
    })
    got = _ask(root, kind="definition", path="src/app.py", name="greet", line=5)
    assert got["state"] == "ok" and got["server"] == "pyright-langserver"
    assert (got["line"], got["column"]) == (5, 11)
    [row] = got["locations"]
    assert row["path"] == "src/util.py" and (row["line"], row["column"], row["end_column"]) == (1, 5, 10)
    assert row["snippet"] == "def greet(name):" and len(row["sha256"]) == 64
    assert got["hover"] == "(function) def greet(name) -> str"
    seen = [m.get("method") for m in _log(tmp_path) if "method" in m]
    assert seen[:4] == ["initialize", "initialized", "textDocument/didOpen", "textDocument/definition"]
    assert "textDocument/didClose" in seen
    opened = next(m for m in _log(tmp_path) if m.get("method") == "textDocument/didOpen")
    assert opened["params"]["textDocument"]["text"] == APP
    assert (root / "src" / "app.py").read_text() == APP


@posix_only
def test_without_a_line_the_defining_line_is_asked(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _server(tmp_path, monkeypatch, {"textDocument/references": [_location("src/app.py", 0, 17, 22), _location("src/util.py", 0, 4, 9)]})
    got = _ask(root, kind="references", path="src/util.py", name="greet")
    assert (got["line"], got["column"]) == (1, 5)
    assert [r["path"] for r in got["locations"]] == ["src/app.py", "src/util.py"]
    asked = next(m for m in _log(tmp_path) if m.get("method") == "textDocument/references")
    assert asked["params"]["context"] == {"includeDeclaration": True}


@posix_only
def test_locations_outside_the_project_are_dropped(tmp_path, monkeypatch):
    root = _project(tmp_path)
    (root / ".env").write_text("A=1\n")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "x.py").write_text("x = 1\n")
    (tmp_path / "outside.py").write_text("secret = 1\n")
    (root / "src" / "link.py").symlink_to(tmp_path / "outside.py")
    _server(tmp_path, monkeypatch, {"textDocument/references": [
        _location("src/util.py", 0, 4, 9), _location(".env", 0, 0, 1), _location("node_modules/x.py", 0, 0, 1),
        _location("src/link.py", 0, 0, 1), _location("../outside.py", 0, 0, 1),
        {"uri": "https://example.com/x.py", "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}},
    ]})
    got = _ask(root, kind="references", path="src/util.py", name="greet")
    assert [r["path"] for r in got["locations"]] == ["src/util.py"]
    assert got["dropped"] == 5
    assert "secret" not in json.dumps(got)


@posix_only
def test_the_server_cannot_edit_or_run_commands(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _server(tmp_path, monkeypatch, {"ask": ["workspace/applyEdit", "workspace/executeCommand", "workspace/configuration"],
                                    "textDocument/definition": None})
    got = _ask(root, kind="definition", path="src/app.py", name="greet", line=1)
    assert got["state"] == "ok" and got["locations"] == []
    answers = {m["answer_to"]: m["answer"] for m in _log(tmp_path) if "answer_to" in m}
    assert answers["workspace/applyEdit"]["error"]["code"] == -32803
    assert answers["workspace/executeCommand"]["error"]["code"] == -32601
    assert answers["workspace/configuration"]["result"] == [None]
    init = next(m for m in _log(tmp_path) if m.get("method") == "initialize")
    assert init["params"]["capabilities"]["workspace"]["applyEdit"] is False
    assert (root / "src" / "app.py").read_text() == APP


@posix_only
def test_the_server_gets_a_scrubbed_environment(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setenv("NATS_PASSWORD", "x")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "x")
    _server(tmp_path, monkeypatch, {"textDocument/definition": None})
    _ask(root, kind="definition", path="src/app.py", name="greet", line=1)
    first = _log(tmp_path)[0]
    assert "NATS_PASSWORD" not in first["env"] and "DEEPSEEK_API_KEY" not in first["env"]
    assert "FABRIQUE_LSP_SERVERS" not in first["env"]
    assert Path(first["cwd"]).resolve() == root.resolve()


@posix_only
def test_a_server_inside_the_project_is_refused(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _server(tmp_path, monkeypatch, {}, where=root / "tools")
    got = _ask(root, kind="definition", path="src/app.py", name="greet", line=1)
    assert got["state"] == "refused"


@posix_only
def test_a_hung_request_times_out_and_the_server_is_stopped(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setenv("FABRIQUE_LSP_REQUEST_SECONDS", "1")
    monkeypatch.setattr(lsp_server, "CANCEL_GRACE_SECONDS", 0.2)
    _server(tmp_path, monkeypatch, {"hang": ["textDocument/definition"]})
    started = time.monotonic()
    got = _ask(root, kind="definition", path="src/app.py", name="greet", line=1)
    assert got["state"] == "timeout" and time.monotonic() - started < 10
    assert any(m.get("method") == "$/cancelRequest" for m in _log(tmp_path))
    assert all(i.dead for i in lsp_server._POOL.values())


@posix_only
def test_a_broken_stream_is_an_error(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _server(tmp_path, monkeypatch, {"garbage": True})
    got = _ask(root, kind="definition", path="src/app.py", name="greet", line=1)
    assert got["state"] in ("error", "unavailable")


@posix_only
def test_the_number_of_servers_is_bounded(tmp_path, monkeypatch):
    first, second = _project(tmp_path, "one"), _project(tmp_path, "two")
    monkeypatch.setenv("FABRIQUE_LSP_MAX_SERVERS", "1")
    _server(tmp_path, monkeypatch, {"textDocument/hover": None})
    assert _ask(first, kind="hover", path="src/app.py", name="greet")["state"] == "ok"
    [old] = lsp_server._POOL.values()
    assert _ask(second, kind="hover", path="src/app.py", name="greet")["state"] == "ok"
    assert old.dead and old.process.poll() is not None
    assert len(lsp_server._POOL) == 1
    [current] = lsp_server._POOL.values()
    assert lsp_server._reap(time.monotonic() + 10_000) == [current] and not lsp_server._POOL


@posix_only
def test_missing_symbol_and_file_fall_back(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _server(tmp_path, monkeypatch, {})
    assert _ask(root, kind="definition", path="src/app.py", name="nowhere")["state"] == "no_symbol"
    assert _ask(root, kind="definition", path="src/none.py", name="greet")["state"] == "no_file"
    assert _ask(root, kind="definition", path="README.md", name="greet")["state"] == "unsupported_language"


@pytest.mark.parametrize("lookup,message", [
    ({"kind": "rename", "path": "src/app.py", "name": "x"}, "lookup.kind"),
    ({"kind": "definition", "path": "src/app.py"}, "name or a line"),
    ({"kind": "definition", "path": "/etc/passwd", "name": "x"}, "lookup.path"),
    ({"kind": "definition", "path": "../x.py", "name": "x"}, "lookup.path"),
    ({"kind": "definition", "path": "src/app.py", "name": "a b"}, "identifier"),
    ({"kind": "definition", "path": "src/app.py", "line": 0}, "positive"),
    ({"kind": "definition", "path": "src/app.py", "name": "x", "column": 2}, "needs lookup.line"),
])
def test_malformed_requests_are_refused(tmp_path, lookup, message):
    root = _project(tmp_path)
    with pytest.raises(workspace_read.ReadError) as caught:
        lsp_lookup.lookup(str(root), {"lookup": {"source": "lsp", **lookup}})
    assert caught.value.status == 400 and message in caught.value.message


@posix_only
def test_the_unconfined_opt_in_warns_at_start(tmp_path, monkeypatch, caplog):
    _server(tmp_path, monkeypatch, {})
    with caplog.at_level("INFO", logger="fabrique-daemon.lsp"):
        lsp_server.report_at_start()
    assert "Language server for python" in caplog.text
    assert "FABRIQUE_LSP_CONFINE=bwrap" in caplog.text
