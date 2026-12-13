# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared code of the backup modules for instances and custom volumes."""

from __future__ import annotations

import os
import tempfile
import typing as t

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClientError, no_entitlements
from ansible_collections.smcavoy.lxd.plugins.module_utils._module import already_exists
from ansible_collections.smcavoy.lxd.plugins.module_utils._resource import warn_create_only
from ansible_collections.smcavoy.lxd.plugins.module_utils._time import format_time, parse_time

if t.TYPE_CHECKING:  # pragma: no cover
    from ansible_collections.smcavoy.lxd.plugins.module_utils._module import LXDModule


def backup_argument_spec() -> dict[str, t.Any]:
    """Return the options that every backup module has."""
    return {
        "name": {"type": "str", "required": True},
        "project": {"type": "str"},
        "state": {"type": "str", "default": "present", "choices": ["present", "absent"]},
        "expires_at": {"type": "str"},
        "optimized_storage": {"type": "bool", "default": False},
        "compression_algorithm": {"type": "str"},
        "dest": {"type": "path"},
        "force_download": {"type": "bool", "default": False},
    }


# The advice at the end of each message about the limit of LXD for a restricted client certificate.
_USE_INSTEAD = "Use an identity that gets its permissions from a group, or a client certificate that is not restricted."
# What a read gives when LXD refuses the backup and shows it nowhere else: the module cannot tell whether it exists.
UNKNOWN: dict[str, t.Any] = {}


