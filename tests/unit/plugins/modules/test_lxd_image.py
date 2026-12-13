# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_image against the in-memory LXD server."""

from __future__ import annotations

import hashlib

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClient
from ansible_collections.smcavoy.lxd.plugins.modules import lxd_image


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def server(request, lxd):
    lxd.async_writes = request.param
    return lxd


@pytest.fixture
def tarball(tmp_path):
    path = tmp_path / "alpine.tar.gz"
    path.write_bytes(b"unified image " * 100000)
    return path


def alias_target(server, name, project=None):
    alias = server.get(f"/1.0/images/aliases/{name}", project)
    return alias and alias["target"]


def test_unified_upload_then_find_by_alias(server, run, tarball, monkeypatch):
    raws = []
    write = LXDClient.write

    def spy(self, method, path, query=None, body=None, etag=None, headers=None, raw=None):
        if raw is not None:
            raws.append((type(raw).__name__, len(raw)))
        return write(self, method, path, query=query, body=body, etag=etag, headers=headers, raw=raw)

    monkeypatch.setattr(LXDClient, "write", spy)
    fingerprint = hashlib.sha256(tarball.read_bytes()).hexdigest()
    args = {"aliases": [{"name": "alpine", "description": "base"}], "source": {"path": str(tarball)}, "properties": {"os": "Alpine"}}

    result = run(lxd_image, args, check_mode=True)
    assert result["changed"] is True, result
    assert server.writes() == []

    result = run(lxd_image, args)
    assert result["changed"] is True, result
    assert result["image"]["fingerprint"] == fingerprint
    # The file streams from disk with its length.
    assert raws == [("ChainedReader", tarball.stat().st_size)]
    assert server.image_uploads[0] == ("application/octet-stream", tarball.read_bytes())
    assert alias_target(server, "alpine") == fingerprint
    assert server.get(f"/1.0/images/{fingerprint}")["properties"] == {"os": "Alpine"}

    # The second run finds the image by its alias and uploads nothing.
    del server.requests[:]
    result = run(lxd_image, args)
    assert result["changed"] is False, result
    assert server.writes() == []
    assert len(server.image_uploads) == 1


def test_split_upload_is_one_multipart_body(lxd, run, tmp_path):
    meta = tmp_path / "meta.tar.xz"
    rootfs = tmp_path / "rootfs.squashfs"
    meta.write_bytes(b"M" * 1000)
    rootfs.write_bytes(b"R" * 3000)
    args = {
        "aliases": [{"name": "vm"}],
        "source": {"metadata_path": str(meta), "rootfs_path": str(rootfs), "image_type": "virtual-machine"},
    }
    result = run(lxd_image, args)
    assert result["changed"] is True, result
    content_type, body = lxd.image_uploads[0]
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("=", 1)[1].encode()
    assert body.count(b"--" + boundary) == 3
    assert b'name="metadata"; filename="meta.tar.xz"' in body
    assert b'name="rootfs.img"; filename="rootfs.squashfs"' in body
    assert b"M" * 1000 in body and b"R" * 3000 in body


def test_update_fields_and_aliases(server, run, tarball):
    run(lxd_image, {"aliases": [{"name": "alpine"}, {"name": "old"}], "source": {"path": str(tarball)}, "properties": {"os": "Alpine", "release": "3.20"}})
    fingerprint = alias_target(server, "alpine")

    args = {
        "fingerprint": fingerprint,
        "aliases": [{"name": "alpine", "description": "new"}, {"name": "edge"}],
        "aliases_mode": "exact",
        "properties": {"os": "Alpine Linux"},
        "auto_update": True,
        "expires_at": "2030-01-01T00:00:00Z",
    }
    result = run(lxd_image, args, diff=True)
    assert result["changed"] is True, result
    image = server.get(f"/1.0/images/{fingerprint}")
    # properties merge: release stays.
    assert image["properties"] == {"os": "Alpine Linux", "release": "3.20"}
    assert image["auto_update"] is True
    assert image["expires_at"].startswith("2030-01-01T00:00:00")
    assert alias_target(server, "old") is None
    assert alias_target(server, "edge") == fingerprint
    assert server.get("/1.0/images/aliases/alpine")["description"] == "new"

    del server.requests[:]
    assert run(lxd_image, args)["changed"] is False
    assert server.writes() == []

    result = run(lxd_image, {"fingerprint": fingerprint, "properties": {"os": "x"}, "properties_mode": "exact"})
    assert result["changed"] is True, result
    assert server.get(f"/1.0/images/{fingerprint}")["properties"] == {"os": "x"}


