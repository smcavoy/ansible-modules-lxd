# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_auth_group: a permission that names its entity with fields in place of a URL."""

from __future__ import annotations

from urllib.parse import unquote

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_auth_group

FP = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
# Valid values for a field that an entity type does not take: the test must fail on the field, not on the value.
SPARE = {
    "name": "x",
    "project": "web",
    "pool": "fast",
    "volume_type": "custom",
    "target": "m1",
    "fingerprint": FP,
    "identifier": "alice@example.org",
    "authentication_method": "oidc",
}

# For each entity type: the required fields, the URL that the module makes from them, and the URL that it sends to LXD.
# The URLs are written by hand from shared/entity/type.go of LXD 6.10.2. They are not computed from the table of the module.
CASES = {
    "server": ({}, "/1.0"),
    "project": ({"name": "web"}, "/1.0/projects/web"),
    "storage_pool": ({"name": "fast"}, "/1.0/storage-pools/fast"),
    "group": ({"name": "ops"}, "/1.0/auth/groups/ops"),
    "identity_provider_group": ({"name": "staff"}, "/1.0/auth/identity-provider-groups/staff"),
    "cluster_link": ({"name": "site-b"}, "/1.0/cluster/links/site-b"),
    "image_registry": ({"name": "mirror"}, "/1.0/image-registries/mirror"),
    "instance": ({"name": "c1", "project": "web"}, "/1.0/instances/c1?project=web"),
    "profile": ({"name": "small", "project": "web"}, "/1.0/profiles/small?project=web"),
    "network": ({"name": "br1", "project": "web"}, "/1.0/networks/br1?project=web"),
    "network_acl": ({"name": "allow-web", "project": "web"}, "/1.0/network-acls/allow-web?project=web"),
    "network_zone": ({"name": "example.org", "project": "web"}, "/1.0/network-zones/example.org?project=web"),
    "image_alias": ({"name": "alpine", "project": "web"}, "/1.0/images/aliases/alpine?project=web"),
    "placement_group": ({"name": "spread", "project": "web"}, "/1.0/placement-groups/spread?project=web"),
    "replicator": ({"name": "nightly", "project": "web"}, "/1.0/replicators/nightly?project=web"),
    "storage_bucket": ({"pool": "fast", "name": "logs", "project": "web"}, "/1.0/storage-pools/fast/buckets/logs?project=web"),
    "storage_volume": (
        {"pool": "fast", "volume_type": "custom", "name": "data", "project": "web"},
        "/1.0/storage-pools/fast/volumes/custom/data?project=web",
    ),
    "image": ({"fingerprint": FP, "project": "web"}, f"/1.0/images/{FP}?project=web"),
    "certificate": ({"fingerprint": FP}, f"/1.0/certificates/{FP}"),
    "identity": ({"authentication_method": "oidc", "identifier": "alice@example.org"}, "/1.0/auth/identities/oidc/alice%40example.org"),
}
OPTIONAL = {"storage_volume": ("target",)}
NO_PERMISSION = (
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
WEB_VIEW = {"entity_type": "project", "url": "/1.0/projects/web", "entitlement": "can_view"}
DEFAULT_VIEW = {"entity_type": "project", "url": "/1.0/projects/default", "entitlement": "can_view"}


def perm(entity_type, entitlement="can_view", **fields):
    return dict({"entity_type": entity_type, "entitlement": entitlement}, **fields)


def group_requests(lxd):
    """Return the requests about groups. A task that fails on its input sends none."""
    return [request for request in lxd.requests if "/auth/groups" in request[1]]


def assert_refused(lxd, result, *texts):
    assert result.get("failed") is True, result
    for text in texts:
        assert text in result["msg"], result["msg"]
    assert group_requests(lxd) == []


def test_the_table_of_the_module_holds_the_20_entity_types_of_lxd():
    assert sorted(lxd_auth_group.ENTITY_FORMS) == sorted(CASES)
    assert len(CASES) == 20
    assert sorted(lxd_auth_group.NO_PERMISSION_TYPES) == sorted(NO_PERMISSION)
    assert not set(NO_PERMISSION) & set(CASES)
    spec = lxd_auth_group.get_argument_spec()["permissions"]["options"]
    assert sorted(spec) == sorted(("entity_type", "entitlement", "url") + lxd_auth_group.FIELD_OPTIONS)
    assert sorted(lxd_auth_group.FIELD_OPTIONS) == sorted(SPARE)
    assert spec["url"].get("required") is not True
    assert all("aliases" not in option and "default" not in option for option in spec.values())


@pytest.mark.parametrize("entity_type", sorted(CASES))
def test_fields_give_the_exact_url(lxd, run, entity_type):
    fields, url = CASES[entity_type]
    assert lxd_auth_group.permission_url(0, perm(entity_type, **fields)) == url
    wanted = [WEB_VIEW, perm(entity_type, **fields)]
    check = run(lxd_auth_group, {"name": "ops", "permissions": wanted}, check_mode=True, diff=True)
    assert check.get("failed") is not True, check
    assert check["changed"] is True
    assert url in [item["url"] for item in check["diff"]["after"]["permissions"]]
    assert lxd.writes() == []
    result = run(lxd_auth_group, {"name": "ops", "permissions": wanted})
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    (method, path, body) = lxd.writes()[0]
    assert (method, path) == ("POST", "/1.0/auth/groups")
    assert {"entity_type": entity_type, "url": url, "entitlement": "can_view"} in body["permissions"]
    # The return value is the group of LXD: each permission has entity_type, url and entitlement, and no field.
    assert all(sorted(item) == ["entitlement", "entity_type", "url"] for item in result["group"]["permissions"])
    # LXD returns some characters of a name not encoded (the "@" of an email address).
    assert unquote(url) in [unquote(item["url"]) for item in result["group"]["permissions"]]
    # The same entity with fields and then with its URL: no change.
    del lxd.requests[:]
    for form in (perm(entity_type, **fields), perm(entity_type, url=url)):
        again = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, form]})
        assert again.get("failed") is not True, again
        assert again["changed"] is False, again
    assert lxd.writes() == []


