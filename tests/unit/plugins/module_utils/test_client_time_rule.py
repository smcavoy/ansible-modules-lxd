# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""The time rule of the client against a real socket: a server that trickles its answer, and a slow DNS lookup.

Before, the socket timeout held for each read only, so a server that sends a byte now and then kept a request going
for as long as it liked, and the DNS lookup of the host had no time limit at all. Both now end at the timeout.
The tests use real time with a timeout of 1 s. Each limit has room of several seconds, and the old code took 8 s or more.
"""

from __future__ import annotations

import json
import socket
import threading
import time
import typing as t
from pathlib import Path

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils import _client
from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClient, LXDClientError

BODY = json.dumps({"type": "sync", "status_code": 200, "metadata": {"api_version": "1.0", "x": "y" * 8}}).encode()


class UnixServer:
    """A server on a unix socket that answers each connection with O(answer)(connection)."""

    def __init__(self, path: Path, answer: t.Callable[[socket.socket], None]) -> None:
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path))
        self.listener.listen(8)
        self.answer = answer
        self.connections = 0
        self.stop = threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _addr = self.listener.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn: socket.socket) -> None:
        try:
            conn.recv(65536)
            self.answer(conn)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self) -> None:
        self.stop.set()
        self.listener.close()


def head(length: int) -> bytes:
    return f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {length}\r\n\r\n".encode()


@pytest.fixture
def unix_server(tmp_path):
    servers = []

    def start(answer, timeout=1):
        server = UnixServer(tmp_path / "lxd.socket", answer)
        servers.append(server)
        return LXDClient(url=f"unix:{tmp_path / 'lxd.socket'}", timeout=timeout), server

    yield start
    for server in servers:
        server.close()


@pytest.fixture(autouse=True)
def no_retry_pause(monkeypatch):
    """No pause before a retry. The servers pause with pause(), which this does not touch."""
    monkeypatch.setattr(_client.time, "sleep", lambda seconds: None)


def pause(seconds: float) -> None:
    threading.Event().wait(seconds)


def timed(call: t.Callable[[], t.Any]) -> tuple[t.Any, float]:
    start = time.monotonic()
    try:
        return call(), time.monotonic() - start
    except LXDClientError as exc:
        return exc, time.monotonic() - start


def test_a_server_that_trickles_its_answer_ends_at_the_timeout(unix_server):
    def trickle(conn):
        conn.sendall(head(len(BODY)))
        # One byte each 0.2 s: each read gets a byte well inside its socket timeout of 1 s. The whole body takes 8 s or more.
        for byte in BODY:
            conn.sendall(bytes([byte]))
            pause(0.2)

    client, _server = unix_server(trickle)
    result, seconds = timed(lambda: client.get("/1.0"))
    assert isinstance(result, LXDClientError), result
    assert "timed out" in result.message
    assert seconds < 4, seconds


def test_an_answer_in_pieces_inside_the_timeout_is_read_whole(unix_server):
    def pieces(conn):
        conn.sendall(head(len(BODY)))
        for start in range(0, len(BODY), 16):
            conn.sendall(BODY[start : start + 16])
            pause(0.01)

    client, _server = unix_server(pieces)
    metadata, _etag = client.get("/1.0")
    assert metadata["x"] == "y" * 8


def test_a_body_shorter_than_its_length_is_a_broken_connection(unix_server):
    def short(conn):
        conn.sendall(head(len(BODY) + 50) + BODY)

    # A timeout long enough for the pauses before the retries.
    client, server = unix_server(short, timeout=30)
    result, _seconds = timed(lambda: client.get("/1.0"))
    assert isinstance(result, LXDClientError), result
    assert "Cannot reach LXD" in result.message
    assert "IncompleteRead" in result.message or "bytes read" in result.message, result.message
    # A read is safe to repeat: it got its retries.
    assert server.connections == _client.SAFE_ATTEMPTS


def test_a_dns_lookup_that_does_not_end_fails_at_the_timeout(monkeypatch):
    release = threading.Event()
    real_getaddrinfo = socket.getaddrinfo

    def slow_lookup(host, *args, **kwargs):
        if host == "lxd.example":
            release.wait(10)
            return real_getaddrinfo("127.0.0.1", 9, 0, socket.SOCK_STREAM)
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", slow_lookup)
    client = LXDClient(url="https://lxd.example:8443", validate_certs=False, timeout=1)
    try:
        result, seconds = timed(lambda: client.get("/1.0"))
    finally:
        release.set()
    assert isinstance(result, LXDClientError), result
    assert result.message == "Cannot reach LXD at https://lxd.example:8443: timed out: the DNS lookup of lxd.example did not end in 1 s"
    assert seconds < 4, seconds


def test_a_lookup_that_fails_and_a_refused_connect_are_errors_as_before(monkeypatch):
    def no_such_host(host, *args, **kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", no_such_host)
    result, _seconds = timed(lambda: LXDClient(url="https://lxd.example:8443", validate_certs=False, timeout=1).get("/1.0"))
    assert isinstance(result, LXDClientError)
    assert "Name or service not known" in result.message
    monkeypatch.undo()
    # Port 9 on the loopback address: nothing listens there, so the connect is refused at once.
    result, seconds = timed(lambda: LXDClient(url="https://127.0.0.1:9", validate_certs=False, timeout=1).get("/1.0"))
    assert isinstance(result, LXDClientError)
    assert "refused" in result.message.lower(), result.message
    assert seconds < 4, seconds
