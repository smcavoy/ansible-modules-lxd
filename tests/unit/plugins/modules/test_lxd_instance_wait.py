# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_instance wait_for keeps to wait_timeout when a read of the state starts just before it (issue 63)."""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils import _client
from ansible_collections.smcavoy.lxd.plugins.modules import lxd_instance

PATH = "/1.0/instances/web"
WAIT_TIMEOUT = 30
ARGS = {"name": "web", "state": "started", "wait_for": [{"type": "ipv4"}], "wait_timeout": WAIT_TIMEOUT, "timeout": 60}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def slow(lxd, monkeypatch):
    """A running instance that never gets an address. A read of its state that starts 2 s or less before the end of the
    wait stalls for its whole socket timeout. The fixture returns the server with its clock and the stalled reads."""
    lxd.add(PATH, {"name": "web", "type": "container", "status": "Running", "config": {}, "devices": {}, "profiles": ["default"]})
    lxd.clock = Clock()
    lxd.stalls = []
    end = lxd.clock.now + WAIT_TIMEOUT
    exchange = _client.LXDClient._exchange

    def slow_exchange(self, method, target, data, headers, timeout, sink=None, error_only=False):
        if method == "GET" and target.split("?")[0] == PATH + "/state":
            if end - lxd.clock.now <= 2:
                lxd.stalls.append(timeout)
                lxd.clock.now += timeout
                raise TimeoutError("The read operation timed out")
            lxd.clock.now += 1
        return exchange(self, method, target, data, headers, timeout, sink=sink, error_only=error_only)

    monkeypatch.setattr(_client.LXDClient, "_exchange", slow_exchange)
    monkeypatch.setattr(_client.time, "monotonic", lxd.clock.monotonic)
    monkeypatch.setattr(_client.time, "sleep", lxd.clock.sleep)
    return lxd


def test_a_read_that_starts_just_before_wait_timeout_ends_soon_after_it(slow, run):
    start = slow.clock.now
    result = run(lxd_instance, ARGS)
    assert result.get("failed") is True, result
    assert "did not reach ipv4 in 30 seconds" in result["msg"]
    # One attempt with the lower bound of the client, and no retry after the deadline. Before: three attempts of 60 s.
    assert slow.stalls == [_client.MIN_ATTEMPT_SECONDS]
    # The task ends at most one lower bound after wait_timeout. Before: about 210 s after the start.
    assert slow.clock.now - start <= WAIT_TIMEOUT + _client.MIN_ATTEMPT_SECONDS
