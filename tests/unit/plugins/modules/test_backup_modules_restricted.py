# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_instance_backup and lxd_storage_volume_backup with a restricted client certificate.

LXD 6.10.1 and 6.10.3 refuse each direct read and delete of a backup for such a certificate, with HTTP 500. The create
works. The read of the instance with recursion=1 holds the instance backups; LXD shows a volume backup nowhere. Before
the fix, each state of both modules failed at its first read.
"""

from __future__ import annotations

import os

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_instance_backup, lxd_storage_volume_backup

INSTANCE = "/1.0/instances/web"
IBACKUP = INSTANCE + "/backups/b1"
IARGS = {"instance": "web", "name": "b1"}
VOLUME = "/1.0/storage-pools/p1/volumes/custom/v1"
VBACKUP = VOLUME + "/backups/b1"
VARGS = {"pool": "p1", "volume": "v1", "name": "b1"}
LATER = "2099-01-01T00:00:00Z"
ILIMIT = "LXD refuses each direct read and delete of an instance backup for a restricted client certificate"
VLIMIT = "LXD refuses each read, delete, and download of a volume backup for a restricted client certificate"


def refusal(entity_type, entitlement, one=True):
    start = "Cannot check permissions" if one else "Cannot get a permission checker"
    return f'{start} for entity type "{entity_type}" and entitlement "{entitlement}": No entitlements can be granted against entities of type "{entity_type}"'


@pytest.fixture
def restricted(lxd):
    """An LXD server with the instance web and the volume v1. The caller is a restricted client certificate."""
    lxd.add(INSTANCE, {"name": "web", "type": "container", "status": "Stopped", "config": {}, "devices": {}, "profiles": ["default"]})
    lxd.add("/1.0/storage-pools/p1", {"name": "p1", "driver": "dir", "config": {}})
    lxd.add(VOLUME, {"name": "v1", "type": "custom", "config": {}})
    lxd.restricted_certificate = True
    return lxd


def add_backup(lxd, path, only_key):
    lxd.add(path, {"name": "b1", "created_at": "2026-12-13T00:00:00Z", "expires_at": LATER, only_key: False, "optimized_storage": False})


def leftovers(folder):
    return [name for name in os.listdir(folder) if name.startswith(".lxd-backup-")]


def test_the_fake_server_refuses_like_lxd(restricted):
    # The texts are the answers of LXD 6.10.3 to a restricted client certificate.
    for method, path, text in [
        ("GET", IBACKUP, refusal("instance_backup", "can_view")),
        ("GET", INSTANCE + "/backups", refusal("instance_backup", "can_view", one=False)),
        ("DELETE", IBACKUP, refusal("instance_backup", "can_edit")),
        ("GET", VBACKUP, refusal("storage_volume_backup", "can_view")),
        ("GET", VOLUME + "/backups", refusal("storage_volume_backup", "can_view", one=False)),
        ("DELETE", VBACKUP, refusal("storage_volume_backup", "can_delete")),
        ("GET", VBACKUP + "/export", refusal("storage_volume_backup", "can_edit")),
    ]:
        answer = restricted.handle(method, path, None, {})
        assert (answer.status, answer.envelope["error"]) == (500, text), (method, path)


# lxd_instance_backup


def test_instance_present_creates_the_backup_and_a_second_run_makes_no_change(restricted, run):
    result = run(lxd_instance_backup, dict(IARGS, expires_at=LATER))
    # Before: failed with the HTTP 500 text of LXD, and no backup.
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.get(IBACKUP) is not None
    assert [(m, p.split("?")[0]) for m, p, _b in restricted.writes()] == [("POST", INSTANCE + "/backups")]
    # The backup of the result comes from the read of the instance.
    assert result["backup"]["name"] == "b1"
    assert result["backup"]["expires_at"].startswith("2099-01-01")

    result = run(lxd_instance_backup, IARGS)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert len(restricted.writes()) == 1


def test_instance_present_in_check_mode_predicts_the_create(restricted, run):
    result = run(lxd_instance_backup, IARGS, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.writes() == []


def test_instance_present_downloads_the_backup(restricted, run, tmp_path):
    # LXD 6.10.3 sends an instance backup to a restricted client certificate.
    dest = tmp_path / "b1.tar.gz"
    result = run(lxd_instance_backup, dict(IARGS, dest=str(dest)))
    assert result.get("failed") is not True, result
    assert dest.read_bytes() == restricted.export_data(IBACKUP + "/export")


def test_instance_download_that_lxd_refuses_fails_with_the_limit(restricted, run, tmp_path):
    # LXD 6.10.1 refuses the download of an instance backup to a restricted client certificate.
    restricted.refuse_instance_backup_export = True
    add_backup(restricted, IBACKUP, "instance_only")
    dest = tmp_path / "b1.tar.gz"
    result = run(lxd_instance_backup, dict(IARGS, dest=str(dest)))
    assert result.get("failed") is True, result
    assert "Cannot download backup b1 of instance web." in result["msg"]
    assert ILIMIT in result["msg"]
    assert refusal("instance_backup", "can_view") in result["msg"]
    assert not dest.exists()
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_instance_absent_makes_no_change_for_a_backup_that_does_not_exist(restricted, run, check_mode):
    result = run(lxd_instance_backup, dict(IARGS, state="absent"), check_mode=check_mode)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert restricted.writes() == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_instance_absent_fails_with_the_limit_for_a_backup_that_exists(restricted, run, check_mode):
    add_backup(restricted, IBACKUP, "instance_only")
    result = run(lxd_instance_backup, dict(IARGS, state="absent"), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert "Cannot delete backup b1 of instance web." in result["msg"]
    assert ILIMIT in result["msg"]
    # The module sends no delete that LXD refuses.
    assert restricted.writes() == []
    assert restricted.get(IBACKUP) is not None


def test_instance_create_that_another_client_made_first_makes_no_change(restricted, run):
    on_post = restricted.on_post

    def other_client_first(path, query, project, body, headers):
        if path == INSTANCE + "/backups":
            add_backup(restricted, IBACKUP, "instance_only")
        return on_post(path, query, project, body, headers)

    restricted.on_post = other_client_first
    result = run(lxd_instance_backup, IARGS)
    assert result.get("failed") is not True, result
    assert result["changed"] is False


def answer_with_error(lxd, method, path, text):
    """Make the server answer one kind of request with an error that is not the refusal."""
    original = lxd.handle

    def broken(m, target, data, headers):
        if m == method and target.split("?")[0] == path:
            return lxd.error(500 if method == "GET" else 400, text)
        return original(m, target, data, headers)

    lxd.handle = broken


def test_instance_another_error_of_the_read_still_fails(restricted, run):
    # Only the refusal for the entity type takes the read through the instance.
    answer_with_error(restricted, "GET", IBACKUP, "Failed to load the backup")
    result = run(lxd_instance_backup, IARGS)
    assert result.get("failed") is True, result
    assert result["msg"] == "Failed to load the backup"
    assert restricted.writes() == []


# lxd_storage_volume_backup


def test_volume_present_creates_the_backup_and_a_second_run_makes_no_change(restricted, run):
    result = run(lxd_storage_volume_backup, dict(VARGS, expires_at=LATER))
    # Before: failed with the HTTP 500 text of LXD, and no backup.
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert restricted.get(VBACKUP) is not None
    assert result["backup"] == {"name": "b1", "volume_only": False, "optimized_storage": False, "expires_at": LATER}

    result = run(lxd_storage_volume_backup, VARGS)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    # The module cannot read the backup: it sends the create, and LXD answers that the backup exists.
    assert result["backup"] == {"name": "b1"}
    assert [(m, p.split("?")[0]) for m, p, _b in restricted.writes()] == [("POST", VOLUME + "/backups")] * 2
    assert not result.get("warnings")


def test_volume_present_warns_that_it_cannot_compare_the_options(restricted, run):
    add_backup(restricted, VBACKUP, "volume_only")
    result = run(lxd_storage_volume_backup, dict(VARGS, expires_at="2098-01-01T00:00:00Z"))
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert any("cannot compare it with volume_only" in str(warning) for warning in result.get("warnings", []))
    assert restricted.get(VBACKUP)["expires_at"] == LATER


def test_volume_present_in_check_mode_predicts_a_create_with_a_warning(restricted, run):
    add_backup(restricted, VBACKUP, "volume_only")
    result = run(lxd_storage_volume_backup, VARGS, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert any("check mode cannot tell whether backup b1 exists" in str(warning) for warning in result.get("warnings", []))
    assert restricted.writes() == []


def test_volume_that_does_not_exist(restricted, run):
    result = run(lxd_storage_volume_backup, dict(VARGS, volume="nosuch"))
    assert result.get("failed") is True, result
    assert "volume nosuch in pool p1 not found" in result["msg"]
    assert restricted.writes() == []


@pytest.mark.parametrize("exists", [False, True])
@pytest.mark.parametrize("check_mode", [False, True])
def test_volume_absent_fails_with_the_limit(restricted, run, exists, check_mode):
    if exists:
        add_backup(restricted, VBACKUP, "volume_only")
    result = run(lxd_storage_volume_backup, dict(VARGS, state="absent"), check_mode=check_mode)
    assert result.get("failed") is True, result
    assert "Cannot delete backup b1 of volume v1 in pool p1." in result["msg"]
    assert VLIMIT in result["msg"]
    assert restricted.writes() == []


def test_volume_download_fails_with_the_limit(restricted, run, tmp_path):
    add_backup(restricted, VBACKUP, "volume_only")
    dest = tmp_path / "b1.tar.gz"
    result = run(lxd_storage_volume_backup, dict(VARGS, dest=str(dest)))
    assert result.get("failed") is True, result
    assert "Cannot download backup b1 of volume v1 in pool p1." in result["msg"]
    assert refusal("storage_volume_backup", "can_edit") in result["msg"]
    assert not dest.exists()
    assert leftovers(tmp_path) == []


def test_volume_another_create_error_still_fails(restricted, run):
    answer_with_error(restricted, "POST", VOLUME + "/backups", "Invalid compression algorithm")
    result = run(lxd_storage_volume_backup, dict(VARGS, compression_algorithm="bad"))
    assert result.get("failed") is True, result
    assert "Invalid compression algorithm" in result["msg"]


def test_volume_with_an_identity_that_is_not_restricted_reads_directly(restricted, run):
    restricted.restricted_certificate = False
    add_backup(restricted, VBACKUP, "volume_only")
    result = run(lxd_storage_volume_backup, VARGS)
    assert result.get("failed") is not True, result
    assert result["changed"] is False
    assert result["backup"]["expires_at"] == LATER
    assert restricted.writes() == []
