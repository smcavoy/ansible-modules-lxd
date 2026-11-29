#!/usr/bin/python
# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

DOCUMENTATION = r"""
module: lxd_auth_group
short_description: Manage LXD authorization groups
version_added: "0.1.0"
description:
  - Create, update, and delete authorization groups with their permissions.
  - The module does not manage group members. Use M(smcavoy.lxd.lxd_auth_identity) to set the groups of an identity.
author:
  - Sean McAvoy (@smcavoy)
extends_documentation_fragment:
  - smcavoy.lxd._attributes
  - smcavoy.lxd._attributes.action_group
  - smcavoy.lxd._connection
attributes:
  check_mode:
    support: full
  diff_mode:
    support: full
  idempotent:
    support: full
options:
  name:
    description:
      - The group name.
    type: str
    required: true
  state:
    description:
      - The wanted state of the group.
    type: str
    choices:
      present: The group exists.
      absent: The group does not exist.
    default: present
  description:
    description:
      - The group description.
      - If not set, the module does not manage the description.
    type: str
  permissions:
    description:
      - Permissions of the group. The module compares them as a set.
      - If not set, the module does not manage the permissions.
      - Each permission names its entity with O(permissions[].url), or with the fields of its entity type, for example
        O(permissions[].name) and O(permissions[].project). The module fails before it changes anything when a required field
        is absent, or when a field does not belong to the entity type.
      - LXD grants no permission on the entity types V(container), V(instance_backup), V(instance_snapshot), V(cluster_member),
        V(cluster_group), V(storage_volume_backup), V(storage_volume_snapshot), V(operation), and V(warning).
      - A permission on an entity of a project works only when the group can also view that project, for example with
        V(can_view) on the project.
    type: list
    elements: dict
    suboptions:
      entity_type:
        description:
          - The entity type, for example V(project), V(instance), or V(server).
        type: str
        required: true
      entitlement:
        description:
          - The entitlement, for example V(operator) or V(viewer).
        type: str
        required: true
      url:
        description:
          - The API URL of the entity, for example V(/1.0/projects/web).
          - Use O(permissions[].url) or the fields, not both in one permission. One list can hold permissions of both forms.
          - O(permissions[].url) works for every entity type. It is the only form for an entity type that the module does not know.
          - The module compares the URL with the one that LXD returns after it decodes the names, and it ignores C(project=default).
          - Write a C(/) inside a name as C(%2F), for example V(/1.0/images/aliases/team%2Fweb). The module percent-encodes the
            other characters of a name, so V(/1.0/images/aliases/a:b) and V(/1.0/images/aliases/a%3Ab) are the same entity.
        type: str
      name:
        description:
          - The name of the entity. Write the plain name, also when it holds a C(/). The module encodes it.
          - Required for V(project), V(storage_pool), V(group), V(identity_provider_group), V(cluster_link), V(image_registry),
            V(instance), V(profile), V(network), V(network_acl), V(network_zone), V(image_alias), V(placement_group), V(replicator),
            V(storage_bucket), and V(storage_volume).
          - The other entity types do not take it. V(server) takes no field.
        type: str
        version_added: "0.3.0"
      project:
        description:
          - The project of the entity.
          - Required for V(instance), V(profile), V(network), V(network_acl), V(network_zone), V(image_alias), V(placement_group),
            V(replicator), V(storage_bucket), V(storage_volume), and V(image). The other entity types do not take it.
          - There is no default, because a permission gives access. A default project could give access to the wrong entity.
            Write V(default) for the default project.
        type: str
        version_added: "0.3.0"
      pool:
        description:
          - The storage pool of the entity.
          - Required for V(storage_bucket) and V(storage_volume). The other entity types do not take it.
        type: str
        version_added: "0.3.0"
      volume_type:
        description:
          - The type of the storage volume.
          - Required for V(storage_volume). The other entity types do not take it.
        type: str
        version_added: "0.3.0"
        choices:
          - container
          - virtual-machine
          - image
          - custom
      target:
        description:
          - The cluster member of a storage volume on a pool that is local to each member.
          - Only V(storage_volume) takes it.
          - A V(storage_bucket) takes no O(permissions[].target). LXD has buckets only on a pool of the driver C(cephobject), which
            is not local to a member, so a bucket has no cluster member and LXD finds no bucket for a URL with C(target).
        type: str
        version_added: "0.3.0"
      fingerprint:
        description:
          - The full SHA-256 fingerprint, 64 hexadecimal characters.
          - Required for V(image) and V(certificate). The other entity types do not take it.
        type: str
        version_added: "0.3.0"
      authentication_method:
        description:
          - The authentication method of the identity.
          - Required for V(identity). The other entity types do not take it.
        type: str
        version_added: "0.3.0"
        choices:
          - tls
          - oidc
          - bearer
      identifier:
        description:
          - The identifier of the identity. It is the certificate fingerprint of a V(tls) identity, the email address of an V(oidc)
            identity, and the UUID of a V(bearer) identity. It is not the name of the identity.
          - Required for V(identity). The other entity types do not take it.
        type: str
        version_added: "0.3.0"
  permissions_mode:
    description:
      - How to treat permissions that are on the server but not in O(permissions).
    type: str
    choices:
      exact: Remove them.
      merge: Keep them.
    default: exact
seealso:
  - module: smcavoy.lxd.lxd_auth_identity
  - name: LXD access control
    description: The LXD documentation about fine-grained authorization.
    link: https://documentation.ubuntu.com/lxd/latest/explanation/authorization/
"""