def test_alias_of_another_image_fails(lxd, run, tarball, tmp_path):
    other = tmp_path / "other.tar.gz"
    other.write_bytes(b"other image")
    run(lxd_image, {"aliases": [{"name": "taken"}], "source": {"path": str(other)}})
    run(lxd_image, {"aliases": [{"name": "alpine"}], "source": {"path": str(tarball)}})
    fingerprint = alias_target(lxd, "alpine")
    result = run(lxd_image, {"fingerprint": fingerprint, "aliases": [{"name": "taken"}]})
    assert result.get("failed") is True, result
    assert "alias taken already points to image" in result["msg"]


@pytest.fixture
def split(tmp_path):
    meta = tmp_path / "meta.tar.xz"
    rootfs = tmp_path / "rootfs.squashfs"
    meta.write_bytes(b"M" * 1000)
    rootfs.write_bytes(b"R" * 3000)
    # LXD names a split image by the SHA-256 of the metadata file followed by the root file system file.
    return {"metadata_path": str(meta), "rootfs_path": str(rootfs)}, hashlib.sha256(b"M" * 1000 + b"R" * 3000).hexdigest()


@pytest.fixture
def taken(lxd, run, tmp_path):
    """Another image that holds the alias "a-taken"."""
    other = tmp_path / "other.tar.gz"
    other.write_bytes(b"other image")
    run(lxd_image, {"aliases": [{"name": "a-taken"}], "source": {"path": str(other)}})
    return alias_target(lxd, "a-taken")


@pytest.mark.parametrize("form", ["unified", "split"])
def test_upload_converges_after_a_failed_alias(server, run, tarball, split, taken, form):
    """The run after a failed alias step finds the uploaded image by the fingerprint of its files. It does not upload again."""
    if form == "unified":
        source, fingerprint = {"path": str(tarball)}, hashlib.sha256(tarball.read_bytes()).hexdigest()
    else:
        source, fingerprint = split
    # The module makes the aliases in the order of their names, so the alias of the other image fails first.
    args = {"aliases": [{"name": "web"}, {"name": "a-taken"}], "source": source, "properties": {"os": "Alpine"}}

    result = run(lxd_image, args)
    assert result.get("failed") is True, result
    assert f"alias a-taken already points to image {taken}" in result["msg"]
    # The image is there, without the aliases of the task.
    assert server.get(f"/1.0/images/{fingerprint}") is not None
    assert alias_target(server, "web") is None
    assert len(server.image_uploads) == 2

    # The conflict is still there: the run fails in the same way, and uploads nothing.
    result = run(lxd_image, args)
    assert result.get("failed") is True, result
    assert f"alias a-taken already points to image {taken}" in result["msg"]
    assert len(server.image_uploads) == 2

    # Check mode predicts the missing steps on the image that is there.
    server.objects.pop(server.key("/1.0/images/aliases/a-taken", None))
    del server.requests[:]
    result = run(lxd_image, args, check_mode=True, diff=True)
    assert result["changed"] is True, result
    assert result["image"]["fingerprint"] == fingerprint
    assert result["diff"]["before"]["aliases"] == []
    assert server.writes() == []

    result = run(lxd_image, args)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["image"]["fingerprint"] == fingerprint
    assert len(server.image_uploads) == 2
    assert alias_target(server, "web") == fingerprint
    assert alias_target(server, "a-taken") == fingerprint
    assert server.get(f"/1.0/images/{fingerprint}")["properties"] == {"os": "Alpine"}

    del server.requests[:]
    result = run(lxd_image, args)
    assert result["changed"] is False, result
    assert server.writes() == []


def test_upload_converges_after_a_connection_break_in_the_alias_step(lxd, run, tarball):
    fingerprint = hashlib.sha256(tarball.read_bytes()).hexdigest()
    args = {"aliases": [{"name": "alpine"}], "source": {"path": str(tarball)}}
    lxd.break_connection("POST", "/1.0/images/aliases")
    result = run(lxd_image, args)
    assert result.get("failed") is True, result
    assert "LXD can have applied the change" in result["msg"]
    assert lxd.get(f"/1.0/images/{fingerprint}") is not None
    assert alias_target(lxd, "alpine") is None

    result = run(lxd_image, args)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert len(lxd.image_uploads) == 1
    assert alias_target(lxd, "alpine") == fingerprint