@pytest.mark.parametrize(("entity_type", "field"), [(entity_type, field) for entity_type in sorted(CASES) for field in CASES[entity_type][0]])
@pytest.mark.parametrize("empty", ["absent", ""])
def test_an_absent_required_field_fails(lxd, run, entity_type, field, empty):
    fields = dict(CASES[entity_type][0])
    if empty == "absent":
        del fields[field]
    else:
        fields[field] = ""
    result = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, perm(entity_type, **fields)]})
    if empty == "" and field in ("volume_type", "authentication_method"):
        # ansible-core checks the choices first.
        assert result.get("failed") is True, result
        assert f"value of {field} must be one of" in result["msg"]
        assert lxd.requests == []
        return
    text = f"needs {field}." if fields else "needs url or its fields."
    assert_refused(lxd, result, f"permissions[1]: entity type {entity_type} {text}", "It takes: " + ", ".join(CASES[entity_type][0]))


@pytest.mark.parametrize(
    ("entity_type", "field"),
    [
        (entity_type, field)
        for entity_type in sorted(CASES)
        for field in sorted(SPARE)
        if field not in CASES[entity_type][0] and field not in OPTIONAL.get(entity_type, ())
    ],
)
def test_a_field_that_the_entity_type_does_not_take_fails(lxd, run, entity_type, field):
    fields = dict(CASES[entity_type][0], **{field: SPARE[field]})
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm(entity_type, **fields)]})
    assert_refused(lxd, result, f"permissions[0]: entity type {entity_type} does not take {field}.")


def test_the_message_names_the_fields_of_the_entity_type(lxd, run):
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("certificate", fingerprint=FP, project="web")]})
    assert result["msg"] == "permissions[0]: entity type certificate does not take project. It takes: fingerprint."
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("server"), perm("server", name="x", pool="p")]})
    assert result["msg"] == "permissions[1]: entity type server does not take name, pool. It takes no field."
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("storage_volume", name="data", project="web")]})
    assert result["msg"] == "permissions[0]: entity type storage_volume needs pool, volume_type. It takes: pool, volume_type, name, project, target."
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("instance")]})
    assert result["msg"] == "permissions[0]: entity type instance needs url or its fields. It takes: name, project."
    assert group_requests(lxd) == []