EXAMPLES = r"""
- name: Let a group operate the web project
  smcavoy.lxd.lxd_auth_group:
    name: web-operators
    description: Operators of the web project
    permissions:
      - entity_type: project
        name: web
        entitlement: operator

- name: Let a group view the server and use one instance, one volume and one image alias of the web project
  smcavoy.lxd.lxd_auth_group:
    name: web-users
    permissions:
      # The server takes no field.
      - entity_type: server
        entitlement: viewer
      # A permission on an entity of a project needs a permission to view the project.
      - entity_type: project
        name: web
        entitlement: can_view
      - entity_type: instance
        name: web01
        project: web
        entitlement: operator
      - entity_type: storage_volume
        pool: default
        volume_type: custom
        name: web-data
        project: web
        entitlement: can_edit
      # Write a name with a slash as it is.
      - entity_type: image_alias
        name: team/web
        project: web
        entitlement: can_view

- name: Let a group view one identity, and name one entity by its URL
  smcavoy.lxd.lxd_auth_group:
    name: auditors
    permissions:
      - entity_type: identity
        authentication_method: oidc
        identifier: alice@example.org
        entitlement: can_view
      - entity_type: project
        url: /1.0/projects/web
        entitlement: viewer

- name: Remove the group
  smcavoy.lxd.lxd_auth_group:
    name: web-operators
    state: absent
"""

RETURN = r"""
group:
  description:
    - The group after the change, as LXD returns it.
    - In check mode, the predicted group.
    - V(null) after a delete.
  returned: always
  type: dict
  sample:
    name: web-operators
    description: Operators of the web project
    permissions:
      - entity_type: project
        url: /1.0/projects/web
        entitlement: operator
    identities: {}
    identity_provider_groups: []
"""

import re
import typing as t
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClientError, api_path
from ansible_collections.smcavoy.lxd.plugins.module_utils._module import LXDModule
from ansible_collections.smcavoy.lxd.plugins.module_utils._resource import Plan

if t.TYPE_CHECKING:  # pragma: no cover
    from ansible_collections.smcavoy.lxd.plugins.module_utils._typing import ArgumentSpecMutT

FIELDS = ("description", "permissions")


class EntityForm(t.NamedTuple):
    """How the URL of one entity type is made from the fields of a permission."""

    # The path. Each C({field}) is a required field of the permission.
    path: str
    # The entity is in a project: C(project) is required and goes into the query.
    project: bool = False
    # Fields that the type takes but does not need. They go into the query.
    optional: tuple[str, ...] = ()