def test_upload_takes_the_image_that_another_task_uploaded(lxd, run, tarball):
    """The same file under a new alias: LXD refuses a second upload, so the module gives the alias to the image that is there."""
    fingerprint = hashlib.sha256(tarball.read_bytes()).hexdigest()
    run(lxd_image, {"aliases": [{"name": "first"}], "source": {"path": str(tarball)}})
    result = run(lxd_image, {"aliases": [{"name": "second"}], "source": {"path": str(tarball)}})
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert len(lxd.image_uploads) == 1
    assert alias_target(lxd, "first") == alias_target(lxd, "second") == fingerprint


def test_upload_of_a_cached_image_warns(lxd, run, tarball):
    """LXD refuses the upload of an image that it holds as a cached image too. The module uses it, and says that LXD can remove it."""
    fingerprint = hashlib.sha256(tarball.read_bytes()).hexdigest()
    lxd.add(f"/1.0/images/{fingerprint}", {"fingerprint": fingerprint, "type": "container", "cached": True, "properties": {}, "profiles": ["default"]})
    result = run(lxd_image, {"aliases": [{"name": "alpine"}], "source": {"path": str(tarball)}})
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert lxd.image_uploads == []
    assert alias_target(lxd, "alpine") == fingerprint
    assert any("cached image" in str(w) and "images.remote_cache_expiry" in str(w) for w in result.get("warnings", [])), result


