# lxd_auth_group

## 1. Purpose

Create, update, and delete authorization groups with their permissions.

## 2. API

| Path | Method | Response | Use |
|---|---|---|---|
| `/1.0/auth/groups/{name}` | `GET` | sync, `ETag` | Read. |
| `/1.0/auth/groups` | `POST` | sync `201` | Create. |
| `/1.0/auth/groups/{name}` | `PUT` | sync, checks `If-Match` | Update `description` and `permissions`. |
| `/1.0/auth/groups/{name}` | `DELETE` | sync | Delete. |

Required API extensions: `access_management`.

## 3. Identity

`name`. Groups are global.

## 4. Options

| Option | Type | Default | Required | Rule |
|---|---|---|---|---|
| `name` | str | | yes | The group name. |
| `state` | str | `present` | no | `present` or `absent`. |
| `description` | str | | no | `null` means "do not manage". |
| `permissions` | list of dict | | no | Each item has `entity_type`, `entitlement`, and either `url` or the fields of its entity type. `null` means "do not manage". |
| `permissions_mode` | str | `exact` | no | `exact` sets the list. `merge` adds the items and keeps the others. |

### 4.1 Sub-options of a permission

| Sub-option | Type | Required | Rule |
|---|---|---|---|
| `entity_type` | str | yes | The entity type of LXD. |
| `entitlement` | str | yes | The entitlement. LXD checks it. |
| `url` | str | no | The API URL of the entity. Valid for every entity type. Not together with a field. |
| `name` | str | by type | The plain name of the entity. |
| `project` | str | by type | The project of the entity. No default. |
| `pool` | str | by type | The storage pool. |
| `volume_type` | str | by type | `container`, `virtual-machine`, `image`, or `custom`. |
| `target` | str | no | The cluster member of a volume on a pool that is local to each member. Only `storage_volume` takes it (see 4.2 for `storage_bucket`). |
| `fingerprint` | str | by type | 64 hexadecimal characters. The module sends lower case. |
| `authentication_method` | str | by type | `tls`, `oidc`, or `bearer`. |
| `identifier` | str | by type | The identifier of an identity: the certificate fingerprint (`tls`), the email address (`oidc`), or the UUID (`bearer`). |

No sub-option has an alias. The new sub-options have `version_added: 0.3.0`.

Example permissions:

```yaml
- {entity_type: project, name: web, entitlement: operator}
- {entity_type: instance, name: web01, project: web, entitlement: can_view}
- {entity_type: project, url: /1.0/projects/web, entitlement: operator}
```

### 4.2 The entity types

The module has one table, `ENTITY_FORMS`. It drives the validation and the URL. It follows `shared/entity/type.go` and
`lxd/auth/entitlements_generated.go` of LXD 6.10.2: these 20 entity types can get a permission.

| Entity type | URL | Required fields | `project` in the query |
|---|---|---|---|
| `server` | `/1.0` | none | no |
| `project` | `/1.0/projects/{name}` | `name` | no |
| `storage_pool` | `/1.0/storage-pools/{name}` | `name` | no |
| `group` | `/1.0/auth/groups/{name}` | `name` | no |
| `identity_provider_group` | `/1.0/auth/identity-provider-groups/{name}` | `name` | no |
| `cluster_link` | `/1.0/cluster/links/{name}` | `name` | no |
| `image_registry` | `/1.0/image-registries/{name}` | `name` | no |
| `instance` | `/1.0/instances/{name}` | `name`, `project` | yes |
| `profile` | `/1.0/profiles/{name}` | `name`, `project` | yes |
| `network` | `/1.0/networks/{name}` | `name`, `project` | yes |
| `network_acl` | `/1.0/network-acls/{name}` | `name`, `project` | yes |
| `network_zone` | `/1.0/network-zones/{name}` | `name`, `project` | yes |
| `image_alias` | `/1.0/images/aliases/{name}` | `name`, `project` | yes |
| `placement_group` | `/1.0/placement-groups/{name}` | `name`, `project` | yes |
| `replicator` | `/1.0/replicators/{name}` | `name`, `project` | yes |
| `storage_bucket` | `/1.0/storage-pools/{pool}/buckets/{name}` | `pool`, `name`, `project` | yes |
| `storage_volume` | `/1.0/storage-pools/{pool}/volumes/{volume_type}/{name}` | `pool`, `volume_type`, `name`, `project`; optional `target` | yes, and `target` when set |
| `image` | `/1.0/images/{fingerprint}` | `fingerprint`, `project` | yes |
| `certificate` | `/1.0/certificates/{fingerprint}` | `fingerprint` | no |
| `identity` | `/1.0/auth/identities/{authentication_method}/{identifier}` | `authentication_method`, `identifier` | no |