# The entity types that can get a permission in LXD 6.10.2 (lxd/auth/entitlements_generated.go), with their URL
# (shared/entity/type.go). This one table drives the validation and the URL of the field form.
ENTITY_FORMS: dict[str, EntityForm] = {
    "server": EntityForm("/1.0"),
    "project": EntityForm("/1.0/projects/{name}"),
    "storage_pool": EntityForm("/1.0/storage-pools/{name}"),
    "group": EntityForm("/1.0/auth/groups/{name}"),
    "identity_provider_group": EntityForm("/1.0/auth/identity-provider-groups/{name}"),
    "cluster_link": EntityForm("/1.0/cluster/links/{name}"),
    "image_registry": EntityForm("/1.0/image-registries/{name}"),
    "instance": EntityForm("/1.0/instances/{name}", project=True),
    "profile": EntityForm("/1.0/profiles/{name}", project=True),
    "network": EntityForm("/1.0/networks/{name}", project=True),
    "network_acl": EntityForm("/1.0/network-acls/{name}", project=True),
    "network_zone": EntityForm("/1.0/network-zones/{name}", project=True),
    "image_alias": EntityForm("/1.0/images/aliases/{name}", project=True),
    "placement_group": EntityForm("/1.0/placement-groups/{name}", project=True),
    "replicator": EntityForm("/1.0/replicators/{name}", project=True),
    "storage_bucket": EntityForm("/1.0/storage-pools/{pool}/buckets/{name}", project=True),
    "storage_volume": EntityForm("/1.0/storage-pools/{pool}/volumes/{volume_type}/{name}", project=True, optional=("target",)),
    "image": EntityForm("/1.0/images/{fingerprint}", project=True),
    "certificate": EntityForm("/1.0/certificates/{fingerprint}"),
    "identity": EntityForm("/1.0/auth/identities/{authentication_method}/{identifier}"),
}

# The entity types of LXD 6.10.2 that can get no permission.
NO_PERMISSION_TYPES = (
    "container",
    "instance_backup",
    "instance_snapshot",
    "cluster_member",
    "cluster_group",
    "storage_volume_backup",
    "storage_volume_snapshot",
    "operation",
    "warning",
)

# The sub-options of a permission that name the entity without a URL.
FIELD_OPTIONS = ("name", "project", "pool", "volume_type", "target", "fingerprint", "identifier", "authentication_method")

FINGERPRINT_RE = re.compile(r"[0-9a-fA-F]{64}")

# LXD refuses a permission when the group cannot view the entity, or the project of the entity (lxd/auth_groups.go). The first text
# is for one permission, the second for more than one.
VIEW_ERRORS = ("the entity cannot be viewed by the group", "Members of the group cannot view")

# LXD writes no cluster member for a storage bucket, so it finds no bucket for a URL with C(target). It then answers that it
# finds no entity, or (for an entitlement other than C(can_view)) that the group cannot view the entity.
BUCKET_TARGET_HINT = "A storage bucket has no cluster member. Remove target from the url of the bucket."


def required_fields(form: EntityForm) -> list[str]:
    """Return the fields that a permission of this entity type needs, in the order of the URL."""
    return re.findall(r"\{(\w+)\}", form.path) + (["project"] if form.project else [])


def permission_url(index: int, item: t.Mapping[str, t.Any]) -> str:
    """Return the URL of the entity of one permission: its O(url), or the URL made from its fields.

    Raise C(ValueError) with the list position and the entity type when the permission is not valid.
    """
    entity_type = str(item["entity_type"])
    where = f"permissions[{index}]: entity type {entity_type}"
    given = [field for field in FIELD_OPTIONS if item.get(field) is not None]
    if item.get("url") is not None:
        if given:
            raise ValueError(f"{where} has url and {', '.join(given)}. Give url or the fields, not both.")
        return str(item["url"])
    if entity_type in NO_PERMISSION_TYPES:
        raise ValueError(f"{where} can get no permission. LXD grants no permission on an entity of this type.")
    form = ENTITY_FORMS.get(entity_type)
    if form is None:
        raise ValueError(f"{where} is not known to this version of the module, so it has no fields. Give url.")
    required = required_fields(form)
    takes = "It takes: " + ", ".join(required + list(form.optional)) + "." if required else "It takes no field."
    wrong = [field for field in given if field not in required and field not in form.optional]
    if wrong:
        raise ValueError(f"{where} does not take {', '.join(wrong)}. {takes}")
    if required and not given:
        raise ValueError(f"{where} needs url or its fields. {takes}")
    absent = [field for field in required if item.get(field) in (None, "")]
    if absent:
        raise ValueError(f"{where} needs {', '.join(absent)}. {takes}")
    values = {field: str(item[field]) for field in required}
    if "fingerprint" in values:
        if not FINGERPRINT_RE.fullmatch(values["fingerprint"]):
            raise ValueError(f"{where} needs the full fingerprint: 64 hexadecimal characters.")
        values["fingerprint"] = values["fingerprint"].lower()
    path = form.path.format(**{field: quote(value, safe="") for field, value in values.items() if field != "project"})
    query = [(field, str(item[field])) for field in (["project"] if form.project else []) + list(form.optional) if item.get(field) not in (None, "")]
    return path + ("?" + urlencode(query) if query else "")


