# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_network_load_balancer: the unspecified listen address."""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_network_load_balancer

BALANCERS = "/1.0/networks/ovn1/load-balancers"


def add_ovn(lxd) -> None:
    lxd.add("/1.0/networks/ovn1", {"name": "ovn1", "type": "ovn", "managed": True, "status": "Created", "description": "", "config": {}})


@pytest.mark.parametrize("address", ["0.0.0.0", "::", "0:0:0:0:0:0:0:0", " 0.0.0.0 "])
@pytest.mark.parametrize("state", ["present", "absent"])
def test_load_balancer_refuses_the_unspecified_listen_address(lxd, run, address, state):
    # LXD reads 0.0.0.0 and :: as "allocate a listen address", so the load balancer never has the address of the task
    # and each run would ask for one more.
    add_ovn(lxd)
    del lxd.requests[:]
    result = run(lxd_network_load_balancer, {"network": "ovn1", "listen_address": address, "state": state})
    assert result.get("failed") is True, result
    assert "listen_address" in result["msg"] and "unspecified address" in result["msg"]
    assert "allocate" in result["msg"]
    # Before: the module sent the create.
    assert lxd.writes() == []
    assert lxd.children(BALANCERS, None) == []


def test_load_balancer_takes_another_listen_address(lxd, run):
    add_ovn(lxd)
    result = run(lxd_network_load_balancer, {"network": "ovn1", "listen_address": "192.0.2.150"})
    assert result["changed"] is True, result
    assert lxd.get(f"{BALANCERS}/192.0.2.150") is not None