@pytest.mark.parametrize("entity_type", sorted(CASES))
def test_url_and_fields_in_one_permission_fail(lxd, run, entity_type):
    fields, url = CASES[entity_type]
    fields = fields or {"name": "x"}
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm(entity_type, url=url, **fields)]})
    assert_refused(lxd, result, f"permissions[0]: entity type {entity_type} has url and ", "Give url or the fields, not both.")


def test_the_project_has_no_default(lxd, run):
    result = run(lxd_auth_group, {"name": "ops", "permissions": [DEFAULT_VIEW, perm("instance", name="c1")]})
    assert_refused(lxd, result, "permissions[1]: entity type instance needs project.")
    # The default project by its name is valid. The module sends the URL without project=default, as for the url form.
    assert lxd_auth_group.permission_url(0, perm("instance", name="c1", project="default")) == "/1.0/instances/c1?project=default"
    result = run(lxd_auth_group, {"name": "ops", "permissions": [DEFAULT_VIEW, perm("instance", name="c1", project="default")]})
    assert result.get("failed") is not True, result
    assert {"entity_type": "instance", "url": "/1.0/instances/c1", "entitlement": "can_view"} in lxd.writes()[0][2]["permissions"]


@pytest.mark.parametrize(
    ("name", "sent", "stored"),
    [
        ("team/web", "/1.0/images/aliases/team%2Fweb?project=web", "/1.0/images/aliases/team%2Fweb?project=web"),
        ("a:b", "/1.0/images/aliases/a%3Ab?project=web", "/1.0/images/aliases/a:b?project=web"),
        ("a b", "/1.0/images/aliases/a%20b?project=web", "/1.0/images/aliases/a%20b?project=web"),
        ("a@b+c=d", "/1.0/images/aliases/a%40b%2Bc%3Dd?project=web", "/1.0/images/aliases/a@b+c=d?project=web"),
        ("50%", "/1.0/images/aliases/50%25?project=web", "/1.0/images/aliases/50%25?project=web"),
        # A name that looks encoded is a plain name too: the module does not decode a field.
        ("a%2Fb", "/1.0/images/aliases/a%252Fb?project=web", "/1.0/images/aliases/a%252Fb?project=web"),
    ],
)
def test_a_field_takes_the_plain_name(lxd, run, name, sent, stored):
    wanted = [WEB_VIEW, perm("image_alias", name=name, project="web")]
    assert lxd_auth_group.permission_url(1, wanted[1]) == sent
    result = run(lxd_auth_group, {"name": "ops", "permissions": wanted})
    assert result.get("failed") is not True, result
    assert {"entity_type": "image_alias", "url": sent, "entitlement": "can_view"} in lxd.writes()[0][2]["permissions"]
    assert stored in [item["url"] for item in result["group"]["permissions"]]
    del lxd.requests[:]
    for form in (wanted[1], perm("image_alias", url=sent), perm("image_alias", url=stored)):
        for mode in ("exact", "merge"):
            again = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, form], "permissions_mode": mode})
            assert again.get("failed") is not True, again
            assert again["changed"] is False, (form, mode, again)
    assert lxd.writes() == []


def test_a_slash_in_each_part_of_a_volume_and_an_identity(lxd):
    volume = perm("storage_volume", pool="p/1", volume_type="custom", name="v/1", project="web", target="m1")
    assert lxd_auth_group.permission_url(0, volume) == "/1.0/storage-pools/p%2F1/volumes/custom/v%2F1?project=web&target=m1"
    identity = perm("identity", authentication_method="oidc", identifier="auth0|abc/def")
    assert lxd_auth_group.permission_url(0, identity) == "/1.0/auth/identities/oidc/auth0%7Cabc%2Fdef"
    assert lxd_auth_group.permission_url(0, perm("identity", authentication_method="tls", identifier=FP)) == f"/1.0/auth/identities/tls/{FP}"
    bearer = perm("identity", authentication_method="bearer", identifier="0b1e6ac2-3c0c-4d6a-9f0e-7a0f8f1d2c3b")
    assert lxd_auth_group.permission_url(0, bearer) == "/1.0/auth/identities/bearer/0b1e6ac2-3c0c-4d6a-9f0e-7a0f8f1d2c3b"