def resolve_permissions(items: t.Iterable[t.Mapping[str, t.Any]] | None) -> list[dict[str, str]] | None:
    """Return each permission of the task as C(entity_type), C(url) and C(entitlement). Raise C(ValueError) for a permission that is not valid."""
    if items is None:
        return None
    return [
        {"entity_type": str(item["entity_type"]), "url": permission_url(index, item), "entitlement": str(item["entitlement"])}
        for index, item in enumerate(items)
        if item is not None
    ]


def bucket_paths_with_target(permissions: t.Iterable[t.Mapping[str, t.Any]] | None) -> list[str]:
    """Return the URL path of each storage bucket permission whose URL has C(target)."""
    paths = []
    for item in permissions or []:
        parts = urlsplit(str(item.get("url") or ""))
        if item.get("entity_type") == "storage_bucket" and any(key == "target" for key, _value in parse_qsl(parts.query, keep_blank_values=True)):
            paths.append(parts.path)
    return paths


def normalize_url(url: str) -> str:
    """Return an entity URL in one form: each path segment percent-encoded, no C(project=default), the query in a fixed order.

    LXD takes C(/1.0/instances/c1) as an instance of the default project, and returns C(/1.0/instances/c1?project=default).
    LXD 6.10.2 returns the name C(a:b) as C(a:b) and C(a/b) as C(a%2Fb), but accepts a name with a reserved character only
    percent-encoded: a raw colon or a raw space in a request answers HTTP 500. So the URL that LXD returns is not always
    a URL that LXD accepts. Without one form for all, each run sees a difference, or sends a URL that LXD refuses.
    The form encodes every character of a segment that is not a letter, a digit or one of C(-._~). It decodes first, so
    it does not encode an encoded segment again. A slash that is not encoded separates two segments.
    """
    parts = urlsplit(url)
    path = "/".join(quote(unquote(segment), safe="") for segment in parts.path.split("/"))
    query = sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if (key, value) != ("project", "default"))
    return path + ("?" + urlencode(query) if query else "")


def normalize_permissions(items: t.Iterable[t.Mapping[str, t.Any]] | None) -> list[dict[str, str]]:
    """Return permissions as a sorted list without duplicates, each URL in the form of L(normalize_url)."""
    unique = {(str(item["entity_type"]), normalize_url(str(item["url"])), str(item["entitlement"])) for item in items or [] if item is not None}
    return [{"entity_type": e, "url": u, "entitlement": n} for e, u, n in sorted(unique)]


