#!/usr/bin/python
# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

DOCUMENTATION = r"""
module: lxd_storage_volume_snapshot
short_description: Manage snapshots of LXD custom storage volumes
version_added: "0.1.0"
description:
  - Create, update, restore, and delete snapshots of custom storage volumes.
author:
  - Sean McAvoy (@smcavoy)
extends_documentation_fragment:
  - smcavoy.lxd._attributes
  - smcavoy.lxd._attributes.action_group
  - smcavoy.lxd._connection
  - smcavoy.lxd._project
attributes:
  check_mode:
    support: full
  diff_mode:
    support: full
  idempotent:
    support: partial
    details:
      - O(state=restored) restores the snapshot on every run and always reports a change.
options:
  pool:
    description:
      - The storage pool of the volume.
    type: str
    required: true
  volume:
    description:
      - The custom volume.
    type: str
    required: true
  name:
    description:
      - The snapshot name.
    type: str
    required: true
  target:
    description:
      - On a cluster, the member of a volume on a local pool.
    type: str
  state:
    description:
      - The wanted state of the snapshot.
    type: str
    choices:
      present: The snapshot exists.
      absent: The snapshot does not exist.
      restored: The module restores the volume from the snapshot. This state always reports a change.
    default: present
  description:
    description:
      - The snapshot description.
      - If not set, the module does not manage the description.
    type: str
  expires_at:
    description:
      - The time when LXD deletes the snapshot, as an RFC 3339 time.
      - An empty string means that the snapshot never expires.
      - If not set, the module does not manage the expiry.
    type: str
notes:
  - A restore replaces the content of the volume. Most drivers cannot restore a volume that a running instance uses.
  - LXD 6.10 refuses each direct read, change, and delete of a volume snapshot for a restricted client certificate.
    That is a certificate of the trust store with C(restricted=true), see M(smcavoy.lxd.lxd_trust_certificate).
    With such a certificate, the module finds the snapshot in the list of the custom volumes of the pool. O(state=present) creates
    the snapshot, with O(description) and O(expires_at) if the task sets them, and O(state=restored) restores it.
  - That list does not hold the expiry of a snapshot. With a restricted client certificate, RV(snapshot) has no C(expires_at),
    and the module cannot compare O(expires_at) with a snapshot that exists. It then warns and does not change the expiry.
  - With a restricted client certificate, LXD refuses the delete of a snapshot and each change of a snapshot that exists.
    The module fails for O(state=absent) on a snapshot that exists, and for another O(description) on a snapshot that exists.
    The message names this limit. An identity that gets its permissions from a group does not have the limit, see
    M(smcavoy.lxd.lxd_auth_identity) and M(smcavoy.lxd.lxd_auth_group).
seealso:
  - module: smcavoy.lxd.lxd_storage_volume
  - module: smcavoy.lxd.lxd_trust_certificate
"""

EXAMPLES = r"""
- name: Take a snapshot of a volume that expires in a week
  smcavoy.lxd.lxd_storage_volume_snapshot:
    pool: default
    volume: data
    name: before-upgrade
    expires_at: "2026-11-13T00:00:00Z"

- name: Restore the volume from the snapshot
  smcavoy.lxd.lxd_storage_volume_snapshot:
    pool: default
    volume: data
    name: before-upgrade
    state: restored
"""

RETURN = r"""
snapshot:
  description:
    - The snapshot after the change, as LXD returns it.
    - In check mode, the predicted snapshot.
    - V(null) after a delete.
  returned: always
  type: dict
  sample:
    name: before-upgrade
    description: ""
    content_type: filesystem
    created_at: "2026-11-03T10:00:00Z"
    expires_at: "2026-11-10T10:00:00Z"
    config:
      size: 5GiB
"""

import datetime
import re
import typing as t

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClientError, api_path, no_entitlements
from ansible_collections.smcavoy.lxd.plugins.module_utils._module import LXDModule
from ansible_collections.smcavoy.lxd.plugins.module_utils._time import format_time, parse_time

if t.TYPE_CHECKING:  # pragma: no cover
    from ansible_collections.smcavoy.lxd.plugins.module_utils._typing import ArgumentSpecMutT

