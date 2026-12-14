# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_cluster with state=joined when the connection breaks in the wait for the join operation.

A server that joins a cluster restarts its API and changes its certificate. The wait for the operation of the join
can then meet a broken connection, and a restarted LXD does not know the operation any more. Before the fix, the
module failed such a join although the server was a member.
"""

from __future__ import annotations

import base64
import json
import queue
import ssl
import time
import types
import typing as t

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils import _client
from ansible_collections.smcavoy.lxd.plugins.modules import lxd_cluster

CLUSTER_FINGERPRINT = "ab" * 32
TOKEN = base64.b64encode(
    json.dumps({"server_name": "n2", "fingerprint": CLUSTER_FINGERPRINT, "addresses": ["192.0.2.1:8443"], "secret": "s"}).encode()
).decode()
ARGS = {"state": "joined", "server_name": "n2", "server_address": "192.0.2.2:8443", "cluster_token": TOKEN}
NOT_A_MEMBER = {"server_name": "", "enabled": False, "member_config": []}


class FakeConnection:
    """The connection that trusts the cluster certificate, to the in-memory LXD."""

    def __init__(self, lxd):
        self.lxd = lxd
        self.answer: t.Any = None
        # The module sets the socket timeout of each attempt.
        self.timeout: float | None = None

    def request(self, method, path, headers=None):
        self.answer = self.lxd.handle(method, path, None, headers or {})

    def getresponse(self):
        return types.SimpleNamespace(status=self.answer.status, read=lambda: self.answer.body)

    def close(self):
        pass


def standalone(lxd, monkeypatch):
    """Make the fake a server that is not a cluster member, and whose join is an operation."""
    lxd.async_writes = True
    lxd.add("/1.0/cluster", NOT_A_MEMBER)
    lxd.sleeps = []
    monkeypatch.setattr(lxd_cluster, "fetch_certificate", lambda address, fingerprint, timeout: "PEM")
    monkeypatch.setattr(lxd_cluster.ClusterModule, "cluster_connection", lambda self, pem: FakeConnection(lxd), raising=False)
    monkeypatch.setattr(_client.time, "sleep", lxd.sleeps.append)


@pytest.fixture(params=["unix", "https"])
def server(request, lxd, monkeypatch):
    """A server that is not a cluster member, and whose join is an operation. The module reaches it in both ways."""
    standalone(lxd, monkeypatch)
    # Over HTTPS, the module reads the result on its own connection that trusts the cluster certificate.
    lxd.args = dict(ARGS, url="unix:/run/lxd-test.socket") if request.param == "unix" else dict(ARGS)
    return lxd


def restart(lxd, cluster=None, then=None):
    """Return what a restart of LXD does at a break: it forgets the operations. O(cluster) undoes the join."""

    def act():
        lxd.operations.clear()
        if cluster is not None:
            lxd.add("/1.0/cluster", cluster)
        if then is not None:
            then()

    return act


def test_join_without_a_break(server, run):
    result = run(lxd_cluster, server.args)
    assert result["changed"] is True, result
    assert result["cluster"]["server_name"] == "n2"
    assert not result.get("warnings")


def test_break_in_the_wait_of_a_join_that_worked(server, run):
    # All tries of the wait break. LXD is back after that, and does not know the operation any more.
    server.break_connection("GET", "/1.0/operations/", times=_client.SAFE_ATTEMPTS, then=restart(server))
    result = run(lxd_cluster, server.args)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["cluster"]["enabled"] is True and result["cluster"]["server_name"] == "n2"
    assert result["certificate"] == "PEM"
    assert any("The connection broke during the join" in str(w) and "does not know operation" in str(w) for w in result.get("warnings", [])), result
    # The join itself went once.
    assert [r[0] for r in server.writes()] == ["PUT"]


def test_break_in_the_wait_of_a_join_that_failed(server, run):
    server.break_connection("GET", "/1.0/operations/", times=_client.SAFE_ATTEMPTS, then=restart(server, NOT_A_MEMBER))
    result = run(lxd_cluster, server.args)
    assert result.get("failed") is True, result
    # The error of the join itself, then what the module saw.
    assert result["msg"].startswith("LXD does not know operation op1 any more"), result
    assert "the server is not a cluster member" in result["msg"]


def test_break_in_the_wait_and_the_server_has_another_name(server, run):
    other = {"server_name": "other", "enabled": True, "member_config": []}
    server.break_connection("GET", "/1.0/operations/", times=_client.SAFE_ATTEMPTS, then=restart(server, other))
    result = run(lxd_cluster, server.args)
    assert result.get("failed") is True, result
    assert result["msg"].startswith("LXD does not know operation op1 any more"), result
    assert "the server is a cluster member with the name other" in result["msg"]


def test_break_in_the_wait_and_in_the_first_reads_after_it(server, run):
    # The API of the server is still down for the first two reads of the cluster state.
    def api_down():
        server.break_connection("GET", "/1.0/cluster", times=_client.SAFE_ATTEMPTS - 1)

    server.break_connection("GET", "/1.0/operations/", times=1, then=restart(server, then=api_down))
    result = run(lxd_cluster, server.args)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["cluster"]["server_name"] == "n2"


def test_break_in_the_wait_and_the_server_stays_down(server, run):
    def api_down():
        server.break_connection("GET", "/1.0/cluster", times=100)

    server.break_connection("GET", "/1.0/operations/", times=_client.SAFE_ATTEMPTS, then=restart(server, then=api_down))
    result = run(lxd_cluster, server.args)
    assert result.get("failed") is True, result
    assert result["msg"].startswith("LXD does not know operation op1 any more"), result
    assert "The module could not check the result" in result["msg"]


# ----------------------------------------------------------------------
# The server presents the certificate of the cluster as soon as it joins. A task with server_cert or server_fingerprint
# trusts only the certificate that the server had before. Before the fix, each new connection in the wait for the join
# failed the certificate check until the timeout of the task, and only then the module read the result.


@pytest.fixture
def new_certificate(lxd, monkeypatch):
    """After the join request, the connection breaks, and the server presents the certificate of the cluster."""
    server = lxd
    standalone(server, monkeypatch)
    fake_exchange = _client.LXDClient._exchange
    server.presents = CLUSTER_FINGERPRINT

    def exchange(self, method, target, data, headers, timeout, sink=None, error_only=False):
        joined = any(sent[0] == "PUT" and sent[1] == "/1.0/cluster" for sent in server.writes())
        trusted = (vars(self)["_fingerprint"], *vars(self).get("_also_trusted", ()))
        if joined and server.presents not in trusted:
            raise ssl.SSLCertVerificationError("certificate verify failed: self-signed certificate")
        return fake_exchange(self, method, target, data, headers, timeout, sink=sink, error_only=error_only)

    monkeypatch.setattr(_client.LXDClient, "_exchange", exchange)
    return server


def pinned_args(tmp_path, how: str, timeout: int) -> dict[str, t.Any]:
    """Return the arguments of a join over HTTPS that trusts only the certificate of the server before the join."""
    args: dict[str, t.Any] = dict(ARGS, validate_certs=True, timeout=timeout)
    if how == "server_cert":
        cert = tmp_path / "server.crt"
        cert.write_text("PEM of the server before the join")
        args["server_cert"] = str(cert)
    else:
        args["server_fingerprint"] = "cd" * 32
    return args


@pytest.mark.parametrize("how", ["server_cert", "server_fingerprint"])
def test_join_with_a_pinned_certificate_does_not_wait_for_the_timeout(new_certificate, run, tmp_path, how):
    lxd = new_certificate
    result = run(lxd_cluster, pinned_args(tmp_path, how, timeout=3))
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["cluster"]["enabled"] is True and result["cluster"]["server_name"] == "n2"
    # Before: every wait failed the certificate check until the timeout, and the join ended with the warning of a broken connection.
    assert not result.get("warnings"), result
    assert lxd.sleeps == []
    waits = [sent for sent in lxd.requests if sent[0] == "GET" and "/1.0/operations/" in sent[1]]
    assert len(waits) == 1


class RefusedConnection:
    """A connection to a server whose certificate is not the one of the cluster."""

    def request(self, method, path, headers=None):
        raise ssl.SSLCertVerificationError("certificate verify failed: self-signed certificate")

    def close(self):
        pass


@pytest.mark.parametrize("how", ["server_cert", "server_fingerprint"])
def test_join_fails_when_the_server_presents_a_third_certificate_after_the_join(new_certificate, run, tmp_path, monkeypatch, how):
    # Not the certificate of the task, and not the one of the token: the module must not trust it.
    lxd = new_certificate
    lxd.presents = "ef" * 32
    monkeypatch.setattr(lxd_cluster.ClusterModule, "cluster_connection", lambda self, pem: RefusedConnection())
    result = run(lxd_cluster, pinned_args(tmp_path, how, timeout=1))
    assert result.get("failed") is True, result
    assert "certificate verify failed" in result["msg"]
    assert "The module could not check the result" in result["msg"]
    # No request reached the server after the join request.
    assert lxd.requests[-1][:2] == ("PUT", "/1.0/cluster")


# ----------------------------------------------------------------------
# A server that accepts each connection and then stalls the TLS handshake (seen live with a test TLS server behind a
# relay): with timeout 120 the task took 334 s. The wait ended 30 s after its deadline, and then each of the three
# reads of the cluster state ran into its own 60 s.


class Clock:
    """A monotonic clock that a sleep and a stalled connection move forward."""

    def __init__(self):
        self.now = 5000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class StalledConnection:
    """The connection for the read of the cluster state, to a server that stalls the TLS handshake until the socket timeout."""

    def __init__(self, clock, timeout, log):
        self.clock = clock
        # What cluster_connection() of the module sets for the timeout of the task.
        self.timeout = timeout
        self.log = log

    def request(self, method, path, headers=None):
        self.log.append(self.timeout)
        self.clock.now += self.timeout
        raise TimeoutError("_ssl.c:1012: The handshake operation timed out")

    def close(self):
        pass


@pytest.fixture
def stalled(lxd, monkeypatch):
    """After the join request, the server stalls each new connection. The fixture returns the server, with its clock."""
    standalone(lxd, monkeypatch)
    lxd.clock = Clock()
    lxd.check_timeouts = []
    lxd.wait_timeouts = []
    fake_exchange = _client.LXDClient._exchange

    def exchange(self, method, target, data, headers, timeout, sink=None, error_only=False):
        if any(sent[0] == "PUT" and sent[1] == "/1.0/cluster" for sent in lxd.writes()):
            # The wait for the operation, and over a unix socket also the read of the cluster state after it.
            (lxd.wait_timeouts if "/1.0/operations/" in target else lxd.check_timeouts).append(timeout)
            lxd.clock.now += timeout
            raise TimeoutError("_ssl.c:1012: The handshake operation timed out")
        return fake_exchange(self, method, target, data, headers, timeout, sink=sink, error_only=error_only)

    monkeypatch.setattr(_client.LXDClient, "_exchange", exchange)
    monkeypatch.setattr(_client.time, "monotonic", lxd.clock.monotonic)
    monkeypatch.setattr(_client.time, "sleep", lxd.clock.sleep)
    monkeypatch.setattr(
        lxd_cluster.ClusterModule,
        "cluster_connection",
        lambda self, pem: StalledConnection(lxd.clock, min(self.mod.client.timeout, 60), lxd.check_timeouts),
    )
    return lxd


def test_join_keeps_to_its_timeout_when_the_server_stalls_each_connection(stalled, run):
    start = stalled.clock.now
    result = run(lxd_cluster, dict(ARGS, timeout=120))
    assert result.get("failed") is True, result
    # The error of the wait, as before, then the error of the check.
    assert "did not finish in 120 seconds" in result["msg"]
    assert "The module could not check the result: cannot read the cluster state after the join" in result["msg"]
    assert "handshake operation timed out" in result["msg"]
    # The wait: 120 s. Before the first fix: 150 s.
    assert sum(stalled.wait_timeouts) <= 120, stalled.wait_timeouts
    # The read of the cluster state: one attempt of 10 s after the deadline of the join. Before the first fix: three
    # attempts of 60 s each. Before the second fix: one attempt of 60 s.
    assert stalled.check_timeouts == [_client.MIN_ATTEMPT_SECONDS]
    # The join as a whole ends 10 s after its timeout. Before the first fix: 334 s. Before the second fix: 180 s.
    assert stalled.clock.now - start <= 120 + _client.MIN_ATTEMPT_SECONDS


def test_join_with_a_short_timeout_keeps_to_it_when_the_server_stalls(stalled, run):
    start = stalled.clock.now
    result = run(lxd_cluster, dict(ARGS, timeout=3))
    assert result.get("failed") is True, result
    assert "did not finish in 3 seconds" in result["msg"]
    # The wait ends at the deadline of the join: the lower bound of one attempt belongs to the check. Before: 10 s.
    assert sum(stalled.wait_timeouts) <= 3, stalled.wait_timeouts
    assert stalled.check_timeouts == [_client.MIN_ATTEMPT_SECONDS]
    assert stalled.clock.now - start <= 3 + _client.MIN_ATTEMPT_SECONDS


def test_join_over_a_unix_socket_keeps_to_its_timeout_when_the_server_stalls(stalled, run):
    start = stalled.clock.now
    result = run(lxd_cluster, dict(ARGS, timeout=120, url="unix:/run/lxd-test.socket"))
    assert result.get("failed") is True, result
    assert "did not finish in 120 seconds" in result["msg"]
    assert "The module could not check the result: Cannot reach LXD" in result["msg"]
    # Over a unix socket the client reads the cluster state. Before: a request of its own, with three attempts of 120 s.
    assert stalled.check_timeouts == [_client.MIN_ATTEMPT_SECONDS]
    assert stalled.clock.now - start <= 120 + _client.MIN_ATTEMPT_SECONDS


class TimedConnection(FakeConnection):
    """The connection for the read of the cluster state. It records its socket timeout."""

    def __init__(self, lxd):
        super().__init__(lxd)
        self.log = lxd.check_timeouts

    def request(self, method, path, headers=None):
        self.log.append(self.timeout)
        super().request(method, path, headers)


@pytest.fixture
def slow_join(lxd, monkeypatch):
    """The answer to the wait for the join comes after O(lxd.join_seconds). The fixture returns the server, with its clock."""
    standalone(lxd, monkeypatch)
    lxd.clock = Clock()
    lxd.check_timeouts = []
    lxd.join_seconds = 0
    fake_exchange = _client.LXDClient._exchange

    def exchange(self, method, target, data, headers, timeout, sink=None, error_only=False):
        if "/1.0/operations/" in target:
            assert lxd.join_seconds < timeout
            lxd.clock.now += lxd.join_seconds
        return fake_exchange(self, method, target, data, headers, timeout, sink=sink, error_only=error_only)

    monkeypatch.setattr(_client.LXDClient, "_exchange", exchange)
    monkeypatch.setattr(_client.time, "monotonic", lxd.clock.monotonic)
    monkeypatch.setattr(_client.time, "sleep", lxd.clock.sleep)
    monkeypatch.setattr(lxd_cluster.ClusterModule, "cluster_connection", lambda self, pem: TimedConnection(lxd))
    return lxd


def test_check_after_a_quick_join_gets_the_same_time_as_before(slow_join, run):
    slow_join.join_seconds = 20
    result = run(lxd_cluster, dict(ARGS, timeout=600))
    assert result["changed"] is True, result
    assert slow_join.check_timeouts == [lxd_cluster.CHECK_SECONDS]


def test_check_after_a_join_that_ends_near_the_timeout_gets_the_rest_and_ten_seconds(slow_join, run):
    slow_join.join_seconds = 55
    result = run(lxd_cluster, dict(ARGS, timeout=60))
    assert result["changed"] is True, result
    assert not result.get("warnings")
    # 5 s are left of the join, and the check may end 10 s after the deadline. Before: 60 s, so 115 s for the join.
    assert slow_join.check_timeouts == [5 + _client.MIN_ATTEMPT_SECONDS]


def test_check_after_a_join_still_retries_a_connection_that_breaks_at_once(server, run, monkeypatch):
    # A server that restarts its API refuses or resets the connection at once. The retries and their pauses stay.
    connections = []

    def connection(self, pem):
        connections.append(FakeConnection(server))
        return connections[-1]

    def api_down():
        server.break_connection("GET", "/1.0/cluster", times=_client.SAFE_ATTEMPTS - 1)

    monkeypatch.setattr(lxd_cluster.ClusterModule, "cluster_connection", connection)
    server.break_connection("GET", "/1.0/operations/", times=1, then=restart(server, then=api_down))
    result = run(lxd_cluster, dict(server.args, timeout=3))
    assert result.get("failed") is not True, result
    assert result["cluster"]["server_name"] == "n2"
    if "url" not in server.args:
        # Over HTTPS: three connections for the read. Each gets the time that is left of the join and 10 s more.
        assert len(connections) == 3
        timeouts = [conn.timeout or 0 for conn in connections]
        assert all(3 < timeout <= 3 + _client.MIN_ATTEMPT_SECONDS for timeout in timeouts), timeouts


# ----------------------------------------------------------------------
# The read of the cluster certificate from the addresses of the join token. Before, the module asked one address
# after the other, and each had its own time (the timeout of the task, 30 s at most). A token with two addresses that
# stall and a third that answers took 60 s before the join started, and a token whose three addresses stall took 90 s.
# All addresses now share one deadline, and an address does not wait for the one before it.

STALLS_1, STALLS_2, REFUSES, ANSWERS = "192.0.2.11:8443", "192.0.2.12:8443", "192.0.2.13:8443", "192.0.2.21:8443"
# An address that presents another certificate than the one of the token.
OTHER_CERTIFICATE = "192.0.2.31:8443"
OTHER_FINGERPRINT = "cd" * 32


def token_for(addresses: list[str]) -> str:
    return base64.b64encode(json.dumps({"server_name": "n2", "fingerprint": CLUSTER_FINGERPRINT, "addresses": addresses, "secret": "s"}).encode()).decode()


class AddressClock(Clock):
    """A fake clock for the race of the token addresses: no thread runs, and no test waits in real time.

    A fetch runs at once when the module starts its thread, and its answer is ready after the delay that the fetch
    sets: the socket timeout for an address that stalls, none for one that answers or refuses. The wait of the module
    for an answer moves the clock to the first answer that is ready in its timeout, or to the end of the timeout.
    """

    def __init__(self):
        super().__init__()
        # The client of the module reads the real clock for its deadlines. The fake starts there and moves ahead only
        # by the waits of the race, which are at most the 2 s of a test.
        self.now = time.monotonic()
        self.delay = 0.0
        self.ready: list[tuple[float, int, t.Any]] = []
        self.order = 0

    def thread(self, target, args=(), daemon=None):
        class Started:
            def start(self):
                target(*args)

        return Started()

    def queue(self):
        clock = self

        class Answers:
            def put(self, item):
                clock.order += 1
                clock.ready.append((clock.now + clock.delay, clock.order, item))
                clock.delay = 0.0

            def get(self, timeout):
                clock.ready.sort(key=lambda entry: entry[:2])
                if clock.ready and clock.ready[0][0] <= clock.now + timeout:
                    at, _order, item = clock.ready.pop(0)
                    clock.now = max(clock.now, at)
                    return item
                clock.now += timeout
                raise queue.Empty

        return Answers()


@pytest.fixture
def members(lxd, monkeypatch):
    """A server that can join. The addresses of the token stall, refuse or answer. O(lxd.asked) lists (address, timeout).

    O(lxd.clock) is the fake clock of the module: the tests read the time that the address phase took from it.
    """
    standalone(lxd, monkeypatch)
    lxd.asked = []
    lxd.clock = clock = AddressClock()

    def fetch(address, fingerprint, timeout):
        lxd.asked.append((address, timeout))
        if address in (STALLS_1, STALLS_2):
            # No answer until the socket timeout.
            clock.delay = timeout
            return None
        if address == OTHER_CERTIFICATE:
            raise lxd_cluster.CertificateMismatch(OTHER_FINGERPRINT)
        return "PEM" if address == ANSWERS else None

    monkeypatch.setattr(lxd_cluster, "fetch_certificate", fetch)
    monkeypatch.setattr(lxd_cluster, "time", types.SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep))
    monkeypatch.setattr(lxd_cluster, "threading", types.SimpleNamespace(Thread=clock.thread))
    monkeypatch.setattr(lxd_cluster, "queue", types.SimpleNamespace(Queue=clock.queue, Empty=queue.Empty))
    return lxd


def join(run, lxd, addresses: list[str], timeout: int) -> tuple[dict[str, t.Any], float]:
    """Run the join with a token of O(addresses). Return the result and the seconds of the fake clock that it took."""
    start = lxd.clock.now
    result = run(lxd_cluster, dict(ARGS, cluster_token=token_for(addresses), timeout=timeout))
    return result, lxd.clock.now - start


def joined_through(lxd) -> str:
    """Return the cluster address of the join request."""
    return [sent[2]["cluster_address"] for sent in lxd.writes() if sent[1] == "/1.0/cluster"][0]


def test_an_address_that_answers_wins_when_the_addresses_before_it_stall(members, run):
    result, seconds = join(run, members, [STALLS_1, STALLS_2, ANSWERS], timeout=2)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert joined_through(members) == ANSWERS
    # Before: 2 s for each address that stalls, so 4 s. Now the third address starts after two thirds of a second.
    assert seconds == pytest.approx(2 / 3), seconds


def test_the_addresses_share_one_deadline_when_all_stall(members, run):
    result, seconds = join(run, members, [STALLS_1, STALLS_2, STALLS_1], timeout=1)
    assert result.get("failed") is True, result
    assert result["msg"] == "no address in cluster_token answers with the certificate of the token"
    # Before: 1 s for each address, so 3 s.
    assert seconds == pytest.approx(1), seconds
    # No address gets more than the time that is left.
    assert [address for address, _timeout in members.asked] == [STALLS_1, STALLS_2, STALLS_1]
    assert all(0 < timeout <= 1 for _address, timeout in members.asked), members.asked
    assert members.writes() == []


def test_the_first_address_is_used_alone_when_it_answers(members, run):
    result, seconds = join(run, members, [ANSWERS, STALLS_1, STALLS_2], timeout=30)
    assert result["changed"] is True, result
    assert joined_through(members) == ANSWERS
    # As before: no connection to another member.
    assert [address for address, _timeout in members.asked] == [ANSWERS]
    assert members.asked[0][1] == pytest.approx(30)
    assert seconds == 0, seconds


def test_the_next_address_is_asked_at_once_when_the_one_before_it_fails(members, run):
    result, seconds = join(run, members, [REFUSES, REFUSES, ANSWERS], timeout=30)
    assert result["changed"] is True, result
    assert joined_through(members) == ANSWERS
    assert [address for address, _timeout in members.asked] == [REFUSES, REFUSES, ANSWERS]
    assert seconds == 0, seconds


def test_join_fails_at_once_when_every_address_fails(members, run):
    result, seconds = join(run, members, [REFUSES, REFUSES], timeout=30)
    assert result.get("failed") is True, result
    assert result["msg"] == "no address in cluster_token answers with the certificate of the token"
    assert seconds == 0, seconds


MISMATCH_MESSAGE = (
    f"the certificate of cluster member {OTHER_CERTIFICATE} has the fingerprint {OTHER_FINGERPRINT}, not the fingerprint "
    f"{CLUSTER_FINGERPRINT} of cluster_token. The module stops here, as lxd init does, and tries no other address of the token"
)


def test_join_stops_at_the_first_address_with_another_certificate(members, run):
    # Before: the module asked the next address and joined through it, as for an address that does not answer.
    result, seconds = join(run, members, [OTHER_CERTIFICATE, ANSWERS], timeout=30)
    assert result.get("failed") is True, result
    assert result["msg"] == MISMATCH_MESSAGE
    assert [address for address, _timeout in members.asked] == [OTHER_CERTIFICATE]
    assert members.writes() == []
    assert seconds == 0, seconds


def test_join_stops_at_a_later_address_with_another_certificate(members, run):
    result, _seconds = join(run, members, [REFUSES, OTHER_CERTIFICATE, ANSWERS], timeout=30)
    assert result.get("failed") is True, result
    assert result["msg"] == MISMATCH_MESSAGE
    assert [address for address, _timeout in members.asked] == [REFUSES, OTHER_CERTIFICATE]
    assert members.writes() == []


def test_join_goes_on_after_a_refused_address(members, run):
    result, _seconds = join(run, members, [REFUSES, ANSWERS, OTHER_CERTIFICATE], timeout=30)
    assert result["changed"] is True, result
    assert joined_through(members) == ANSWERS
    assert [address for address, _timeout in members.asked] == [REFUSES, ANSWERS]


class FakeTLS:
    """A connection whose TLS handshake presents O(der) as the server certificate."""

    def __init__(self, der: bytes):
        self.der = der

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def settimeout(self, value):
        pass

    def wrap_socket(self, raw, server_hostname=None):
        return self

    def getpeercert(self, binary_form=False):
        return self.der


@pytest.mark.parametrize("matches", [True, False])
def test_fetch_certificate_compares_the_fingerprint(monkeypatch, matches):
    der = b"a certificate"
    tls = FakeTLS(der)
    monkeypatch.setattr(lxd_cluster.socket, "create_connection", lambda address, timeout: tls)
    monkeypatch.setattr(lxd_cluster.ssl, "create_default_context", lambda: tls)
    got = lxd_cluster.hashlib.sha256(der).hexdigest()
    if matches:
        assert lxd_cluster.fetch_certificate("192.0.2.1:8443", got.upper(), 5) == ssl.DER_cert_to_PEM_cert(der)
    else:
        with pytest.raises(lxd_cluster.CertificateMismatch) as error:
            lxd_cluster.fetch_certificate("192.0.2.1:8443", CLUSTER_FINGERPRINT, 5)
        assert error.value.fingerprint == got