class AuthGroupModule:
    """Manage one authorization group."""

    def __init__(self, mod: LXDModule) -> None:
        self.mod = mod
        self.name: str = mod.params["name"]
        self.path = api_path("auth", "groups", self.name)
        # The permissions of the task, each with a URL. Not valid input fails here, before any request about the group.
        try:
            self.permissions = resolve_permissions(mod.params["permissions"])
        except ValueError as exc:
            mod.fail(str(exc))

    def write(self, method: str, path: str, **kwargs: t.Any) -> None:
        """Send a write. Add a hint to the LXD error for a bucket URL with a target, and for an entity that the group cannot view."""
        try:
            self.mod.write(method, path, **kwargs)
        except LXDClientError as exc:
            message = exc.message or ""
            view_error = any(text in message for text in VIEW_ERRORS)
            buckets = bucket_paths_with_target((kwargs.get("body") or {}).get("permissions"))
            # The error names the bucket: the target is the cause, and the view of the project is not.
            if any(bucket in message for bucket in buckets) and (view_error or "Failed finding entity ID" in message):
                self.mod.fail(f"{message}. {BUCKET_TARGET_HINT}")
            if not view_error:
                raise
            # LXD names the project or the entity. For an entity of a project, the view of the project is what the group lacks.
            if '"/1.0/projects/' in message or "project=" in message:
                hint = "The group also needs a permission that lets it view the project of the entity, for example can_view on the project."
            else:
                hint = "The group also needs a permission that lets it view the entity."
            self.mod.fail(f"{message}. {hint}")

    def read(self) -> tuple[dict[str, t.Any] | None, str | None]:
        """Read the group."""
        return self.mod.client.get_or_none(self.path)

    def present(self) -> None:
        """Make sure that the group exists with the wanted settings."""
        params = self.mod.params
        current, etag = self.read()
        if current is None:
            body = {
                "name": self.name,
                "description": params["description"] or "",
                "permissions": normalize_permissions(self.permissions),
            }
            self.write("POST", api_path("auth", "groups"), body=body)
            after = {key: body[key] for key in FIELDS}
            self.mod.exit(True, before={}, after=after, group=self.final(dict(body, identities={})))
        server = current
        current = dict(current, permissions=normalize_permissions(current.get("permissions")))
        plan = Plan(current, FIELDS)
        if params["description"] is not None:
            plan.set("description", params["description"])
        if self.permissions is not None:
            wanted = normalize_permissions(self.permissions)
            if params["permissions_mode"] == "merge":
                wanted = normalize_permissions(current["permissions"] + wanted)
            plan.set("permissions", wanted)
        if not plan.is_changed:
            self.mod.exit(False, before=plan.before(), after=plan.after(), group=server)
        body = {"description": plan.new.get("description") or "", "permissions": plan.new.get("permissions") or []}
        self.write("PUT", self.path, body=body, etag=etag)
        self.mod.exit(True, before=plan.before(), after=plan.after(), group=self.final(plan.new))

    def absent(self) -> None:
        """Make sure that the group does not exist."""
        current, _etag = self.read()
        if current is None:
            self.mod.exit(False, before={}, after={}, group=None)
        self.mod.write("DELETE", self.path)
        before = {"description": current.get("description"), "permissions": normalize_permissions(current.get("permissions"))}
        self.mod.exit(True, before=before, after={}, group=None)

    def final(self, predicted: dict[str, t.Any]) -> dict[str, t.Any]:
        """Return the group from the server, or the prediction in check mode."""
        if self.mod.check_mode:
            return predicted
        group, _etag = self.read()
        return group or predicted


def get_argument_spec() -> ArgumentSpecMutT:
    """Return the argument spec of the module."""
    return {
        "name": {"type": "str", "required": True},
        "state": {"type": "str", "default": "present", "choices": ["present", "absent"]},
        "description": {"type": "str"},
        "permissions": {
            "type": "list",
            "elements": "dict",
            "options": {
                "entity_type": {"type": "str", "required": True},
                "entitlement": {"type": "str", "required": True},
                "url": {"type": "str"},
                "name": {"type": "str"},
                "project": {"type": "str"},
                "pool": {"type": "str"},
                "volume_type": {"type": "str", "choices": ["container", "virtual-machine", "image", "custom"]},
                "target": {"type": "str"},
                "fingerprint": {"type": "str"},
                "authentication_method": {"type": "str", "choices": ["tls", "oidc", "bearer"]},
                "identifier": {"type": "str"},
            },
        },
        "permissions_mode": {"type": "str", "default": "exact", "choices": ["exact", "merge"]},
    }


def main() -> None:
    """Run the module."""
    mod = LXDModule(get_argument_spec(), extensions=["access_management"])
    group = AuthGroupModule(mod)
    if mod.params["state"] == "present":
        mod.run(group.present)
    else:
        mod.run(group.absent)


if __name__ == "__main__":
    main()