# The entity type of a volume snapshot in the permissions of LXD.
ENTITY_TYPE = "storage_volume_snapshot"
# What LXD 6.10.2 and 6.10.3 do for a restricted client certificate, for the failure messages. See no_entitlements().
CERTIFICATE_LIMIT = (
    "LXD refuses each direct read, change, and delete of a volume snapshot for a restricted client certificate. "
    "Such a certificate can create a snapshot and restore it. "
    "Use an identity that gets its permissions from a group, or a client certificate that is not restricted."
)
# The keys that a volume has in the list of the volumes, and a snapshot does not have.
VOLUME_ONLY_KEYS = ("location", "pool", "project", "type", "used_by")
# A name that needs no quotes in the filter of a list.
_PLAIN_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


class VolumeSnapshotModule:
    """Manage one snapshot of a custom storage volume."""

    def __init__(self, mod: LXDModule) -> None:
        self.mod = mod
        params = mod.params
        self.volume: str = params["volume"]
        self.name: str = params["name"]
        self.volumes_path = api_path("storage-pools", params["pool"], "volumes", "custom")
        self.volume_path = api_path("storage-pools", params["pool"], "volumes", "custom", self.volume)
        # The answer of LXD when it refuses the direct read of the snapshot for the identity of the task. See read().
        self.refusal: str | None = None
        self.path = api_path("storage-pools", params["pool"], "volumes", "custom", self.volume, "snapshots", self.name)
        self.expires: datetime.datetime | None = None
        if params["expires_at"] is not None:
            try:
                self.expires = parse_time(params["expires_at"])
            except ValueError:
                mod.fail("expires_at must be an RFC 3339 time")

    def query(self) -> dict[str, t.Any]:
        """Return the query, with the cluster member."""
        return self.mod.query(target=self.mod.params["target"])

    def read(self) -> tuple[dict[str, t.Any] | None, str | None]:
        """Read the snapshot.

        LXD refuses the direct read for a restricted client certificate, see no_entitlements(). The module then reads the
        snapshot from the list of the volumes, without an ETag. It asks for the direct read only one time.
        """
        if self.refusal is None:
            try:
                return self.mod.client.get_or_none(self.path, self.query())
            except LXDClientError as exc:
                if not no_entitlements(exc, ENTITY_TYPE):
                    raise
                self.refusal = exc.message
        return self.read_from_list(), None

    def read_from_list(self) -> dict[str, t.Any] | None:
        """Find the snapshot in the list of the custom volumes of the pool.

        LXD lists each snapshot there as a volume with the name C(<volume>/<snapshot>), and checks the permission on the
        volume, so a restricted client certificate gets it. With O(target), the list holds the volumes of that member.
        The entry has the keys of the snapshot without C(expires_at), and the keys of a volume.
        """
        full_name = f"{self.volume}/{self.name}"
        query = self.mod.query(target=self.mod.params["target"], recursion=1)
        if _PLAIN_NAME.match(self.volume) and _PLAIN_NAME.match(self.name):
            # The filter only makes the answer small. The loop below finds the snapshot without it too.
            query["filter"] = f"name eq {full_name}"
        volumes, _etag = self.mod.client.get_or_none(self.volumes_path, query)
        for volume in volumes or []:
            if volume.get("name") == full_name:
                snapshot = {key: value for key, value in volume.items() if key not in VOLUME_ONLY_KEYS}
                snapshot["name"] = self.name
                return snapshot
        return None

    def change(self, method: str, action: str, **kwargs: t.Any) -> None:
        """Send a write to the snapshot itself, except in check mode.

        LXD refuses such a write for a restricted client certificate, for the same cause as the read. After a refused read
        the module sends no such write. It fails with a message that names the limit, also in check mode.
        """
        if self.refusal is not None:
            self.mod.fail(
                f"Cannot {action} snapshot {self.name} of volume {self.volume}. {CERTIFICATE_LIMIT} LXD answered the read of the snapshot: {self.refusal}"
            )
        self.mod.write(method, self.path, query=self.query(), **kwargs)

    def view(self, snapshot: dict[str, t.Any]) -> dict[str, t.Any]:
        """Return the managed fields in a stable form. The expiry is not one of them when LXD does not show it, see read()."""
        view = {"description": snapshot.get("description") or ""}
        if self.refusal is None:
            try:
                view["expires_at"] = format_time(parse_time(snapshot.get("expires_at")))
            except ValueError:
                view["expires_at"] = snapshot.get("expires_at")
        return view

    def present(self) -> None:
        """Make sure that the snapshot exists with the wanted fields."""
        params = self.mod.params
        current, etag = self.read()
        if current is None:
            volume, _etag = self.mod.client.get_or_none(self.volume_path, self.query())
            if volume is None:
                self.mod.fail(f"storage volume {self.volume} not found in pool {params['pool']}")
            body: dict[str, t.Any] = {"name": self.name, "description": params["description"] or ""}
            if params["expires_at"] is not None:
                # An empty expires_at goes as the zero time. Without the field, LXD uses snapshots.expiry of the volume.
                body["expires_at"] = format_time(self.expires)
            self.mod.write("POST", f"{self.volume_path}/snapshots", query=self.query(), body=body)
            after = {"description": body["description"], "expires_at": format_time(self.expires)}
            self.mod.exit(True, before={}, after=after, snapshot=self.final(dict(after, name=self.name)))
        before = self.view(current)
        after = dict(before)
        if params["description"] is not None:
            after["description"] = params["description"]
        if params["expires_at"] is not None:
            if self.refusal is None:
                after["expires_at"] = format_time(self.expires)
            else:
                self.mod.warn(
                    "LXD does not show the expiry of a volume snapshot to a restricted client certificate. "
                    "The module cannot compare expires_at, and the snapshot keeps its expiry."
                )
        if after == before:
            self.mod.exit(False, before=before, after=after, snapshot=current)
        self.change("PUT", "change", body=after, etag=etag)
        self.mod.exit(True, before=before, after=after, snapshot=self.final(dict(current, **after)))

    def restored(self) -> None:
        """Restore the volume from the snapshot."""
        current, _etag = self.read()
        if current is None:
            self.mod.fail(f"snapshot {self.name} of volume {self.volume} not found")
        volume, etag = self.mod.client.get(self.volume_path, self.query())
        body = {"config": (volume or {}).get("config") or {}, "description": (volume or {}).get("description") or "", "restore": self.name}
        self.mod.write("PUT", self.volume_path, query=self.query(), body=body, etag=etag)
        self.mod.exit(True, before={}, after={}, snapshot=current)

    def absent(self) -> None:
        """Make sure that the snapshot does not exist."""
        current, _etag = self.read()
        if current is None:
            self.mod.exit(False, before={}, after={}, snapshot=None)
        self.change("DELETE", "delete")
        self.mod.exit(True, before=self.view(current), after={}, snapshot=None)

    def final(self, predicted: dict[str, t.Any]) -> dict[str, t.Any]:
        """Return the snapshot from the server, or the prediction in check mode."""
        if self.mod.check_mode:
            return predicted
        snapshot, _etag = self.read()
        return snapshot or predicted


def get_argument_spec() -> ArgumentSpecMutT:
    """Return the argument spec of the module."""
    return {
        "pool": {"type": "str", "required": True},
        "volume": {"type": "str", "required": True},
        "name": {"type": "str", "required": True},
        "project": {"type": "str"},
        "target": {"type": "str"},
        "state": {"type": "str", "default": "present", "choices": ["present", "absent", "restored"]},
        "description": {"type": "str"},
        "expires_at": {"type": "str"},
    }


def main() -> None:
    """Run the module."""
    mod = LXDModule(get_argument_spec(), extensions=["storage_api_volume_snapshots"])
    mod.check_target()
    snapshot = VolumeSnapshotModule(mod)
    state = mod.params["state"]
    if state == "present":
        mod.run(snapshot.present)
    elif state == "restored":
        mod.run(snapshot.restored)
    else:
        mod.run(snapshot.absent)


if __name__ == "__main__":
    main()