LXD 6.10.2 grants no permission on these 9 entity types (`NO_PERMISSION_TYPES`): `container`, `instance_backup`, `instance_snapshot`,
`cluster_member`, `cluster_group`, `storage_volume_backup`, `storage_volume_snapshot`, `operation`, `warning`.

An entity type that is not in one of the two lists is not known to the module. It works with `url` only. A new entity type of LXD
needs a new row in the table before it can take fields.

`storage_bucket` has no `target`, and this is not a gap. Checked on 2026-11-28 in the source of LXD 6.10.2 and on live servers
(a standalone server and a cluster, each with a `cephobject` pool):

- Only the driver `cephobject` has buckets (`Buckets: true` in `lxd/storage/drivers/driver_cephobject.go`; `false` in `dir`, `btrfs`,
  `zfs` and `lvm`). LXD 6.8 removed the local buckets with MinIO and `core.storage_buckets_address`, and it does not start on a
  database that still holds a local bucket (`checkNoLocalStorageBuckets` in `lxd/db/cluster/open.go`). A bucket create on a local
  pool fails with "Storage pool does not support buckets".
- LXD writes each bucket without a member (`CreateStoragePoolBucket` in `lxd/db/storage_buckets.go` always sets `node_id` to
  NULL). The `location` of a bucket is empty, also in a cluster.
- So LXD finds a bucket only for a URL without `target` (`idFromURLQuery` in `lxd/db/cluster/entity_type_storage_bucket.go`
  compares the member name with the `target` of the URL), and it returns the URL without `target` (`requiresLocation` in
  `shared/entity/type.go` is true only for the three volume types). The URL that LXD returns is the URL that LXD accepts.
- A permission `url` with `&target=<member>` on a bucket fails: "Could not resolve permission URLs: Failed finding entity ID" for
  `can_view`, and "the entity cannot be viewed by the group" for another entitlement (LXD builds the URL again without `target`
  for that check, so this text names the URL without `target`).

### 4.3 Validation of a permission

The module checks every permission before the first request about the group, so also in check mode and when the group does not
exist. The check runs after the connection to the server, as in every module. Each failure names the list position (from 0) and
the entity type, for example `permissions[1]: entity type certificate does not take project. It takes: fingerprint.`

| Case | Result |
|---|---|
| `url` and a field in one permission. | Fail. |
| A field that the entity type does not take. | Fail. The message lists the fields of the type. For `server`: "It takes no field." |
| A required field is absent or an empty string. | Fail. `project` has no default: a permission gives access, and a default project could give access to the wrong entity. `project: default` is valid. |
| No `url` and no field. | Fail, except for `server`: it means `/1.0`. |
| Fields, or nothing, with an entity type that the module does not know. | Fail: "Give url." |
| Fields, or nothing, with one of the 9 entity types without permissions. | Fail: LXD grants no permission on that type. |
| `url` with one of these 9 types, or with an unknown type. | No check. The module sends it and LXD answers. |
| `fingerprint` is not 64 hexadecimal characters. | Fail. Upper case is valid; the module sends lower case, because LXD does not find an upper-case fingerprint. |
| `volume_type` or `authentication_method` outside its choices. | Fail (the argument spec). |

An empty `target` means no `target`.

### 4.4 From fields to the URL

The module percent-encodes each field value with `quote(value, safe="")`. So a field takes the plain name: `team/web` gives
`team%2Fweb`. The module does not decode a field: the name `a%2Fb` gives `a%252Fb`. `project` and `target` go into the query.
After this step a permission by fields is a normal permission with `url`, and the rules below hold for both forms. A permission
by fields and a permission by `url` for the same entity and entitlement are one permission.

The module accepts `url` with or without the `?project=` query. It compares the normalized form.
The normalized form has no `project=default`, a sorted query (so `project` before `target`), and each path segment percent-encoded
(decoded first, so `a:b`, `a%3Ab` and `a%3ab` are one name). The module sends this form, also for the permissions that it read from
LXD: LXD 6.10.2 returns `:`, `@`, `+` and `=` not encoded, and refuses a raw `:` or a raw space in a request for an entity of a project.
In a `url`, a `/` inside a name must be written as `%2F`; a raw `/` separates two path segments.

## 5. Computed keys

None.

## 6. Behavior per state

### `present`

| Case | Action |
|---|---|
| Absent | `POST /1.0/auth/groups` with `name`, `description`, and `permissions`. |
| Present, same | No request. `changed: false`. |
| Present, different | `PUT` with `description` and `permissions`. |

The module compares `permissions` as a set.
Group members are not managed here. `lxd_auth_identity` sets the groups of an identity.

### `absent`