class Backup:
    """Manage one backup of an LXD instance or custom volume.

    O(parent_path) is the API path of the instance or volume. O(only_key) is C(instance_only) or C(volume_only).
    O(label) names the parent in error messages, for example C(instance web1). O(entity_type) is the LXD entity type of
    the backup. O(listed) tells whether the read of the parent with C(recursion=1) holds the backups.

    LXD 6.10 refuses each direct read and delete of a backup to a restricted client certificate (HTTP 500, no
    entitlements for the entity type). After that refusal the module reads an instance backup from the instance. LXD
    shows a volume backup nowhere to such a certificate, so the module then creates the backup and takes the answer
    "already exists" as the backup that exists.
    """

    def __init__(
        self,
        mod: LXDModule,
        parent_path: str,
        only_key: str,
        label: str,
        query: dict[str, t.Any],
        entity_type: str,
        listed: bool,
    ) -> None:
        self.mod = mod
        self.entity_type = entity_type
        self.listed = listed
        self.refusal: str | None = None
        params = mod.params
        self.name: str = params["name"]
        self.parent_path = parent_path
        self.path = f"{parent_path}/backups/{self.name}"
        self.only_key = only_key
        self.label = label
        self.query = query
        self.expires = None
        if params["expires_at"]:
            try:
                self.expires = parse_time(params["expires_at"])
            except ValueError:
                mod.fail("expires_at must be an RFC 3339 time")
        if params["dest"]:
            directory = os.path.dirname(os.path.abspath(params["dest"]))
            if not os.path.isdir(directory):
                mod.fail(f"directory of dest does not exist: {directory}")

    def read(self) -> tuple[dict[str, t.Any] | None, str | None]:
        """Read the backup. Give UNKNOWN when LXD refuses the read and shows the backup nowhere else."""
        if self.refusal is None:
            try:
                return self.mod.client.get_or_none(self.path, self.query)
            except LXDClientError as exc:
                if not no_entitlements(exc, self.entity_type):
                    raise
                self.refusal = exc.message
        if not self.listed:
            return UNKNOWN, None
        parent, _etag = self.mod.client.get_or_none(self.parent_path, dict(self.query, recursion=1))
        for backup in (parent or {}).get("backups") or []:
            if backup.get("name") == self.name:
                return backup, None
        return None, None

    def limit(self, action: str, refusal: str | None = None) -> t.NoReturn:
        """Fail with the limit of LXD for a restricted client certificate."""
        kind = "an instance backup" if self.listed else "a volume backup"
        if self.listed:
            what = f"LXD refuses each direct read and delete of {kind} for a restricted client certificate, and on some versions the download."
        else:
            what = f"LXD refuses each read, delete, and download of {kind} for a restricted client certificate, and lists no volume backup for it."
        self.mod.fail(
            f"Cannot {action} backup {self.name} of {self.label}. {what} Such a certificate can create a backup. {_USE_INSTEAD} "
            f"LXD answered: {refusal or self.refusal}"
        )

    def download(self) -> int:
        """Download the backup to a temporary file next to dest, then move it into place. Return the size."""
        dest = self.mod.params["dest"]
        # The backup streams to disk in chunks. A large VM backup does not have to fit in memory.
        handle, temp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(dest)), prefix=".lxd-backup-")
        try:
            with os.fdopen(handle, "wb") as out:
                resp = self.mod.client.download_to(f"{self.path}/export", out, self.query)
            os.replace(temp, dest)
        except LXDClientError as exc:
            if os.path.exists(temp):
                os.unlink(temp)
            if not no_entitlements(exc, self.entity_type):
                raise
            self.limit("download", exc.message)
        except OSError as exc:
            if os.path.exists(temp):
                os.unlink(temp)
            self.mod.fail(f"cannot write {dest}: {exc}")
        except BaseException:
            if os.path.exists(temp):
                os.unlink(temp)
            raise
        return resp.size

    def present(self) -> None:
        """Make sure that the backup exists, and download it when dest needs it."""
        params = self.mod.params
        current, _etag = self.read()
        changed = False
        before: dict[str, t.Any] = {}
        if current is UNKNOWN:
            current, changed = self.create_unseen()
            if not changed:
                before = {"name": self.name}
        elif current is None:
            parent, _etag = self.mod.client.get_or_none(self.parent_path, self.query)
            if parent is None:
                self.mod.fail(f"{self.label} not found")
            body = self.create_body()
            self.mod.write("POST", f"{self.parent_path}/backups", query=self.query, body=body)
            changed = True
            current = body if self.mod.check_mode else (self.read()[0] or body)
        else:
            before = {"name": self.name}
            warn_create_only(
                self.mod,
                current,
                {self.only_key: current.get(self.only_key), "optimized_storage": current.get("optimized_storage")},
            )
        result: dict[str, t.Any] = {"backup": current}
        after: dict[str, t.Any] = {"name": self.name}
        dest = params["dest"]
        if dest:
            result["dest"] = dest
            after["dest"] = dest
            if params["force_download"] or not os.path.exists(dest):
                changed = True
                if not self.mod.check_mode:
                    result["size"] = self.download()
            elif before:
                before["dest"] = dest
        self.mod.exit(changed, before=before, after=after, **result)

    def create_unseen(self) -> tuple[dict[str, t.Any], bool]:
        """Create a backup that the module cannot read. Return the backup and whether LXD created it.

        In check mode the module cannot tell whether the backup exists. It predicts a create and warns.
        """
        params = self.mod.params
        parent, _etag = self.mod.client.get_or_none(self.parent_path, self.query)
        if parent is None:
            self.mod.fail(f"{self.label} not found")
        body = self.create_body()
        if self.mod.check_mode:
            self.mod.warn(
                f"LXD shows no volume backup to a restricted client certificate, so check mode cannot tell whether backup "
                f"{self.name} exists. The prediction is a create. A real run makes no change when the backup exists."
            )
            return body, True
        try:
            self.mod.write("POST", f"{self.parent_path}/backups", query=self.query, body=body)
            return body, True
        except LXDClientError as exc:
            if not already_exists(exc):
                raise
        if params["expires_at"] or params["compression_algorithm"] or params["optimized_storage"] or params[self.only_key]:
            self.mod.warn(
                f"Backup {self.name} exists. LXD does not show it to a restricted client certificate, so the module cannot "
                f"compare it with {self.only_key}, optimized_storage, expires_at, and compression_algorithm."
            )
        return {"name": self.name}, False

    def create_body(self) -> dict[str, t.Any]:
        """Return the body of the create request."""
        params = self.mod.params
        body: dict[str, t.Any] = {
            "name": self.name,
            self.only_key: params[self.only_key],
            "optimized_storage": params["optimized_storage"],
        }
        if self.expires is not None:
            body["expires_at"] = format_time(self.expires)
        if params["compression_algorithm"]:
            body["compression_algorithm"] = params["compression_algorithm"]
        return body

    def absent(self) -> None:
        """Make sure that the backup does not exist on the server."""
        current, _etag = self.read()
        if current is UNKNOWN:
            self.limit("delete")
        if current is None:
            self.mod.exit(False, before={}, after={}, backup=None)
        if self.refusal is not None:
            self.limit("delete")
        self.mod.write("DELETE", self.path, query=self.query)
        self.mod.exit(True, before={"name": self.name}, after={}, backup=None)