def test_a_volume_with_a_target(lxd, run):
    volume = perm("storage_volume", pool="local", volume_type="virtual-machine", name="vm1", project="web", target="m1")
    result = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, volume]})
    assert result.get("failed") is not True, result
    url = "/1.0/storage-pools/local/volumes/virtual-machine/vm1?project=web&target=m1"
    assert {"entity_type": "storage_volume", "url": url, "entitlement": "can_view"} in lxd.writes()[0][2]["permissions"]
    del lxd.requests[:]
    # The other order of the query is the same entity. An empty target is no target, which is another entity.
    other = perm("storage_volume", url="/1.0/storage-pools/local/volumes/virtual-machine/vm1?target=m1&project=web")
    assert run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, other]})["changed"] is False
    assert lxd.writes() == []
    assert lxd_auth_group.permission_url(0, dict(volume, target="")) == "/1.0/storage-pools/local/volumes/virtual-machine/vm1?project=web"
    assert run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, dict(volume, target="")]}, check_mode=True)["changed"] is True


def test_a_bucket_takes_no_target(lxd, run):
    # LXD 6.10.2 has buckets only on a cephobject pool, and it writes each bucket without a member (lxd/db/storage_buckets.go,
    # CreateStoragePoolBucket). So the URL of a bucket never has a target: LXD finds no bucket for a URL with one.
    assert lxd_auth_group.ENTITY_FORMS["storage_bucket"].optional == ()
    bucket = perm("storage_bucket", pool="fast", name="logs", project="web", target="m1")
    result = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, bucket]})
    assert_refused(lxd, result, "permissions[1]: entity type storage_bucket does not take target. It takes: pool, name, project.")
    # Only the three volume types of LXD need a location (requiresLocation in shared/entity/type.go), and of these only
    # storage_volume can get a permission. So storage_volume is the one row of the table with target.
    assert [entity_type for entity_type, form in lxd_auth_group.ENTITY_FORMS.items() if "target" in form.optional] == ["storage_volume"]


@pytest.mark.parametrize(("option", "value"), [("volume_type", "block"), ("authentication_method", "password")])
def test_a_value_outside_the_choices_fails(lxd, run, option, value):
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("server", **{option: value})]})
    assert result.get("failed") is True, result
    assert f"value of {option} must be one of" in result["msg"]
    assert lxd.requests == []


@pytest.mark.parametrize("entity_type", NO_PERMISSION)
def test_an_entity_type_that_can_get_no_permission(lxd, run, entity_type):
    text = f"permissions[0]: entity type {entity_type} can get no permission. LXD grants no permission on an entity of this type."
    for fields in ({"name": "x"}, {"name": "x", "project": "web"}, {}):
        result = run(lxd_auth_group, {"name": "ops", "permissions": [perm(entity_type, **fields)]})
        assert_refused(lxd, result, text)
    # With url the module sends the permission as before, and LXD answers.
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm(entity_type, url="/1.0/some/x")]})
    assert result.get("failed") is not True, result
    assert lxd.writes()[0][2]["permissions"] == [{"entity_type": entity_type, "url": "/1.0/some/x", "entitlement": "can_view"}]


def test_an_entity_type_that_the_module_does_not_know(lxd, run):
    for fields in ({"name": "x"}, {}):
        result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("gadget", **fields)]})
        assert_refused(lxd, result, "permissions[0]: entity type gadget is not known to this version of the module", "Give url.")
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("gadget", url="/1.0/gadgets/g1")]})
    assert result.get("failed") is not True, result
    assert lxd.writes()[0][2]["permissions"] == [{"entity_type": "gadget", "url": "/1.0/gadgets/g1", "entitlement": "can_view"}]