def test_check_mode_does_not_need_the_source_file(lxd, run):
    """An earlier task of the play can be the one that makes the file, so check mode predicts an upload without it."""
    result = run(lxd_image, {"aliases": [{"name": "a"}], "source": {"path": "/no/such/file"}}, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["image"]["fingerprint"] == "unknown"


def test_public_in_a_project_that_uses_the_images_of_the_default_project(server, run, tarball):
    """A project with features.images=false has no images of its own. LXD marks the image of the default project public."""
    server.add("/1.0/projects/shared", {"name": "shared", "config": {"features.images": "false"}, "description": ""})
    fingerprint = hashlib.sha256(tarball.read_bytes()).hexdigest()
    args = {"project": "shared", "aliases": [{"name": "alpine"}], "source": {"path": str(tarball)}, "public": True}

    result = run(lxd_image, args, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert server.writes() == []

    result = run(lxd_image, args)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["image"]["public"] is True
    # The image is the one of the default project.
    assert server.get(f"/1.0/images/{fingerprint}")["public"] is True

    del server.requests[:]
    result = run(lxd_image, args)
    assert result["changed"] is False, result
    assert server.writes() == []

    result = run(lxd_image, {"project": "shared", "fingerprint": fingerprint, "public": False})
    assert result["changed"] is True, result
    assert server.get(f"/1.0/images/{fingerprint}")["public"] is False


def test_public_in_a_project_with_its_own_images_fails_before_the_upload(lxd, run, tarball):
    lxd.add("/1.0/projects/own", {"name": "own", "config": {"features.images": "true"}, "description": ""})
    result = run(lxd_image, {"project": "own", "aliases": [{"name": "alpine"}], "source": {"path": str(tarball)}, "public": True})
    assert result.get("failed") is True, result
    assert "public images are only allowed in the default project" in result["msg"]
    assert "The project own has its own images" in result["msg"]
    assert lxd.writes() == []
    assert lxd.image_uploads == []


def test_public_in_a_project_that_does_not_exist(lxd, run, tarball):
    result = run(lxd_image, {"project": "nope", "aliases": [{"name": "alpine"}], "source": {"path": str(tarball)}, "public": True})
    assert result.get("failed") is True, result
    assert 'Project "nope" does not exist' in result["msg"]
    assert lxd.writes() == []


def test_delete_by_alias(server, run, tarball):
    run(lxd_image, {"aliases": [{"name": "alpine"}], "source": {"path": str(tarball)}})
    fingerprint = alias_target(server, "alpine")
    absent = {"aliases": [{"name": "alpine"}], "state": "absent"}
    assert run(lxd_image, absent, check_mode=True)["changed"] is True
    assert server.get(f"/1.0/images/{fingerprint}") is not None
    assert run(lxd_image, absent)["changed"] is True
    assert server.get(f"/1.0/images/{fingerprint}") is None


def test_image_from_an_instance_sends_the_source(lxd, run):
    result = run(lxd_image, {"aliases": [{"name": "snap"}], "source": {"instance": "web", "snapshot": "s1"}, "compression_algorithm": "zstd"})
    assert result["changed"] is True, result
    post = [r[2] for r in lxd.requests if r[0] == "POST" and r[1].split("?")[0] == "/1.0/images"][0]
    assert post == {"source": {"type": "snapshot", "name": "web/s1"}, "compression_algorithm": "zstd"}


def test_publish_converges_after_a_failed_alias(lxd, run, taken):
    """A publish cannot be found by the fingerprint of files. The next run publishes again, and LXD refuses that with
    the fingerprint of the image that is there. The module takes that image and finishes the aliases."""
    # The module makes the aliases in the order of their names, so the alias of the other image fails first, and the
    # first alias of the task, by which the module finds the image, is not made.
    args = {"aliases": [{"name": "web"}, {"name": "a-taken"}], "source": {"instance": "c1"}, "properties": {"os": "Alpine"}}
    result = run(lxd_image, args)
    assert result.get("failed") is True, result
    assert f"alias a-taken already points to image {taken}" in result["msg"]
    publishes = [r for r in lxd.requests if r[0] == "POST" and r[1].split("?")[0] == "/1.0/images" and r[2] and "instance" in str(r[2])]
    assert len(publishes) == 1
    assert alias_target(lxd, "web") is None

    # The conflict is still there: the run fails on the alias again, not on the publish.
    result = run(lxd_image, args)
    assert result.get("failed") is True, result
    assert f"alias a-taken already points to image {taken}" in result["msg"]

    lxd.objects.pop(lxd.key("/1.0/images/aliases/a-taken", None))
    result = run(lxd_image, args)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    published = result["image"]["fingerprint"]
    assert alias_target(lxd, "web") == published
    assert alias_target(lxd, "a-taken") == published
    assert lxd.get(f"/1.0/images/{published}")["properties"] == {"os": "Alpine"}

    del lxd.requests[:]
    result = run(lxd_image, args)
    assert result["changed"] is False, result
    assert lxd.writes() == []


def test_a_publish_error_other_than_an_existing_image_fails(lxd, run, monkeypatch):
    def refuse(self, project, body, data, headers):
        return self.failed_operation("Instance is running", project)

    monkeypatch.setattr(type(lxd), "create_image", refuse)
    result = run(lxd_image, {"aliases": [{"name": "web"}], "source": {"instance": "c1"}})
    assert result.get("failed") is True, result
    assert result["msg"].endswith("failed: Instance is running"), result["msg"]


@pytest.mark.parametrize(
    ("args", "text"),
    [
        ({"source": {"path": "/x"}}, "give fingerprint or at least one alias"),
        ({"aliases": [{"name": "a"}], "public": True, "project": "web"}, "public images are only allowed in the default project"),
        ({"aliases": [{"name": "a"}]}, "image not found and no source given"),
        ({"aliases": [{"name": "a"}], "source": {"path": "/x", "instance": "web"}}, "source needs exactly one form"),
        ({"aliases": [{"name": "a"}], "source": {"metadata_path": "/x"}}, "needs both metadata_path and rootfs_path"),
        ({"aliases": [{"name": "a"}], "source": {"image_registry": "images"}}, "needs alias or fingerprint"),
        ({"aliases": [{"name": "a"}], "source": {"path": "/no/such/file"}}, "cannot read /no/such/file"),
        ({"aliases": [{"name": "a"}], "expires_at": "soon", "source": {"path": "/x"}}, "RFC 3339"),
    ],
    ids=["no-key", "public-in-project", "no-source", "two-forms", "split-half", "registry-no-alias", "unreadable", "bad-expiry"],
)
def test_image_errors(lxd, run, args, text):
    # As LXD makes a project: with its own images.
    lxd.add("/1.0/projects/web", {"name": "web", "config": {"features.images": "true"}, "description": ""})
    result = run(lxd_image, args)
    assert result.get("failed") is True, result
    assert text in result["msg"]
    assert lxd.writes() == []
