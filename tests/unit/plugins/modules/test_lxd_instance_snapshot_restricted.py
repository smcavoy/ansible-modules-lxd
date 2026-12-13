# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_instance_snapshot with a restricted client certificate.

LXD 6.10.2 and 6.10.3 refuse each direct read, change, and delete of an instance snapshot for such a certificate, with
HTTP 500. The create and the restore work, and the read of the instance with recursion=1 holds the snapshots. Before
the fix, each state of the module failed at its first read.
"""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_instance_snapshot

INSTANCE = "/1.0/instances/web"
SNAPSHOT = INSTANCE + "/snapshots/s1"
ARGS = {"instance": "web", "name": "s1"}
NEVER = "0001-01-01T00:00:00Z"
LATER = "2099-01-01T00:00:00Z"
REFUSAL = 'No entitlements can be granted against entities of type "instance_snapshot"'
LIMIT = "LXD refuses each direct read, change, and delete of an instance snapshot for a restricted client certificate."


@pytest.fixture
def restricted(lxd):
    """An LXD server with the instance web. The caller is a restricted client certificate."""
    lxd.add(INSTANCE, {"name": "web", "type": "container", "status": "Stopped", "config": {}, "devices": {}, "profiles": ["default"]})
    lxd.restricted_certificate = True
    return lxd


def add_snapshot(lxd, expires_at=NEVER):
    lxd.add(SNAPSHOT, {"name": "s1", "stateful": False, "expires_at": expires_at, "config": {}})


def direct_reads(lxd):
    """Return the reads of the snapshot itself, which LXD refuses."""
    return [request for request in lxd.requests if request[0] == "GET" and request[1].split("?")[0] == SNAPSHOT]


def test_the_fake_server_refuses_like_lxd(restricted):
    # The texts are the answers of LXD 6.10.3 to a restricted client certificate.
    for method, path, text in [
        ("GET", SNAPSHOT, 'Cannot check permissions for entity type "instance_snapshot" and entitlement "can_view": ' + REFUSAL),
        ("GET", INSTANCE + "/snapshots", 'Cannot get a permission checker for entity type "instance_snapshot" and entitlement "can_view": ' + REFUSAL),
        ("PUT", SNAPSHOT, 'Cannot check permissions for entity type "instance_snapshot" and entitlement "can_edit": ' + REFUSAL),
        ("PATCH", SNAPSHOT, 'Cannot check permissions for entity type "instance_snapshot" and entitlement "can_edit": ' + REFUSAL),
        ("POST", SNAPSHOT, 'Cannot check permissions for entity type "instance_snapshot" and entitlement "can_edit": ' + REFUSAL),
        ("DELETE", SNAPSHOT, 'Cannot check permissions for entity type "instance_snapshot" and entitlement "can_delete": ' + REFUSAL),
    ]:
        answer = restricted.handle(method, path, None, {})
        assert (answer.status, answer.envelope["error"]) == (500, text)


def test_present_creates_the_snapshot_and_a_second_run_makes_no_change(restricted, run):
    result = run(lxd_instance_snapshot, ARGS)
    # Before: failed with the HTTP 500 text of LXD, and no snapshot.
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.get(SNAPSHOT) is not None
    assert [(method, target.split("?")[0]) for method, target, _body in restricted.writes()] == [("POST", INSTANCE + "/snapshots")]
    # The snapshot of the result comes from the read of the instance: LXD gives the size -1 there.
    assert result["snapshot"]["name"] == "s1"
    assert result["snapshot"]["size"] == -1
    # The module asks for the direct read one time. The read after the create goes to the instance.
    assert len(direct_reads(restricted)) == 1

    writes = len(restricted.writes())
    result = run(lxd_instance_snapshot, ARGS)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["snapshot"]["name"] == "s1"
    assert len(restricted.writes()) == writes


def test_present_in_check_mode_predicts_the_create(restricted, run):
    result = run(lxd_instance_snapshot, ARGS, check_mode=True, diff=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["diff"] == {"before": {}, "after": {"expires_at": NEVER}}
    assert restricted.get(SNAPSHOT) is None
    assert restricted.writes() == []


def test_present_sets_the_expiry_when_it_creates_the_snapshot(restricted, run):
    result = run(lxd_instance_snapshot, dict(ARGS, expires_at=LATER))
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.writes()[-1][2]["expires_at"] == LATER
    assert result["snapshot"]["expires_at"] == LATER

    writes = len(restricted.writes())
    result = run(lxd_instance_snapshot, dict(ARGS, expires_at="2099-01-01T01:00:00+01:00"))
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert len(restricted.writes()) == writes


@pytest.mark.parametrize("check_mode", [False, True])
def test_another_expiry_of_an_existing_snapshot_fails_with_the_limit(restricted, run, check_mode):
    add_snapshot(restricted)
    result = run(lxd_instance_snapshot, dict(ARGS, expires_at=LATER), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert result["msg"].startswith("Cannot change the expiry of snapshot s1 of instance web. " + LIMIT)
    assert REFUSAL in result["msg"]
    assert restricted.get(SNAPSHOT)["expires_at"] == NEVER
    # LXD refused the read, and it refuses the write for the same cause. The module sends no write, also outside check mode.
    assert restricted.writes() == []
    assert 'LXD answered the read of the snapshot: Cannot check permissions for entity type "instance_snapshot" and entitlement "can_view"' in result["msg"]


@pytest.mark.parametrize("check_mode", [False, True])
def test_restored_restores_the_instance(restricted, run, check_mode):
    add_snapshot(restricted)
    result = run(lxd_instance_snapshot, dict(ARGS, state="restored"), check_mode=check_mode)
    # Before: failed with the HTTP 500 text of LXD, and no restore.
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["snapshot"]["name"] == "s1"
    if check_mode:
        assert restricted.writes() == []
        assert restricted.restores == []
    else:
        assert restricted.writes() == [("PUT", INSTANCE, {"restore": "s1", "stateful": False})]
        assert restricted.restores == [("default", "web", "s1")]


@pytest.mark.parametrize("check_mode", [False, True])
def test_restored_fails_for_a_snapshot_that_does_not_exist(restricted, run, check_mode):
    result = run(lxd_instance_snapshot, dict(ARGS, state="restored"), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert result["msg"] == "snapshot s1 of instance web not found"
    assert restricted.writes() == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_absent_makes_no_change_for_a_snapshot_that_does_not_exist(restricted, run, check_mode):
    result = run(lxd_instance_snapshot, dict(ARGS, state="absent"), check_mode=check_mode)
    # Before: failed with the HTTP 500 text of LXD.
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["snapshot"] is None
    assert restricted.writes() == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_absent_fails_with_the_limit_for_a_snapshot_that_exists(restricted, run, check_mode):
    add_snapshot(restricted)
    result = run(lxd_instance_snapshot, dict(ARGS, state="absent"), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert result["msg"].startswith("Cannot delete snapshot s1 of instance web. " + LIMIT)
    assert "Use an identity that gets its permissions from a group, or a client certificate that is not restricted." in result["msg"]
    assert REFUSAL in result["msg"]
    assert restricted.get(SNAPSHOT) is not None
    assert restricted.writes() == []
    assert 'LXD answered the read of the snapshot: Cannot check permissions for entity type "instance_snapshot" and entitlement "can_view"' in result["msg"]


def test_an_instance_that_does_not_exist(restricted, run):
    result = run(lxd_instance_snapshot, {"instance": "gone", "name": "s1"})
    assert result.get("failed") is True, result
    assert result["msg"] == "instance gone not found"

    result = run(lxd_instance_snapshot, {"instance": "gone", "name": "s1", "state": "absent"})
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    note = "/1.0/instances/gone does not exist, so /1.0/instances/gone/snapshots/s1 does not exist either."
    assert any(note in str(warning) for warning in result.get("warnings", [])), result
    assert restricted.writes() == []


def test_a_project_of_the_task_goes_into_each_request(restricted, run):
    restricted.add("/1.0/projects/lab", {"name": "lab", "description": "", "config": {}})
    restricted.add(INSTANCE, {"name": "web", "type": "container", "status": "Stopped", "config": {}, "devices": {}, "profiles": ["default"]}, "lab")
    del restricted.requests[:]
    result = run(lxd_instance_snapshot, dict(ARGS, project="lab"))
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.get(SNAPSHOT, "lab") is not None
    assert restricted.get(SNAPSHOT) is None
    # The read of the instance that replaces the refused read has the project and recursion=1.
    assert ("GET", INSTANCE + "?project=lab&recursion=1", None) in restricted.requests


def test_a_create_that_another_client_made_first_makes_no_change(restricted, run):
    # The snapshot appears between the read and the create. LXD then refuses the create: the snapshot already exists.
    original = restricted.on_post
    raced: list[bool] = []

    def post_after_another_writer(path, query, project, body, headers):
        if not raced:
            raced.append(True)
            add_snapshot(restricted)
        return original(path, query, project, body, headers)

    restricted.on_post = post_after_another_writer
    result = run(lxd_instance_snapshot, ARGS)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["snapshot"]["name"] == "s1"
    # The second run of the module does not ask for the direct read again.
    assert len(direct_reads(restricted)) == 1


def test_another_error_of_the_read_still_fails(restricted, run):
    # Only the refusal for the entity type takes the read through the instance.
    original = restricted.handle

    def broken(method, target, data, headers):
        if method == "GET" and target.split("?")[0] == SNAPSHOT:
            return restricted.error(500, "Failed to load the snapshot")
        return original(method, target, data, headers)

    restricted.handle = broken
    result = run(lxd_instance_snapshot, ARGS)
    assert result.get("failed") is True, result
    assert result["msg"] == "Failed to load the snapshot"
    assert restricted.writes() == []
    assert not [request for request in restricted.requests if "recursion=1" in request[1]]


def test_an_identity_that_is_not_restricted_reads_the_snapshot_itself(restricted, run):
    restricted.restricted_certificate = False
    add_snapshot(restricted)
    result = run(lxd_instance_snapshot, dict(ARGS, expires_at=LATER))
    assert result["changed"] is True, result
    assert restricted.get(SNAPSHOT)["expires_at"] == LATER
    assert not [request for request in restricted.requests if "recursion=1" in request[1]]

    result = run(lxd_instance_snapshot, dict(ARGS, state="absent"))
    assert result["changed"] is True, result
    assert restricted.get(SNAPSHOT) is None
