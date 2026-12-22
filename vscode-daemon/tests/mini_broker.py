"""The part of a NATS server the daemon's stop needs, for a test with the real
client and the real ``daemon.py``: subjects, and a JetStream with no message.

A real server answers an empty pull request with "408 Request Timeout" 0.1 ms
before the client's own deadline, so the status often lands just after the
fetch gave up. The next fetch takes that stale status off the subscription's
queue without marking it done, and a drain then waits for the queue for ever.
Here the first pull request gets so many statuses just before its deadline
that some are always left: the race, made certain."""

from __future__ import annotations

import json
import queue
import socket
import threading
from typing import Any

INFO = {"server_id": "mini", "server_name": "mini", "version": "2.15.0", "proto": 1, "headers": True,
        "max_payload": 1048576, "jetstream": True, "client_id": 1}
# How long ``daemon.consume_queued_deliveries`` waits in one fetch.
FETCH_SECONDS = 5
_CREATED = "2026-01-01T00:00:00Z"


def _matches(pattern: str, subject: str) -> bool:
    want, have = pattern.split("."), subject.split(".")
    for i, token in enumerate(want):
        if token == ">":
            return len(have) > i
        if i >= len(have) or token not in ("*", have[i]):
            return False
    return len(want) == len(have)


class MiniBroker:
    def __init__(self) -> None:
        self.subs: dict[str, str] = {}  # sid -> subject
        self.published: "queue.Queue[tuple[str, bytes]]" = queue.Queue()
        self.fetches = 0
        self._send_lock = threading.Lock()
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"nats://127.0.0.1:{self._listener.getsockname()[1]}"
        self._conn: Any = None
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        """Gone, as a broker that was stopped: no connection, no listener."""
        self._listener.close()
        if self._conn is not None:
            try:
                self._conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def send(self, subject: str, payload: bytes, reply: str = "", headers: bytes = b"") -> bool:
        for sid, pattern in list(self.subs.items()):
            if _matches(pattern, subject):
                sizes = f"{len(headers)} {len(headers) + len(payload)}" if headers else str(len(payload))
                verb = "HMSG" if headers else "MSG"
                self._raw(f"{verb} {subject} {sid} {reply + ' ' if reply else ''}{sizes}\r\n".encode() + headers + payload + b"\r\n")
                return True
        return False

    def request(self, subject: str, body: dict[str, Any]) -> None:
        assert self.send(subject, json.dumps(body).encode(), reply="test.reply"), f"nobody serves {subject}"

    def _raw(self, data: bytes) -> None:
        with self._send_lock:
            self._conn.sendall(data)

    def _serve(self) -> None:
        try:
            self._conn, _ = self._listener.accept()
            self._raw(b"INFO " + json.dumps(INFO).encode() + b"\r\n")
            stream = self._conn.makefile("rb")
            for raw in iter(stream.readline, b""):
                self._line(raw.decode().split(), stream)
        except OSError:
            return

    def _late_statuses(self, reply: str) -> None:
        status = b"NATS/1.0 408 Request Timeout\r\n\r\n"
        for sid, pattern in list(self.subs.items()):
            if pattern == reply:
                try:
                    self._raw((f"HMSG {reply} {sid} {len(status)} {len(status)}\r\n".encode() + status + b"\r\n") * 20000)
                except OSError:
                    return

    def _line(self, words: list[str], stream: Any) -> None:
        verb = words[0].upper() if words else ""
        if verb == "PING":
            self._raw(b"PONG\r\n")
        elif verb == "SUB":
            self.subs[words[-1]] = words[1]
        elif verb == "UNSUB":
            self.subs.pop(words[1], None)
        elif verb in ("PUB", "HPUB"):
            data = stream.read(int(words[-1]) + 2)[:-2]
            sizes = 2 if verb == "HPUB" else 1
            body = data[int(words[-2]):] if verb == "HPUB" else data
            reply = words[2] if len(words) > 2 + sizes else ""
            if words[1].startswith("$JS.API."):
                self._jetstream(words[1], reply)
            else:
                self.published.put((words[1], body))

    def _jetstream(self, subject: str, reply: str) -> None:
        if ".CONSUMER.MSG.NEXT." in subject:
            self.fetches += 1
            if self.fetches == 1:
                threading.Timer(FETCH_SECONDS - 0.1, self._late_statuses, [reply]).start()
            return
        if ".STREAM.INFO." in subject:
            body: dict[str, Any] = {"config": {"name": subject.rsplit(".", 1)[1]}, "created": _CREATED, "state": {
                "messages": 0, "bytes": 0, "first_seq": 0, "last_seq": 0, "consumer_count": 0}}
        elif ".CONSUMER.INFO." in subject:
            body = {"error": {"code": 404, "err_code": 10014, "description": "consumer not found"}}
        else:
            body = {"stream_name": "S", "name": "C", "created": _CREATED, "config": {"ack_policy": "explicit"}}
        self.send(reply, json.dumps(body).encode())
