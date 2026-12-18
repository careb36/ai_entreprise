"""A tiny language server for the daemon's tests: no real server is needed.

Run as ``python fake_lsp_server.py <script.json>``. The script names what to
answer: ``capabilities``, and per method (``textDocument/definition``…) the
result, in which ``$ROOT`` stands for the workspace folder's URI the client
sent at ``initialize``. ``hang`` lists methods it never answers; ``ask``
lists requests it sends the client before answering a navigation request
(``workspace/applyEdit``…); ``garbage`` makes it answer ``initialize`` with
a header that breaks the framing. Every message it receives, and its
environment's names, are appended to ``log`` as JSON lines.
"""

from __future__ import annotations

import json
import os
import sys


def read_message(stream):
    length = None
    while True:
        line = stream.readline()
        if not line:
            return None
        line = line.decode("ascii").strip()
        if not line:
            break
        name, _, value = line.partition(":")
        if name.lower() == "content-length":
            length = int(value)
    return json.loads(stream.read(length).decode("utf-8"))


def write_message(stream, message):
    body = json.dumps(message).encode("utf-8")
    stream.write(b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    stream.flush()


def main():
    script = json.load(open(sys.argv[1], encoding="utf-8"))
    log = open(script["log"], "a", encoding="utf-8")
    log.write(json.dumps({"env": sorted(os.environ), "cwd": os.getcwd()}) + "\n")
    log.flush()
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    root = ""
    asked = 1000
    while True:
        message = read_message(stdin)
        if message is None:
            return
        log.write(json.dumps(message) + "\n")
        log.flush()
        method = message.get("method")
        if "id" not in message or method is None:
            if method == "exit":
                return
            continue
        if method == "initialize":
            root = message["params"]["rootUri"]
            if script.get("garbage"):
                stdout.write(b"Content-Length: nope\r\n\r\n{}")
                stdout.flush()
                continue
            caps = script.get("capabilities") or {
                "textDocumentSync": 1, "definitionProvider": True,
                "referencesProvider": True, "hoverProvider": True,
            }
            write_message(stdout, {"jsonrpc": "2.0", "id": message["id"], "result": {"capabilities": caps}})
            continue
        if method in script.get("hang", []):
            continue
        if method.startswith("textDocument/"):
            for request in script.get("ask", []):
                asked += 1
                write_message(stdout, {"jsonrpc": "2.0", "id": asked, "method": request, "params": {"items": [{}]}})
                answer = read_message(stdin)
                log.write(json.dumps({"answer_to": request, "answer": answer}) + "\n")
                log.flush()
        if method == "shutdown":
            write_message(stdout, {"jsonrpc": "2.0", "id": message["id"], "result": None})
            continue
        result = json.loads(json.dumps(script.get(method)).replace("$ROOT", root))
        write_message(stdout, {"jsonrpc": "2.0", "id": message["id"], "result": result})


if __name__ == "__main__":
    main()
