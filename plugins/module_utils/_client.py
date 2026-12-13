# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

# Note that this module util is **PRIVATE** to the collection. It can have breaking changes at any time.
# Do not use this from other collections or standalone plugins/modules!

"""HTTP client for the LXD REST API."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import select
import socket
import ssl
import threading
import time
import typing as t
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import getproxies, proxy_bypass

from ansible.module_utils.common.text.converters import to_native, to_text
from ansible.module_utils.urls import UnixHTTPConnection, make_context

# The version in the User-Agent header. It must be the version of galaxy.yml: a unit test compares them.
COLLECTION_VERSION = "0.4.0"
DEFAULT_SOCKETS = (
    "/var/snap/lxd/common/lxd/unix.socket",
    "/var/lib/lxd/unix.socket",
)
UNIX_BASE = "http://unix.socket"
MIN_SERVER_VERSION = (6, 10, 1)
_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?")

# LXD gives a new TLS connection 3 seconds for the handshake (the ReadHeaderTimeout of its HTTP server).
# After a slow handshake it closes the socket before it reads the request, and the client sees a reset.
# The client keeps one connection open, and sends a write only on a connection that already gave an answer.
# LXD closes a connection that is idle for 30 seconds. The client does not use a connection that is idle for longer than this.
IDLE_REUSE_SECONDS = 15
# A GET or a HEAD changes nothing. After a connection error, the client sends it again on a new connection.
SAFE_METHODS = ("GET", "HEAD")
SAFE_ATTEMPTS = 3
_CONNECTION_ERRORS = (OSError, http.client.HTTPException)
# Seconds between two waits on an operation when the connection to LXD is broken.
WAIT_RECONNECT_SECONDS = 5
# The longest wait slice that the client asks LXD for.
WAIT_SLICE_SECONDS = 60
# LXD answers a wait slice on time. Its answer gets this many seconds to arrive: the slice that the client asks for
# ends this long before the socket timeout of the request.
WAIT_ANSWER_SECONDS = 5
# The time rule of the client: a step ends at its deadline, O(timeout) seconds after its start. A step is one request
# with all its attempts, or one wait for an operation. The socket timeout of an attempt (the connect, the TLS handshake,
# each read) is the time that is left, and no attempt starts after the deadline. One exception: an attempt that starts
# with less time left than MIN_ATTEMPT_SECONDS still gets that long, so that a connect, a TLS handshake and a small
# answer do not fail on a slow link in the last seconds. So a step can end this long after its deadline, and not later.
# The DNS lookup of the host and the whole answer of an attempt are under the same time: a server that sends a byte
# now and then does not keep an attempt going past it. Only a download into a file ends when no byte comes for that long.
MIN_ATTEMPT_SECONDS = 10
# Bytes per read or write when a file streams to or from LXD.
CHUNK_SIZE = 1024 * 1024
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")


def _wait_expired(exc: LXDClientError) -> bool:
    """Tell whether an error of GET /1.0/operations/<id>/wait only means that the wait slice ran out.

    LXD 6.10 answers a wait whose timeout passes with HTTP 500 and "context deadline exceeded".
    The operation itself still runs.
    """
    return exc.status in (500, 504) and "deadline exceeded" in (exc.message or "").lower()


def _server_stopping(exc: LXDClientError) -> bool:
    """Return whether an error is the answer of an LXD that shuts down or restarts.

    LXD 6.10 answers a request during its shutdown with HTTP 500 "... sql: database is closed".
    """
    text = (exc.message or "").lower()
    return exc.status in (500, 503) and ("database is closed" in text or "shutting down" in text)


def no_entitlements(exc: LXDClientError, entity_type: str) -> bool:
    """Tell whether LXD refused a request because it has no permission for entities of the type O(entity_type).

    LXD 6.10.2 and 6.10.3 answer a restricted client certificate (an entry of the trust store with C(restricted: true)) in
    this way for an instance snapshot: for each read, C(PUT), C(PATCH) and C(DELETE) of the snapshot, and for the list of the
    snapshots. The answer is HTTP 500 with, for example, 'Cannot check permissions for entity type "instance_snapshot" and
    entitlement "can_view": No entitlements can be granted against entities of type "instance_snapshot"'. The entity types
    C(instance_backup), C(storage_volume_snapshot) and C(storage_volume_backup) get the same answer. The request never
    reaches the object, so the answer is the same for an object that does not exist. An identity with permissions from a
    group, and a certificate that is not restricted, do not get this answer.
    """
    return f'No entitlements can be granted against entities of type "{entity_type}"' in (exc.message or "")


class ChainedReader:
    """A file-like object that reads byte strings and files one after the other, for a streamed upload."""

    def __init__(self, pieces: t.Sequence[bytes | str]) -> None:
        """O(pieces) holds byte strings and paths of files."""
        self._pieces = list(pieces)
        self._length = sum(len(p) if isinstance(p, bytes) else os.path.getsize(p) for p in self._pieces)
        self._index = 0
        self._current: t.Any = None

    def __len__(self) -> int:
        return self._length

    def read(self, size: int = -1) -> bytes:
        out = bytearray()
        while self._index < len(self._pieces) and (size < 0 or len(out) < size):
            piece = self._pieces[self._index]
            want = -1 if size < 0 else size - len(out)
            if isinstance(piece, bytes):
                if self._current is None:
                    self._current = _BytesReader(piece)
            elif self._current is None:
                self._current = open(piece, "rb")  # noqa: SIM115 - closed below when it is used up
            chunk = self._current.read(want)
            if chunk:
                out += chunk
                if size >= 0 and len(out) >= size:
                    break
                continue
            self._current.close()
            self._current = None
            self._index += 1
        return bytes(out)

    def close(self) -> None:
        if self._current is not None:
            self._current.close()
            self._current = None


class _BytesReader:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read(self, size: int = -1) -> bytes:
        end = len(self._data) if size < 0 else self._pos + size
        chunk = self._data[self._pos : end]
        self._pos += len(chunk)
        return chunk

    def close(self) -> None:
        pass


def _stream_length(raw: t.Any) -> int | None:
    """Return the number of bytes left in an upload body, if it can be known."""
    if isinstance(raw, (bytes, bytearray)):
        return None  # http.client sets the length of a byte string itself.
    if isinstance(raw, ChainedReader):
        return len(raw)
    try:
        return os.fstat(raw.fileno()).st_size - raw.tell()
    except (AttributeError, OSError, ValueError):
        return None


def normalize_fingerprint(value: str) -> str:
    """Return a SHA-256 fingerprint in lower case without colons. Raise L(LXDClientError) for another value."""
    fingerprint = value.strip().lower().replace(":", "")
    if not _FINGERPRINT_RE.match(fingerprint):
        raise LXDClientError("server_fingerprint must be the SHA-256 fingerprint of the server certificate: 64 hex characters, colons allowed")
    return fingerprint


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """An HTTPS connection that trusts exactly one server certificate, by its SHA-256 fingerprint.

    It checks neither the chain nor the host name, as C(lxc) does for a remote. It checks the certificate before it sends a request.
    O(also) holds more fingerprints that it trusts in the same way, for a server that changes its certificate in the task.
    """

    def __init__(self, *args: t.Any, fingerprint: str, also: tuple[str, ...] = (), **kwargs: t.Any) -> None:
        super().__init__(*args, **kwargs)
        self.fingerprint = fingerprint
        self.also = also

    def connect(self) -> None:
        """Connect, then compare the server certificate with the pinned fingerprints."""
        super().connect()
        peer = getattr(self.sock, "getpeercert", None)
        der = peer(binary_form=True) if peer else None
        got = hashlib.sha256(der).hexdigest() if der else "none"
        if got != self.fingerprint and got not in self.also:
            self.close()
            if self.also:
                trusted = ", ".join((self.fingerprint, *self.also))
                raise ssl.SSLCertVerificationError(f"the server certificate has the fingerprint {got}, and the task trusts only {trusted}")
            raise ssl.SSLCertVerificationError(f"the server certificate has the fingerprint {got}, not the server_fingerprint {self.fingerprint}")


def _create_connection(address: tuple[str, int], timeout: t.Any = None, source_address: t.Any = None, **kwargs: t.Any) -> socket.socket:
    """Connect as socket.create_connection does, but with the DNS lookup under the timeout too.

    The lookup runs in a thread, because getaddrinfo has no timeout. A lookup that does not end in time fails the
    attempt; its thread ends by itself later, and holds nothing. The connect gets the time that is left.
    """
    if not isinstance(timeout, (int, float)):
        return socket.create_connection(address, timeout, source_address, **kwargs)
    host, port = address
    end = time.monotonic() + timeout
    answer: dict[str, t.Any] = {}

    def lookup() -> None:
        try:
            answer["infos"] = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except OSError as exc:
            answer["error"] = exc

    worker = threading.Thread(target=lookup, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"timed out: the DNS lookup of {host} did not end in {timeout:g} s")
    if "error" in answer:
        raise answer["error"]
    error: OSError | None = None
    for family, kind, proto, _name, sockaddr in answer["infos"]:
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(max(0.001, end - time.monotonic()))
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            error = exc
            sock.close()
    raise error or OSError(f"the DNS lookup of {host} gave no address")


def _read_body(conn: t.Any, resp: t.Any, end: float) -> bytes:
    """Read the whole body of O(resp) by O(end) (a time.monotonic() value), one socket read at a time.

    Each read gets the time that is left, so a server that sends a byte now and then cannot keep the attempt going past
    O(end). A body that ends before its Content-Length fails with IncompleteRead, as resp.read() does.
    """
    parts = []
    while True:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("timed out: the answer did not arrive in time")
        if conn.sock is not None:
            conn.sock.settimeout(left)
        chunk = resp.read1(CHUNK_SIZE)
        if not chunk:
            break
        parts.append(chunk)
    missing = getattr(resp, "length", None)
    if missing:
        raise http.client.IncompleteRead(b"".join(parts), missing)
    return b"".join(parts)


def _exc_text(exc: BaseException) -> str:
    """Return the text of an error. An SSL error with one text argument prints that text, not a tuple."""
    if len(exc.args) == 1 and isinstance(exc.args[0], str):
        return exc.args[0]
    return to_native(exc)


def _readable(sock: t.Any) -> bool:
    """Return whether an idle socket has something to read. On an idle HTTP connection, that is the close by the server."""
    if sock is None:
        return True
    try:
        ready, _writable, _errors = select.select([sock], [], [], 0)
    except (OSError, ValueError, TypeError):
        return True
    return bool(ready)


class LXDClientError(Exception):
    """An error from the LXD API or the transport."""

    def __init__(self, message: str, status: int | None = None, operation: str | None = None, outcome_unknown: bool = False, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.operation = operation
        # True when a write was sent but the client cannot tell whether LXD did it, or whether it still runs:
        # the connection broke after the request, or the wait for its operation timed out or lost the operation.
        self.outcome_unknown = outcome_unknown
        # The facts of the message without the advice, for a module that gives its own advice.
        self.detail = detail or message


class LXDNotFoundError(LXDClientError):
    """The object does not exist (HTTP 404)."""


class LXDResponse:
    """A decoded LXD response."""

    def __init__(self, status: int, headers: dict[str, str], body: bytes, size: int = 0, sha256: str = "") -> None:
        self.status = status
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.body = body
        # For a response that streamed into a file: its size and SHA-256.
        self.size = size
        self.sha256 = sha256
        self._envelope: dict[str, t.Any] | None = None

    @property
    def envelope(self) -> dict[str, t.Any]:
        """Return the JSON envelope of the response."""
        if self._envelope is None:
            try:
                self._envelope = json.loads(self.body or b"{}")
            except ValueError as exc:
                raise LXDClientError(f"LXD returned a body that is not JSON (HTTP {self.status})", self.status) from exc
        return self._envelope

    @property
    def etag(self) -> str | None:
        """Return the ETag header, if the server sent one."""
        return self.headers.get("etag")


def api_path(*parts: str) -> str:
    """Build an API path from parts. Each part is URL-encoded."""
    return "/1.0/" + "/".join(quote(str(p), safe="") for p in parts if p != "")


def parse_version(text: str) -> tuple[int, int, int]:
    """Parse a server version such as C(6.10.1) or C(6.10.1 LTS)."""
    match = _VERSION_RE.match(text or "")
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))


class LXDClient:
    """A small client for the LXD REST API.

    The client follows the shared rules of the collection:
    every write accepts sync and async responses, and an async write waits for its operation.
    """

    def __init__(
        self,
        url: str | None = None,
        client_cert: str | None = None,
        client_key: str | None = None,
        bearer_token: str | None = None,
        server_cert: str | None = None,
        validate_certs: bool = True,
        timeout: int = 120,
        server_fingerprint: str | None = None,
    ) -> None:
        self.timeout = timeout
        self.http_log: list[dict[str, t.Any]] = []
        # Notes for the user, for example a parent object that does not exist. The module shows them as warnings.
        self.notes: list[str] = []
        self._server: dict[str, t.Any] | None = None
        self.unix_socket: str | None = None
        if not url:
            url = self._default_socket()
        if url.startswith("unix:"):
            self.unix_socket = url[len("unix:") :] or None
            if not self.unix_socket:
                raise LXDClientError("The url unix: needs a socket path, for example unix:/var/snap/lxd/common/lxd/unix.socket")
            self.base = UNIX_BASE
        elif url.startswith("https://"):
            self.base = url.rstrip("/")
        else:
            raise LXDClientError(f"url must start with unix: or https://, got {url!r}")
        self.headers = {"User-Agent": f"smcavoy.lxd/{COLLECTION_VERSION}"}
        if bearer_token:
            self.headers["Authorization"] = f"Bearer {bearer_token}"
        self._tls = {"client_cert": client_cert, "client_key": client_key, "server_cert": server_cert, "validate_certs": validate_certs}
        self._fingerprint = normalize_fingerprint(server_fingerprint) if server_fingerprint else None
        # More fingerprints that new connections trust, see also_trust().
        self._also_trusted: tuple[str, ...] = ()
        self._context: ssl.SSLContext | None = None
        self._conn: http.client.HTTPConnection | None = None
        self._proven = False
        self._used_at = 0.0
        # When the last piece of a streamed download arrived in the current attempt, see request().
        self._streamed_at: float | None = None

    @staticmethod
    def _default_socket() -> str:
        for path in DEFAULT_SOCKETS:
            if os.path.exists(path):
                return "unix:" + path
        raise LXDClientError("No LXD socket found. Set url.")

    # ------------------------------------------------------------------
    # Transport

    def _new_connection(self) -> http.client.HTTPConnection:
        """Return a new, not yet connected, HTTP connection to the server."""
        if self.unix_socket:
            return UnixHTTPConnection(self.unix_socket)("unix.socket", timeout=self.timeout)
        if self._context is None:
            if self._fingerprint:
                # The pin replaces the chain and host name checks. The connection checks the fingerprint itself.
                self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                self._context.check_hostname = False
                self._context.verify_mode = ssl.CERT_NONE
                client_cert, client_key = self._tls["client_cert"], self._tls["client_key"]
                if isinstance(client_cert, str):
                    self._context.load_cert_chain(client_cert, client_key if isinstance(client_key, str) else None)
            else:
                self._context = make_context(
                    cafile=self._tls["server_cert"],
                    validate_certs=self._tls["validate_certs"],
                    client_cert=self._tls["client_cert"],
                    client_key=self._tls["client_key"],
                )
        url = urlsplit(self.base)
        host, port = url.hostname or "", url.port or 443
        proxy = getproxies().get("https")
        if not proxy or proxy_bypass(host):
            return self._https(host, port)
        purl = urlsplit(proxy if "://" in proxy else "http://" + proxy)
        conn = self._https(purl.hostname or "", purl.port or 3128)
        tunnel_headers = {}
        if purl.username:
            auth = f"{unquote(purl.username)}:{unquote(purl.password or '')}".encode()
            tunnel_headers["Proxy-Authorization"] = "Basic " + base64.b64encode(auth).decode()
        conn.set_tunnel(host, port, headers=tunnel_headers)
        return conn

    def _https(self, host: str, port: int) -> http.client.HTTPSConnection:
        """Return a new HTTPS connection, pinned when O(server_fingerprint) is set."""
        conn: http.client.HTTPSConnection
        if self._fingerprint:
            conn = PinnedHTTPSConnection(host, port, timeout=self.timeout, context=self._context, fingerprint=self._fingerprint, also=self._also_trusted)
        else:
            conn = http.client.HTTPSConnection(host, port, timeout=self.timeout, context=self._context)
        # http.client looks the host up with no time limit. This one keeps the lookup under the timeout of the attempt.
        conn._create_connection = _create_connection  # type: ignore[attr-defined]
        return conn

    def also_trust(self, fingerprint: str) -> None:
        """Trust one more server certificate, by its SHA-256 fingerprint, on the connections that the client opens from now on.

        This is for a server that changes its certificate in the task: a server that joins a cluster presents the
        certificate of the cluster at once. From now on the client trusts exactly two certificates. The first is the
        certificate that the server presents on the open connection; it passed the checks of the task (O(server_cert),
        O(server_fingerprint), or the system CAs). The second has O(fingerprint). The client checks both by fingerprint,
        with no chain and no host name, as with O(server_fingerprint). It never trusts any other certificate.

        Nothing changes on a unix socket, and nothing changes with O(validate_certs=false), which checks no certificate.
        """
        extra = normalize_fingerprint(fingerprint)
        if self.unix_socket or not (self._fingerprint or self._tls["validate_certs"]):
            return
        if self._conn is None or self._conn.sock is None:
            # A small read opens a connection, with the checks of the task.
            self.request("GET", "/")
        peer = getattr(self._conn.sock if self._conn is not None else None, "getpeercert", None)
        der = peer(binary_form=True) if peer else None
        if der:
            self._fingerprint, self._also_trusted = hashlib.sha256(der).hexdigest(), (extra,)
        else:
            # The server closed the connection, so the client cannot name its certificate. Only the new one is trusted.
            self._fingerprint, self._also_trusted = extra, ()
        # New connections need the context of a pinned connection. The open connection stays as it is.
        self._context = None

    def close(self) -> None:
        """Close the connection to the server."""
        if self._conn is not None:
            try:
                self._conn.close()
            except _CONNECTION_ERRORS:
                pass
        self._conn = None
        self._proven = False

    def _ready_for_write(self) -> bool:
        """Return whether the open connection gave an answer, is not idle for long, and is not closed by the server."""
        if self._conn is None or not self._proven:
            return False
        if time.monotonic() - self._used_at > IDLE_REUSE_SECONDS:
            return False
        return not _readable(self._conn.sock)

    def _exchange(
        self,
        method: str,
        target: str,
        data: t.Any,
        headers: dict[str, str],
        timeout: float,
        sink: t.IO[bytes] | None = None,
        error_only: bool = False,
    ) -> LXDResponse:
        """Send one request on the open connection, or on a new one. Read the whole answer.

        With O(sink), a successful answer streams into that file in chunks, and the response holds only
        its size and SHA-256. An error answer is small and stays in memory.
        With O(error_only), the body of a successful answer is not read (it can be a large file), and the connection closes.
        """
        if self._conn is not None and (time.monotonic() - self._used_at > IDLE_REUSE_SECONDS or _readable(self._conn.sock)):
            self.close()
        if self._conn is None:
            self._conn = self._new_connection()
            self._proven = False
        conn = self._conn
        end = time.monotonic() + timeout
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        send_failed = False
        try:
            conn.request(method, target, body=data, headers=headers)
        except _CONNECTION_ERRORS:
            # LXD can answer and close the connection before it reads the whole body: a 403 on a file that it
            # cannot overwrite, or a full disk in the instance. Its answer is often still readable, and it holds
            # the real cause. Without an answer, the send error stands.
            send_failed = True
            try:
                resp = conn.getresponse() if conn.sock is not None else None
            except (*_CONNECTION_ERRORS, AttributeError):
                # http.client can drop the socket after a failed send; getresponse then fails with AttributeError.
                resp = None
            if resp is None:
                self.close()
                raise
        else:
            resp = conn.getresponse()
        if error_only and resp.status < 400:
            result = LXDResponse(resp.status, dict(resp.getheaders()), b"")
            self.close()
            return result
        size = 0
        sha = hashlib.sha256()
        try:
            if sink is not None and resp.status < 400:
                # A retry after a broken read starts the file again.
                sink.seek(0)
                sink.truncate()
                body = b""
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    sink.write(chunk)
                    sha.update(chunk)
                    size += len(chunk)
                    self._streamed_at = time.monotonic()
                # http.client gives an empty read when the server closes the connection in the middle of the body.
                # Without this check, a download that broke looks complete.
                expected = next((value for name, value in resp.getheaders() if name.lower() == "content-length"), None)
                if expected is not None and expected.strip().isdigit() and int(expected) != size:
                    raise http.client.IncompleteRead(b"", int(expected) - size)
            else:
                body = _read_body(conn, resp, end)
        except _CONNECTION_ERRORS:
            if resp.status < 400:
                raise
            # The connection can break while the client reads the error text. The status code is still known.
            body = b""
            self.close()
        result = LXDResponse(resp.status, dict(resp.getheaders()), body, size=size, sha256=sha.hexdigest() if sink is not None else "")
        if resp.will_close or send_failed or self._conn is None:
            self.close()
        else:
            self._proven = True
            self._used_at = time.monotonic()
        return result

    def request(
        self,
        method: str,
        path: str,
        query: dict[str, t.Any] | None = None,
        body: t.Any = None,
        headers: dict[str, str] | None = None,
        raw: bytes | t.IO[bytes] | ChainedReader | None = None,
        timeout: float | None = None,
        sink: t.IO[bytes] | None = None,
        deadline: float | None = None,
        floor: float = MIN_ATTEMPT_SECONDS,
    ) -> LXDResponse:
        """Send one request and return the response. HTTP errors raise L(LXDClientError).

        A GET or a HEAD goes again on a new connection after a connection error.
        Any other method goes only on a connection that already gave an answer, and never goes twice.
        O(raw) can be an open file or a L(ChainedReader); it is sent in chunks with its length.
        O(sink) receives the body of a successful answer in chunks (see L(_exchange)).

        All attempts of one request share one deadline, so a server that accepts a connection and then sends nothing
        holds the request for O(timeout) seconds once, and not once for each attempt. The first attempt gets O(timeout)
        as its socket timeout (the connect, the TLS handshake, each read or send). A retry gets the time that is left,
        but not less than MIN_ATTEMPT_SECONDS and not more than O(timeout), and no retry starts when its pause would end
        after the deadline. A connection that breaks at once is far from the deadline, so it gets all its retries.
        The socket timeout is the longest silence, not the length of a transfer: a large file that keeps coming, or
        going, is not cut. A download into O(sink) that breaks moves the deadline to O(timeout) seconds after its last
        piece, so that a long download still starts again.
        O(deadline) (a time.monotonic() value) is the deadline of a larger step, for example a wait: the socket timeout
        of each attempt is then the time that is left, but not less than O(floor). The small GET before a write shares it.
        O(floor) is 0 for a step whose last attempt belongs to a later part of it (the join of C(lxd_cluster)): such
        a request ends at the deadline, and sends nothing when no time is left.
        """
        target = path
        clean_query = {k: v for k, v in (query or {}).items() if v is not None}
        if clean_query:
            target += ("&" if "?" in target else "?") + urlencode(clean_query)
        send_headers = dict(self.headers)
        send_headers.update(headers or {})
        data: t.Any = None
        if raw is not None:
            data = raw
            send_headers.setdefault("Content-Type", "application/octet-stream")
            length = _stream_length(raw)
            if length is not None:
                send_headers.setdefault("Content-Length", str(length))
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            send_headers.setdefault("Content-Type", "application/json")
        safe = method in SAFE_METHODS
        if not safe and not self._ready_for_write():
            # A small GET proves that the TLS handshake of the connection is complete on the server.
            self.close()
            self.request("GET", "/", deadline=deadline, floor=floor)
        started = time.monotonic()
        entry: dict[str, t.Any] = {"method": method, "path": path, "query": clean_query}
        attempts = SAFE_ATTEMPTS if safe else 1
        limit = self.timeout if timeout is None else timeout
        # Without a deadline of the caller, the request is the step: its attempts share the deadline of the request.
        own_deadline = deadline is None
        if deadline is None:
            deadline = started + limit
        for attempt in range(attempts):
            if own_deadline:
                attempt_timeout = limit if attempt == 0 else min(limit, max(MIN_ATTEMPT_SECONDS, deadline - time.monotonic()))
            else:
                attempt_timeout = max(floor, min(limit, deadline - time.monotonic()))
            self._streamed_at = None
            try:
                if attempt_timeout <= 0:
                    # Only with a floor of 0: the step has no time left, so nothing is sent.
                    entry["error"] = "not sent: no time left"
                    self.http_log.append(entry)
                    where = self.unix_socket or self.base
                    raise LXDClientError(f"Cannot reach LXD at {where}: timed out. No time was left, so the {method} request was not sent.")
                result = self._exchange(method, target, data, send_headers, attempt_timeout, sink=sink)
                break
            except _CONNECTION_ERRORS as exc:
                self.close()
                if own_deadline and sink is not None and self._streamed_at is not None:
                    # The server sent a part of the file in this attempt, so it did not stall for the whole time.
                    deadline = max(deadline, self._streamed_at + limit)
                # A certificate that does not verify stays wrong. Only a broken connection gets a retry, and only when
                # the pause before it ends before the deadline.
                in_time = time.monotonic() + attempt + 1 < deadline
                if attempt + 1 < attempts and in_time and not isinstance(exc, ssl.SSLCertVerificationError):
                    entry["retried"] = _exc_text(exc)
                    time.sleep(attempt + 1)
                    continue
                entry["error"] = _exc_text(exc)
                self.http_log.append(entry)
                where = self.unix_socket or self.base
                if safe:
                    raise LXDClientError(f"Cannot reach LXD at {where}: {_exc_text(exc)}") from exc
                detail = f"The connection to LXD at {where} broke after the {method} request was sent: {_exc_text(exc)}."
                raise LXDClientError(
                    f"{detail} LXD can have applied the change. Run the task again. The module reads the current state first.",
                    outcome_unknown=True,
                    detail=detail,
                ) from exc
        entry["status"] = result.status
        entry["seconds"] = round(time.monotonic() - started, 3)
        self.http_log.append(entry)
        if result.status >= 400:
            message = self._error_text(result)
            if method == "HEAD" and result.status != 404 and not result.body:
                # The GET for the error text belongs to the same request, so it gets the time that is left.
                text_timeout = min(limit, max(MIN_ATTEMPT_SECONDS, deadline - time.monotonic()))
                message = self._head_error_text(path, clean_query, target, send_headers, text_timeout, result.status) or message
            if result.status == 404:
                raise LXDNotFoundError(message, 404)
            raise LXDClientError(message, result.status)
        return result

    def _head_error_text(self, path: str, query: dict[str, t.Any], target: str, headers: dict[str, str], timeout: float, status: int) -> str | None:
        """Return the LXD error text of a failed HEAD, or C(None) when LXD does not give it.

        The answer to a HEAD has no body, so LXD 6.10.1 sends only the status code (for example 500 for the path
        C(/etc/hostname/x) in an instance). The same path goes again as a GET, which is also a read, and its error
        body holds the text. If the GET succeeds, its body is not read: it can be a large file.
        A 404 does not come here: L(head) explains it.
        """
        entry: dict[str, t.Any] = {"method": "GET", "path": path, "query": query, "reason": "error text of the failed HEAD"}
        try:
            result = self._exchange("GET", target, None, headers, timeout, error_only=True)
        except _CONNECTION_ERRORS as exc:
            self.close()
            entry["error"] = _exc_text(exc)
            self.http_log.append(entry)
            return None
        entry["status"] = result.status
        self.http_log.append(entry)
        if result.status != status:
            return None
        return self._error_text(result)

    @staticmethod
    def _error_text(result: LXDResponse) -> str:
        try:
            env = json.loads(result.body or b"{}")
            text = env.get("error") or ""
        except ValueError:
            text = to_text(result.body[:200], errors="surrogate_or_replace")
        return text or f"HTTP {result.status}"

    # ------------------------------------------------------------------
    # JSON API

    def get(self, path: str, query: dict[str, t.Any] | None = None, deadline: float | None = None) -> tuple[t.Any, str | None]:
        """GET a path. Return the metadata and the ETag. A 404 raises L(LXDNotFoundError).

        O(deadline) is the deadline of a larger step, as in L(request).
        """
        resp = self.request("GET", path, query=query, deadline=deadline)
        return resp.envelope.get("metadata"), resp.etag

    def get_or_none(self, path: str, query: dict[str, t.Any] | None = None, deadline: float | None = None) -> tuple[t.Any, str | None]:
        """GET a path. Return C((None, None)) on 404. O(deadline) is the deadline of a larger step, as in L(request).

        A 404 can also mean that the project or a parent object does not exist. A missing project
        raises L(LXDClientError), because it is almost always a wrong name in the task. A missing
        parent object (for example the instance of a file or a snapshot) adds a note.
        """
        try:
            return self.get(path, query, deadline=deadline)
        except LXDNotFoundError:
            self._explain_missing(path, query)
            return None, None

    def _explain_missing(self, path: str, query: dict[str, t.Any] | None) -> None:
        project = (query or {}).get("project")
        if project and project != "default":
            try:
                self.get(api_path("projects", project))
            except LXDNotFoundError as exc:
                raise LXDClientError(f'Project "{project}" does not exist. Check the project option.', 404) from exc
            except LXDClientError:
                pass  # For example a certificate that cannot read projects. Do not guess.
        parts = path.rstrip("/").split("/")
        parent_query = {"project": project} if project else None
        for end in range(4, len(parts)):
            parent = "/".join(parts[:end])
            try:
                self.get(parent, parent_query)
            except LXDNotFoundError:
                self.notes.append(f"{parent} does not exist, so {path} does not exist either.")
                return
            except LXDClientError:
                return

    def write(
        self,
        method: str,
        path: str,
        query: dict[str, t.Any] | None = None,
        body: t.Any = None,
        etag: str | None = None,
        headers: dict[str, str] | None = None,
        raw: bytes | t.IO[bytes] | ChainedReader | None = None,
        deadline: float | None = None,
        floor: float = MIN_ATTEMPT_SECONDS,
    ) -> t.Any:
        """Send a write and wait for its operation if it is async. Return the result metadata.

        With O(deadline) (a time.monotonic() value), the request and the wait together are one step that ends at it,
        see L(request) and L(wait_operation) for O(floor).
        """
        send_headers = dict(headers or {})
        if etag:
            send_headers["If-Match"] = etag
        resp = self.request(method, path, query=query, body=body, headers=send_headers, raw=raw, deadline=deadline, floor=floor)
        env = resp.envelope
        if env.get("type") == "async":
            return self.wait_operation(env.get("operation") or "", deadline=deadline, floor=floor)
        return env.get("metadata")

    def wait_operation(self, operation: str, deadline: float | None = None, floor: float = MIN_ATTEMPT_SECONDS) -> t.Any:
        """Wait for an operation. Return its metadata. A failed operation raises L(LXDClientError).

        The wait ends at its deadline, O(timeout) seconds from now. It asks LXD in slices. The socket timeout of a slice
        is the time that is left: a server that accepts the connection and then stalls the TLS handshake or sends no
        answer cannot hold the wait longer. Only an attempt that starts with less than MIN_ATTEMPT_SECONDS left still
        gets that long, so the wait can end that much after the deadline. That is also the last attempt after a broken
        connection, when the pause before it ends at the deadline.

        O(deadline) (a time.monotonic() value) replaces the deadline when the wait is a part of a larger step. With
        O(floor) 0, no attempt gets more than the time that is left, and the wait ends at the deadline: the caller
        then makes the last attempt of the step itself.
        """
        op_id = operation.rstrip("/").rsplit("/", 1)[-1]
        if not op_id:
            raise LXDClientError("LXD returned an async response without an operation")
        if deadline is None:
            deadline = time.monotonic() + self.timeout
        not_done = f"LXD operation {op_id} did not finish in {self.timeout} seconds."
        still_running = f"{not_done} It can still run on the server. Set a larger timeout, or run the task again when the operation is done."
        broke = False
        while True:
            left = deadline - time.monotonic()
            # The socket timeout is the time that is left. The slice of LXD ends WAIT_ANSWER_SECONDS before it, so that
            # the answer to a slice that ran out arrives as an answer and not as a read timeout.
            attempt_timeout = max(floor, min(WAIT_SLICE_SECONDS + WAIT_ANSWER_SECONDS, left))
            wait_slice = max(1, int(min(WAIT_SLICE_SECONDS, left, attempt_timeout - WAIT_ANSWER_SECONDS)))
            try:
                resp = self.request(
                    "GET",
                    api_path("operations", op_id, "wait"),
                    query={"timeout": wait_slice},
                    timeout=attempt_timeout,
                    deadline=deadline,
                    floor=floor,
                )
            except LXDNotFoundError as exc:
                if broke:
                    why = (
                        "It finished while the connection to LXD was broken, or LXD restarted and lost it. LXD keeps a "
                        "finished operation only for a short time. The module cannot tell whether it worked. Check the result, "
                        "then run the task again."
                    )
                else:
                    why = "LXD restarted, or another client deleted the operation. Run the task again. The module reads the current state first."
                lost = f"LXD does not know operation {op_id} any more ({exc.message})."
                raise LXDClientError(f"{lost} {why}", operation=op_id, outcome_unknown=True, detail=lost) from exc
            except LXDClientError as exc:
                stopping = _server_stopping(exc)
                if exc.status is not None and not _wait_expired(exc) and not stopping:
                    raise
                if exc.status is None or stopping:
                    # The connection broke, or LXD shuts down: wait until it is back.
                    broke = True
                # The wait slice ran out on the server (LXD answers 500 "context deadline exceeded"),
                # or the connection broke after the read retries. The operation can still run.
                last = f"The last error: {exc.message.rstrip('.')}."
                timed_out = LXDClientError(f"{still_running} {last}", operation=op_id, outcome_unknown=True, detail=f"{not_done} {last}")
                if time.monotonic() >= deadline:
                    raise timed_out from exc
                if exc.status is None or stopping:
                    # When this pause ends at the deadline, one last attempt follows, with the shortest socket timeout.
                    time.sleep(min(WAIT_RECONNECT_SECONDS, max(0.0, deadline - time.monotonic())))
                    if floor <= 0 and time.monotonic() >= deadline:
                        # With a floor of 0 no attempt can follow: the wait ends at the deadline, with the error that it has.
                        raise timed_out from exc
                continue
            meta = resp.envelope.get("metadata") or {}
            status = meta.get("status")
            if status == "Success":
                return meta.get("metadata")
            if status in ("Failure", "Cancelled"):
                raise LXDClientError(f"LXD operation {op_id} failed: {meta.get('err') or status}", operation=op_id)
            if time.monotonic() >= deadline:
                raise LXDClientError(still_running, operation=op_id, outcome_unknown=True, detail=not_done)

    # ------------------------------------------------------------------
    # Server

    def server(self) -> dict[str, t.Any]:
        """Return C(GET /1.0), read once per client."""
        if self._server is None:
            meta, _etag = self.get("/1.0")
            self._server = meta or {}
        return self._server

    def refresh_server(self) -> dict[str, t.Any]:
        """Read C(GET /1.0) again."""
        self._server = None
        return self.server()

    def missing_extensions(self, names: t.Iterable[str]) -> list[str]:
        """Return the extensions in O(names) that the server does not have."""
        have = set(self.server().get("api_extensions") or [])
        return [name for name in names if name not in have]

    def is_clustered(self) -> bool:
        """Return whether the server is part of a cluster."""
        return bool((self.server().get("environment") or {}).get("server_clustered"))

    def server_version(self) -> tuple[int, int, int]:
        """Return the server version as a tuple."""
        return parse_version((self.server().get("environment") or {}).get("server_version") or "")

    def ensure_trusted(self, trust_token: str | None, check_mode: bool = False) -> None:
        """Make sure that the server trusts this client. Use O(trust_token) once if it does not.

        A trust token works only once, so check mode never uses it.
        """
        if self.server().get("auth") == "trusted":
            return
        if trust_token and check_mode:
            raise LXDClientError(
                "The LXD server does not trust this client yet. The module uses trust_token only outside check mode, because a token works only once."
            )
        if trust_token:
            self.write("POST", "/1.0/certificates", body={"type": "client", "trust_token": trust_token})
            if self.refresh_server().get("auth") == "trusted":
                return
        raise LXDClientError("The LXD server does not trust this client")

    # ------------------------------------------------------------------
    # Raw files

    def download(self, path: str, query: dict[str, t.Any] | None = None) -> tuple[bytes, dict[str, str]]:
        """GET a raw file into memory. Return the bytes and the headers. Use L(download_to) for a large file."""
        resp = self.request("GET", path, query=query)
        return resp.body, resp.headers

    def download_to(self, path: str, sink: t.IO[bytes], query: dict[str, t.Any] | None = None) -> LXDResponse:
        """GET a raw file and stream it into O(sink). Return the response with its headers, size and SHA-256."""
        return self.request("GET", path, query=query, sink=sink)

    def head(self, path: str, query: dict[str, t.Any] | None = None) -> dict[str, str] | None:
        """HEAD a path. Return the headers, or C(None) on 404. A 404 is explained as in L(get_or_none).

        Any other error has the text that LXD gives for a GET of the same path (see L(_head_error_text)).
        """
        try:
            return self.request("HEAD", path, query=query).headers
        except LXDNotFoundError:
            self._explain_missing(path, query)
            return None
