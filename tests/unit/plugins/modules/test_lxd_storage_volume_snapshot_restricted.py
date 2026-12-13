# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_storage_volume_snapshot with a restricted client certificate.

LXD 6.10.2 and 6.10.3 refuse each direct read, change, and delete of a volume snapshot for such a certificate, with
HTTP 500. The create and the restore work. The list of the custom volumes of the pool holds each snapshot as a volume
with the name <volume>/<snapshot>, without the expiry. Before the fix, each state of the module failed at its first read.
"""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_storage_volume_snapshot

POOL = "/1.0/storage-pools/p1"
VOLUMES = POOL + "/volumes/custom"
VOLUME = VOLUMES + "/v1"
SNAPSHOT = VOLUME + "/snapshots/s1"
ARGS = {"pool": "p1", "volume": "v1", "name": "s1"}
NEVER = "0001-01-01T00:00:00Z"
LATER = "2099-01-01T00:00:00Z"
REFUSAL = 'No entitlements can be granted against entities of type "storage_volume_snapshot"'
LIMIT = "LXD refuses each direct read, change, and delete of a volume snapshot for a restricted client certificate."
EXPIRY_WARNING = "LXD does not show the expiry of a volume snapshot to a restricted client certificate."


def add_volume(lxd, project=None):
    lxd.add(POOL, {"name": "p1", "driver": "dir", "config": {}, "description": ""}, project)
    lxd.add(VOLUME, {"name": "v1", "type": "custom", "content_type": "filesystem", "config": {}, "description": "data"}, project)


@pytest.fixture
def restricted(lxd):
    """An LXD server with the volume v1 in the pool p1. The caller is a restricted client certificate."""
    add_volume(lxd)
    lxd.restricted_certificate = True
    return lxd


def add_snapshot(lxd, description="", expires_at=NEVER):
    lxd.add(SNAPSHOT, {"name": "s1", "description": description, "content_type": "filesystem", "expires_at": expires_at, "config": {}})


def direct_reads(lxd):
    """Return the reads of the snapshot itself, which LXD refuses."""
    return [request for request in lxd.requests if request[0] == "GET" and request[1].split("?")[0] == SNAPSHOT]


def warnings(result):
    return [str(warning) for warning in result.get("warnings", [])]


def test_the_fake_server_refuses_like_lxd(restricted):
    # The texts are the answers of LXD 6.10.3 to a restricted client certificate.
    for method, path, text in [
        ("GET", SNAPSHOT, 'Cannot check permissions for entity type "storage_volume_snapshot" and entitlement "can_view": ' + REFUSAL),
        ("GET", VOLUME + "/snapshots", 'Cannot get a permission checker for entity type "storage_volume_snapshot" and entitlement "can_view": ' + REFUSAL),
        ("PUT", SNAPSHOT, 'Cannot check permissions for entity type "storage_volume_snapshot" and entitlement "can_edit": ' + REFUSAL),
        ("PATCH", SNAPSHOT, 'Cannot check permissions for entity type "storage_volume_snapshot" and entitlement "can_edit": ' + REFUSAL),
        ("POST", SNAPSHOT, 'Cannot check permissions for entity type "storage_volume_snapshot" and entitlement "can_edit": ' + REFUSAL),
        ("DELETE", SNAPSHOT, 'Cannot check permissions for entity type "storage_volume_snapshot" and entitlement "can_delete": ' + REFUSAL),
    ]:
        answer = restricted.handle(method, path, None, {})
        assert (answer.status, answer.envelope["error"]) == (500, text)


def test_the_fake_server_lists_a_snapshot_as_a_volume(restricted):
    add_snapshot(restricted, description="first", expires_at=LATER)
    listed = restricted.handle("GET", VOLUMES + "?recursion=1", None, {}).envelope["metadata"]
    assert [item["name"] for item in listed] == ["v1", "v1/s1"]
    # As LXD 6.10.3: the keys of a volume, and no expiry.
    assert listed[1] == {
        "name": "v1/s1",
        "description": "first",
        "content_type": "filesystem",
        "config": {},
        "type": "custom",
        "location": "none",
        "pool": "p1",
        "project": "default",
        "used_by": [],
    }
    assert restricted.handle("GET", VOLUMES, None, {}).envelope["metadata"] == [VOLUME, SNAPSHOT]
    only = restricted.handle("GET", VOLUMES + "?recursion=1&filter=name+eq+v1%2Fs1", None, {}).envelope["metadata"]
    assert [item["name"] for item in only] == ["v1/s1"]
    assert restricted.handle("GET", VOLUMES + "?recursion=1&filter=name+eq+v1%2Fnone", None, {}).envelope["metadata"] == []


def test_present_creates_the_snapshot_and_a_second_run_makes_no_change(restricted, run):
    result = run(lxd_storage_volume_snapshot, dict(ARGS, description="first"))
    # Before: failed with the HTTP 500 text of LXD, and no snapshot.
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.get(SNAPSHOT)["description"] == "first"
    assert [(method, target.split("?")[0]) for method, target, _body in restricted.writes()] == [("POST", VOLUME + "/snapshots")]
    # The snapshot of the result comes from the list of the volumes: the name of the snapshot alone, no key of a volume,
    # and no expiry, because LXD does not show it there.
    assert result["snapshot"] == {"name": "s1", "description": "first", "config": {}}
    # The module asks for the direct read one time. The read after the create goes to the list.
    assert len(direct_reads(restricted)) == 1
    assert ("GET", VOLUMES + "?recursion=1&filter=name+eq+v1%2Fs1", None) in restricted.requests

    writes = len(restricted.writes())
    result = run(lxd_storage_volume_snapshot, dict(ARGS, description="first"), diff=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["diff"] == {"before": {"description": "first"}, "after": {"description": "first"}}
    assert warnings(result) == []
    assert len(restricted.writes()) == writes


def test_present_in_check_mode_predicts_the_create(restricted, run):
    result = run(lxd_storage_volume_snapshot, ARGS, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.get(SNAPSHOT) is None
    assert restricted.writes() == []


def test_present_sets_the_expiry_when_it_creates_the_snapshot(restricted, run):
    result = run(lxd_storage_volume_snapshot, dict(ARGS, expires_at=LATER))
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.writes()[-1][2]["expires_at"] == LATER
    assert restricted.get(SNAPSHOT)["expires_at"] == LATER
    assert warnings(result) == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_the_expiry_of_an_existing_snapshot_gets_a_warning_and_no_change(restricted, run, check_mode):
    # LXD does not show the expiry, so the module cannot tell that the task wants another one.
    add_snapshot(restricted, expires_at=NEVER)
    result = run(lxd_storage_volume_snapshot, dict(ARGS, expires_at=LATER), check_mode=check_mode, diff=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["diff"] == {"before": {"description": ""}, "after": {"description": ""}}
    assert len([warning for warning in warnings(result) if EXPIRY_WARNING in warning]) == 1, result
    assert "expires_at" not in result["snapshot"]
    assert restricted.get(SNAPSHOT)["expires_at"] == NEVER
    assert restricted.writes() == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_another_description_of_an_existing_snapshot_fails_with_the_limit(restricted, run, check_mode):
    add_snapshot(restricted, description="old")
    result = run(lxd_storage_volume_snapshot, dict(ARGS, description="new"), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert result["msg"].startswith("Cannot change snapshot s1 of volume v1. " + LIMIT)
    assert 'LXD answered the read of the snapshot: Cannot check permissions for entity type "storage_volume_snapshot"' in result["msg"]
    assert REFUSAL in result["msg"]
    assert restricted.get(SNAPSHOT)["description"] == "old"
    # LXD refused the read, and it refuses the write for the same cause. The module sends no write, also outside check mode.
    assert restricted.writes() == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_restored_restores_the_volume(restricted, run, check_mode):
    add_snapshot(restricted)
    result = run(lxd_storage_volume_snapshot, dict(ARGS, state="restored"), check_mode=check_mode)
    # Before: failed with the HTTP 500 text of LXD, and no restore.
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["snapshot"]["name"] == "s1"
    if check_mode:
        assert restricted.writes() == []
    else:
        assert restricted.writes() == [("PUT", VOLUME, {"config": {}, "description": "data", "restore": "s1"})]


@pytest.mark.parametrize("check_mode", [False, True])
def test_restored_fails_for_a_snapshot_that_does_not_exist(restricted, run, check_mode):
    result = run(lxd_storage_volume_snapshot, dict(ARGS, state="restored"), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert result["msg"] == "snapshot s1 of volume v1 not found"
    assert restricted.writes() == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_absent_makes_no_change_for_a_snapshot_that_does_not_exist(restricted, run, check_mode):
    result = run(lxd_storage_volume_snapshot, dict(ARGS, state="absent"), check_mode=check_mode)
    # Before: failed with the HTTP 500 text of LXD.
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["snapshot"] is None
    assert restricted.writes() == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_absent_fails_with_the_limit_for_a_snapshot_that_exists(restricted, run, check_mode):
    add_snapshot(restricted)
    result = run(lxd_storage_volume_snapshot, dict(ARGS, state="absent"), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert result["msg"].startswith("Cannot delete snapshot s1 of volume v1. " + LIMIT)
    assert "Use an identity that gets its permissions from a group, or a client certificate that is not restricted." in result["msg"]
    assert REFUSAL in result["msg"]
    assert restricted.get(SNAPSHOT) is not None
    assert restricted.writes() == []


def test_a_volume_or_a_pool_that_does_not_exist(restricted, run):
    result = run(lxd_storage_volume_snapshot, {"pool": "p1", "volume": "gone", "name": "s1"})
    assert result.get("failed") is True, result
    assert result["msg"] == "storage volume gone not found in pool p1"

    result = run(lxd_storage_volume_snapshot, {"pool": "nopool", "volume": "v1", "name": "s1", "state": "absent"})
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert restricted.writes() == []


def test_a_project_of_the_task_goes_into_each_request(restricted, run):
    restricted.add("/1.0/projects/lab", {"name": "lab", "description": "", "config": {}})
    add_volume(restricted, "lab")
    del restricted.requests[:]
    result = run(lxd_storage_volume_snapshot, dict(ARGS, project="lab"))
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.get(SNAPSHOT, "lab") is not None
    assert restricted.get(SNAPSHOT) is None
    assert ("GET", VOLUMES + "?project=lab&recursion=1&filter=name+eq+v1%2Fs1", None) in restricted.requests


def test_a_name_that_is_not_plain_gets_no_filter(restricted, run):
    # The module does not put a name with other characters into a filter. It finds the snapshot in the whole list.
    restricted.add(VOLUME + "/snapshots/a=b", {"name": "a=b", "description": "", "content_type": "filesystem", "expires_at": NEVER, "config": {}})
    add_snapshot(restricted)
    del restricted.requests[:]
    result = run(lxd_storage_volume_snapshot, {"pool": "p1", "volume": "v1", "name": "a=b"})
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["snapshot"]["name"] == "a=b"
    assert ("GET", VOLUMES + "?recursion=1", None) in restricted.requests


def test_a_cluster_member_of_the_task_goes_into_the_list_request(restricted, run):
    restricted.server_info["environment"]["server_clustered"] = True
    add_snapshot(restricted)
    del restricted.requests[:]
    result = run(lxd_storage_volume_snapshot, dict(ARGS, target="n1"))
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert ("GET", VOLUMES + "?target=n1&recursion=1&filter=name+eq+v1%2Fs1", None) in restricted.requests


def test_another_error_of_the_read_still_fails(restricted, run):
    # Only the refusal for the entity type takes the read to the list of the volumes.
    original = restricted.handle

    def broken(method, target, data, headers):
        if method == "GET" and target.split("?")[0] == SNAPSHOT:
            return restricted.error(500, "Failed to load the snapshot")
        return original(method, target, data, headers)

    restricted.handle = broken
    result = run(lxd_storage_volume_snapshot, ARGS)
    assert result.get("failed") is True, result
    assert result["msg"] == "Failed to load the snapshot"
    assert restricted.writes() == []
    assert not [request for request in restricted.requests if "recursion=1" in request[1]]


def test_an_identity_that_is_not_restricted_reads_the_snapshot_itself(restricted, run):
    restricted.restricted_certificate = False
    add_snapshot(restricted, description="old")
    result = run(lxd_storage_volume_snapshot, dict(ARGS, description="new", expires_at=LATER), diff=True)
    assert result["changed"] is True, result
    assert result["diff"] == {"before": {"description": "old", "expires_at": NEVER}, "after": {"description": "new", "expires_at": LATER}}
    assert restricted.get(SNAPSHOT)["description"] == "new"
    assert restricted.get(SNAPSHOT)["expires_at"] == LATER
    assert not [request for request in restricted.requests if "recursion=1" in request[1]]

    result = run(lxd_storage_volume_snapshot, dict(ARGS, state="absent"))
    assert result["changed"] is True, result
    assert restricted.get(SNAPSHOT) is None