| Case | Action |
|---|---|
| Absent | No request. `changed: false`. |
| Present | `DELETE`. |

## 7. Check and diff mode

The diff holds `description` and `permissions`, sorted.

## 8. Return values

| Key | Type | Rule |
|---|---|---|
| `group` | dict | The group from `GET`, with `identities` and `identity_provider_groups`. `null` after a delete. |

```yaml
group:
  name: web-operators
  description: Operators of the web project
  permissions:
    - entity_type: project
      url: /1.0/projects/web
      entitlement: operator
  identities:
    tls:
      - alice
  identity_provider_groups: []
```

## 9. Errors

| Case | Message |
|---|---|
| A permission for an entity that does not exist. | The LXD validation error. |
| A permission other than server admin on `admins`. | The LXD error `The admins group can only be granted the server admin permission` |
| A bad entitlement for the entity type. | The LXD validation error. |
| A permission that is not valid (section 4.3). | The message of the module, with the list position and the entity type. No request about the group. |
| LXD refuses a permission because the group cannot view the entity or its project ("... but the entity cannot be viewed by the group", or "Members of the group cannot view ..."). | The LXD error, then a hint: the group also needs a permission that lets it view the project of the entity, for example `can_view` on the project. When the error names an entity outside a project, the hint names the entity. |

LXD grants a permission on an entity of a project only when the same group can view the project. On LXD 6.10.2 these give the view:
`can_view`, `viewer`, `operator`, `can_edit` or `can_delete` on the project, and `admin`, `viewer`, `can_view_projects` or
`project_manager` on the server.

## 10. Cluster behavior

None.

## 11. Tests

Fixture: `lxd/standalone`. Standard cases C1 to C5 and C9 to C12. Skip C6 to C8, because groups have no config.

| ID | Goal | Pass when |
|---|---|---|
| AG1 | Permissions in another order make no change. | `changed` is false. |
| AG2 | `permissions_mode: merge` keeps a permission that the API added. | The old permission stays. |
| AG3 | A member identity gets the access. | A request with the identity certificate to the project gives `200`. |
| AF1 | A permission by fields for each entity type that a standalone server without OVN can hold, in a project that is not `default`. | LXD holds the URL of each entity. |
| AF2 | The same list again, in both modes. | `changed` is false. |
| AF3 | The same permissions by `url`, and both forms in one list. | `changed` is false. |
| AF4, AF5 | An entity that does not exist; a bad entitlement. | The LXD error. |
| AF6 | A group that cannot view the project of the entity. | The LXD error with the hint. No group. |
| AF7 to AF10 | Not valid permissions, one in check mode for a group that does not exist. | The message of the module. |
| AF11 | `url` with an entity type without permissions. | The LXD error. |
| AG10 | A permission on an OIDC identity that a login made, by fields (`authentication_method: oidc`, `identifier`: the email address). Target `lxd_auth_oidc`. | LXD holds the URL of the identity. The same permission by fields, by `url`, by `url` with `%40`, and in both forms makes no change. An identity that does not exist gives the LXD error. |
| BP1 | A permission on a storage bucket of a project that is not `default`, by fields (`pool`, `name`, `project`). Target `lxd_storage_bucket`, fixture `lxd/ceph`. | LXD holds the URL of the bucket, and the same URL is in the permissions that LXD offers. |
| BP2 | The same permissions again: by fields in both modes, by `url`, and both forms in one list. | `changed` is false. |
| BP3 | A bucket that does not exist. | The LXD error. |
| BP4 | The bucket is deleted. | LXD removed the permission. The group task without it makes no change. |
| BP5 | The permission on the bucket with `target`: a `url` with `&target=<member>`, and the field `target`. Runs before BP4. | The location of the bucket is empty. LXD answers "Could not resolve permission URLs" for the `url`. The module refuses the field. The group is as before. |
| BP6 | A later task adds a `server` permission to the group that holds the permission on the bucket (merge mode); the same again; the three permissions in exact mode; a change of the description alone. Runs before BP4. | The group has the new permission and the permission on the bucket. The repeated tasks make no change. |

The target `lxd_auth_group` cannot hold `network` in a project of its own (needs OVN), `placement_group` (needs a cluster),
`cluster_link` and `replicator` (need a second server), and a `storage_volume` with `target` (needs a cluster). A `storage_bucket`
needs Ceph, so its cases (BP1 to BP6) are in the target `lxd_storage_bucket`. An OIDC `identity` needs a login, so its case (AG10)
is in the target `lxd_auth_oidc`. The unit tests cover all 20 types.

## 12. Hardware exceptions

None.

## 13. Open questions

1. Should `permissions_mode` default to `exact`, as here, or to `merge`, like `config_mode`? A permission list is a security boundary, so this spec uses `exact`.