@pytest.mark.parametrize("entity_type", ["image", "certificate"])
@pytest.mark.parametrize("fingerprint", [FP[:12], FP[:63], FP + "0", "g" + FP[1:], FP[:32] + " " + FP[33:]])
def test_a_fingerprint_that_is_not_64_hex_characters_fails(lxd, run, entity_type, fingerprint):
    fields = dict(CASES[entity_type][0], fingerprint=fingerprint)
    result = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, perm(entity_type, **fields)]})
    assert_refused(lxd, result, f"permissions[1]: entity type {entity_type} needs the full fingerprint: 64 hexadecimal characters.")


@pytest.mark.parametrize("entity_type", ["image", "certificate"])
def test_a_fingerprint_in_upper_case_goes_out_in_lower_case(lxd, run, entity_type):
    fields, url = CASES[entity_type]
    upper = dict(fields, fingerprint=FP.upper())
    result = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, perm(entity_type, **upper)]})
    assert result.get("failed") is not True, result
    assert {"entity_type": entity_type, "url": url, "entitlement": "can_view"} in lxd.writes()[0][2]["permissions"]
    del lxd.requests[:]
    assert run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, perm(entity_type, **fields)]})["changed"] is False
    assert lxd.writes() == []


def test_a_field_entry_and_a_url_entry_for_one_entity_are_one_permission(lxd, run):
    wanted = [
        perm("project", name="default"),
        perm("project", url="/1.0/projects/default"),
        perm("instance", name="c1", project="default"),
        perm("instance", url="/1.0/instances/c1"),
        perm("instance", url="/1.0/instances/c1?project=default"),
        perm("image_alias", name="team/web", project="default"),
        perm("image_alias", url="/1.0/images/aliases/team%2Fweb"),
    ]
    result = run(lxd_auth_group, {"name": "ops", "permissions": wanted})
    assert result.get("failed") is not True, result
    assert lxd.writes()[0][2]["permissions"] == [
        {"entity_type": "image_alias", "url": "/1.0/images/aliases/team%2Fweb", "entitlement": "can_view"},
        {"entity_type": "instance", "url": "/1.0/instances/c1", "entitlement": "can_view"},
        {"entity_type": "project", "url": "/1.0/projects/default", "entitlement": "can_view"},
    ]
    del lxd.requests[:]
    for mode in ("exact", "merge"):
        again = run(lxd_auth_group, {"name": "ops", "permissions": wanted, "permissions_mode": mode})
        assert again["changed"] is False, again
    assert lxd.writes() == []
    # The other entitlement is another permission.
    more = run(lxd_auth_group, {"name": "ops", "permissions": [perm("instance", "operator", name="c1", project="default")], "permissions_mode": "merge"})
    assert more["changed"] is True
    assert len(more["group"]["permissions"]) == 4


def test_check_mode_validates_the_fields(lxd, run):
    # The group does not exist, and it exists: the same failure, and no request about the group.
    bad = [perm("instance", name="c1")]
    assert_refused(lxd, run(lxd_auth_group, {"name": "ops", "permissions": bad}, check_mode=True), "needs project")
    lxd.add("/1.0/auth/groups/ops", {"name": "ops", "description": "", "permissions": [], "identities": {}})
    del lxd.requests[:]
    for mode in ("exact", "merge"):
        assert_refused(lxd, run(lxd_auth_group, {"name": "ops", "permissions": bad, "permissions_mode": mode}, check_mode=True), "needs project")
        assert_refused(lxd, run(lxd_auth_group, {"name": "ops", "permissions": bad, "permissions_mode": mode}), "needs project")
    good = [WEB_VIEW, perm("instance", name="c1", project="web")]
    result = run(lxd_auth_group, {"name": "ops", "permissions": good}, check_mode=True, diff=True)
    assert result["changed"] is True
    assert result["diff"]["after"]["permissions"] == [
        {"entity_type": "instance", "url": "/1.0/instances/c1?project=web", "entitlement": "can_view"},
        {"entity_type": "project", "url": "/1.0/projects/web", "entitlement": "can_view"},
    ]
    assert lxd.writes() == []


VIEW_HINT = "The group also needs a permission that lets it view the project of the entity, for example can_view on the project."


