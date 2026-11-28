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
import types
import typing as t

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils import _client
from ansible_collections.smcavoy.lxd.plugins.modules import lxd_cluster

TOKEN = base64.b64encode(json.dumps({"server_name": "n2", "fingerprint": "ab" * 32, "addresses": ["192.0.2.1:8443"], "secret": "s"}).encode()).decode()
ARGS = {"state": "joined", "server_name": "n2", "server_address": "192.0.2.2:8443", "cluster_token": TOKEN}
NOT_A_MEMBER = {"server_name": "", "enabled": False, "member_config": []}


class FakeConnection:
    """The connection that trusts the cluster certificate, to the in-memory LXD."""

    def __init__(self, lxd):
        self.lxd = lxd
        self.answer: t.Any = None

    def request(self, method, path, headers=None):
        self.answer = self.lxd.handle(method, path, None, headers or {})

    def getresponse(self):
        return types.SimpleNamespace(status=self.answer.status, read=lambda: self.answer.body)

    def close(self):
        pass


@pytest.fixture(params=["unix", "https"])
def server(request, lxd, monkeypatch):
    """A server that is not a cluster member, and whose join is an operation. The module reaches it in both ways."""
    lxd.async_writes = True
    lxd.add("/1.0/cluster", NOT_A_MEMBER)
    lxd.sleeps = []
    monkeypatch.setattr(lxd_cluster, "fetch_certificate", lambda address, fingerprint, timeout: "PEM")
    monkeypatch.setattr(lxd_cluster.ClusterModule, "cluster_connection", lambda self, pem: FakeConnection(lxd), raising=False)
    monkeypatch.setattr(_client.time, "sleep", lxd.sleeps.append)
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
