# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""A storage pool on a block device.

LXD 6.10.2 replaces C(source) after the create of such a pool: the ZFS pool name, the LVM volume group name, or the
UUID of the Btrfs file system. It keeps the device path in C(volatile.initial_source), and it refuses a change of
C(source) ("Pool source cannot be changed when not in pending state"). Before the fix, the second run of the task
that made the pool sent the device path again and failed.
"""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_storage_pool

from .fake_lxd import BTRFS_UUID

STORED = {
    "zfs": {"source": "p1", "volatile.initial_source": "/dev/sdb", "zfs.pool_name": "p1"},
    "lvm": {"source": "p1", "volatile.initial_source": "/dev/sdb", "lvm.vg_name": "p1"},
    "btrfs": {"source": BTRFS_UUID, "volatile.initial_source": "/dev/sdb"},
}


@pytest.fixture
def cluster(lxd):
    lxd.server_info["environment"]["server_clustered"] = True
    lxd.local_keys["storage-zfs"] = {"source", "size", "zfs.pool_name"}
    for name in ("n1", "n2"):
        lxd.add(f"/1.0/cluster/members/{name}", {"server_name": name, "status": "Online", "roles": [], "groups": ["default"], "config": {}})
    return lxd


@pytest.mark.parametrize("driver", ["zfs", "lvm", "btrfs"])
def test_second_run_with_the_block_device_makes_no_change(lxd, run, driver):
    args = {"name": "p1", "driver": driver, "config": {"source": "/dev/sdb"}}
    first = run(lxd_storage_pool, args)
    assert first["changed"] is True, first
    assert first["storage_pool"]["config"] == STORED[driver]
    writes = len(lxd.writes())
    for check_mode in (True, False):
        again = run(lxd_storage_pool, args, check_mode=check_mode, diff=True)
        assert again.get("failed") is not True, again
        assert again["changed"] is False
        assert again["diff"]["before"] == again["diff"]["after"]
        assert again["storage_pool"]["config"] == STORED[driver]
    assert len(lxd.writes()) == writes


@pytest.mark.parametrize("config_mode", ["merge", "exact"])
def test_block_device_with_another_change_keeps_the_stored_source(lxd, run, config_mode):
    run(lxd_storage_pool, {"name": "p1", "driver": "zfs", "config": {"source": "/dev/sdb"}})
    args = {"name": "p1", "config": {"source": "/dev/sdb", "rsync.bwlimit": "10MB"}, "config_mode": config_mode}
    result = run(lxd_storage_pool, args, diff=True)
    assert result["changed"] is True, result
    assert result["diff"]["after"]["config"]["source"] == "p1"
    assert lxd.get("/1.0/storage-pools/p1")["config"] == dict(STORED["zfs"], **{"rsync.bwlimit": "10MB"})
    assert run(lxd_storage_pool, args)["changed"] is False


@pytest.mark.parametrize("driver", ["zfs", "lvm", "btrfs"])
def test_the_stored_source_makes_no_change(lxd, run, driver):
    run(lxd_storage_pool, {"name": "p1", "driver": driver, "config": {"source": "/dev/sdb"}})
    result = run(lxd_storage_pool, {"name": "p1", "config": {"source": STORED[driver]["source"]}})
    assert result.get("failed") is not True, result
    assert result["changed"] is False


@pytest.mark.parametrize("driver", ["zfs", "lvm", "btrfs"])
def test_another_source_still_goes_to_lxd_and_lxd_refuses_it(lxd, run, driver):
    run(lxd_storage_pool, {"name": "p1", "driver": driver, "config": {"source": "/dev/sdb"}})
    args = {"name": "p1", "driver": driver, "config": {"source": "/dev/sdc"}}
    predicted = run(lxd_storage_pool, args, check_mode=True, diff=True)
    assert predicted["changed"] is True, predicted
    assert predicted["diff"]["after"]["config"]["source"] == "/dev/sdc"
    result = run(lxd_storage_pool, args)
    assert result.get("failed") is True, result
    assert "Pool source cannot be changed" in result["msg"]
    assert lxd.get("/1.0/storage-pools/p1")["config"] == STORED[driver]


def test_a_source_that_lxd_keeps_is_compared_as_before(lxd, run):
    # A dir pool keeps the path of the request. No volatile.initial_source takes part.
    args = {"name": "p1", "driver": "dir", "config": {"source": "/srv/pool"}}
    assert run(lxd_storage_pool, args)["changed"] is True
    assert lxd.get("/1.0/storage-pools/p1")["config"] == {"source": "/srv/pool"}
    assert run(lxd_storage_pool, args)["changed"] is False
    other = run(lxd_storage_pool, dict(args, config={"source": "/srv/other"}))
    assert other.get("failed") is True, other
    assert "Pool source cannot be changed" in other["msg"]


def test_cluster_members_with_their_block_devices_make_no_change(cluster, run):
    path = "/1.0/storage-pools/p1"
    cluster.add(path, {"name": "p1", "driver": "zfs", "description": "", "status": "Created", "config": {}, "locations": ["n1", "n2"]})
    members = {
        "n1": {"source": "p1", "zfs.pool_name": "p1", "volatile.initial_source": "/dev/sdb"},
        "n2": {"source": "p1", "zfs.pool_name": "p1", "volatile.initial_source": "/dev/sdc"},
    }
    cluster.member_config[cluster.key(path, None)] = {name: dict(keys) for name, keys in members.items()}
    args = {"name": "p1", "driver": "zfs", "member_config": {"n1": {"source": "/dev/sdb"}, "n2": {"source": "/dev/sdc"}}}
    result = run(lxd_storage_pool, args, diff=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"]
    assert cluster.writes() == []
    # The device of the other member is another source for this member.
    swapped = run(lxd_storage_pool, dict(args, member_config={"n1": {"source": "/dev/sdc"}}), check_mode=True, diff=True)
    assert swapped["changed"] is True, swapped
    assert swapped["diff"]["after"]["members"]["n1"]["source"] == "/dev/sdc"
    assert swapped["diff"]["after"]["members"]["n2"]["source"] == "p1"