def test_a_group_that_cannot_view_the_project_gets_a_hint(lxd, run):
    # LXD 6.10.2 (read from a live server): Entitlement "can_view" on entity type "instance" references
    # "/1.0/projects/web", but the entity cannot be viewed by the group
    one = [perm("instance", name="c1", project="web")]
    text = 'Entitlement "can_view" on entity type "instance" references "/1.0/projects/web", but the entity cannot be viewed by the group'
    result = run(lxd_auth_group, {"name": "ops", "permissions": one})
    assert result.get("failed") is True, result
    assert result["msg"] == f"{text}. {VIEW_HINT}"
    assert lxd.get("/1.0/auth/groups/ops") is None
    # Two permissions in one hidden project: LXD has another text.
    two = one + [perm("profile", url="/1.0/profiles/small?project=web")]
    result = run(lxd_auth_group, {"name": "ops", "permissions": two})
    assert result["msg"] == f'Members of the group cannot view "/1.0/projects/web", but 2 permissions reference this entity. {VIEW_HINT}'
    # For another entitlement LXD can name the instance in place of the project. The cure is the same.
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("instance", "operator", name="c1", project="web")]})
    assert result["msg"] == (
        'Entitlement "operator" on entity type "instance" references "/1.0/instances/c1?project=web", but the entity cannot be viewed by the group. '
        + VIEW_HINT
    )
    # A permission on the project that gives no view of it does not help.
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("project", "can_create_instances", name="web")] + one})
    assert result["msg"] == f"{text}. {VIEW_HINT}"
    assert lxd.get("/1.0/auth/groups/ops") is None
    # The same on an update, also in merge mode. The view of another project does not help.
    lxd.add("/1.0/auth/groups/ops", {"name": "ops", "description": "", "permissions": [dict(DEFAULT_VIEW)], "identities": {}})
    for mode in ("exact", "merge"):
        result = run(lxd_auth_group, {"name": "ops", "permissions": one, "permissions_mode": mode})
        assert result.get("failed") is True, result
        assert result["msg"] == f"{text}. {VIEW_HINT}"
    assert lxd.get("/1.0/auth/groups/ops")["permissions"] == [DEFAULT_VIEW]
    # With the view of the project, LXD takes the permission.
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("project", name="web")] + one})
    assert result.get("failed") is not True, result
    assert result["changed"] is True


BUCKET_HINT = "A storage bucket has no cluster member. Remove target from the url of the bucket."


@pytest.mark.parametrize("entitlement", ["can_view", "can_edit"])
def test_a_bucket_url_with_a_target_gets_the_hint_about_the_target(lxd, run, entitlement):
    # LXD 6.10.2 (read from a live server) finds no bucket for a URL with target. With can_view it says so. With another
    # entitlement it says that the group cannot view the entity, although the group can view the project.
    url = "/1.0/storage-pools/fast/buckets/logs?project=web&target=m1"
    result = run(lxd_auth_group, {"name": "ops", "permissions": [WEB_VIEW, perm("storage_bucket", entitlement, url=url)]})
    assert result.get("failed") is True, result
    assert result["msg"].endswith(". " + BUCKET_HINT), result["msg"]
    assert "/1.0/storage-pools/fast/buckets/logs" in result["msg"]
    assert "view the project" not in result["msg"]
    assert lxd.get("/1.0/auth/groups/ops") is None


def test_a_bucket_url_without_a_target_gets_no_hint_about_the_target(lxd, run):
    result = run(lxd_auth_group, {"name": "ops", "permissions": [perm("storage_bucket", pool="fast", name="logs", project="web")]})
    assert result.get("failed") is True, result
    assert result["msg"].endswith(VIEW_HINT), result["msg"]
    assert "cluster member" not in result["msg"]


def test_another_lxd_error_gets_no_hint(lxd, run):
    result = run(lxd_auth_group, {"name": "ops", "permissions": [DEFAULT_VIEW, perm("image_alias", url="/1.0/images/aliases/a b")]})
    assert result.get("failed") is not True, result
    lxd.break_connection("PUT", "/1.0/auth/groups/ops")
    result = run(lxd_auth_group, {"name": "ops", "description": "new"})
    assert result.get("failed") is True, result
    assert "The group also needs" not in result["msg"]
