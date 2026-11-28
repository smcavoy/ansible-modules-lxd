# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_auth_identity: the create-only warning of O(pending), the join token as a secret in the docs, and the option authentication_method."""

from __future__ import annotations

import base64

import pytest
import yaml  # type: ignore[import-untyped]

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_auth_identity

TLS = "/1.0/auth/identities/tls/laptop"
PENDING = {"authentication_method": "tls", "name": "laptop", "pending": True}
WARNING = "pending applies only on create"


def pem(der: bytes) -> str:
    """A PEM block around some bytes. The module only decodes it to hash it."""
    return "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(der).decode() + "\n-----END CERTIFICATE-----"


def create_only_warnings(result: dict) -> list[str]:
    return [str(item) for item in result.get("warnings", []) if WARNING in str(item)]


def test_second_run_on_a_pending_identity_has_no_warning(lxd, run):
    result = run(lxd_auth_identity, PENDING)
    assert result["changed"] is True and result["join_token"], result
    assert lxd.get(TLS)["type"] == "Client certificate (pending)"

    del lxd.requests[:]
    result = run(lxd_auth_identity, PENDING)
    assert result["changed"] is False, result
    assert "join_token" not in result
    assert lxd.writes() == []
    # Before: the module warned on each run with pending=true, also when the identity still waited for its token.
    assert create_only_warnings(result) == [], result


def test_groups_of_a_pending_identity_change_without_a_warning(lxd, run):
    run(lxd_auth_identity, PENDING)
    for args in (dict(PENDING, groups=["ops"]), {"authentication_method": "tls", "name": "laptop", "groups": ["dev"]}):
        result = run(lxd_auth_identity, args)
        assert result["changed"] is True, result
        assert create_only_warnings(result) == [], result
    assert lxd.get(TLS)["groups"] == ["dev"]
    assert lxd.get(TLS)["type"] == "Client certificate (pending)"


def test_pending_on_an_identity_that_does_not_wait_warns(lxd, run):
    run(lxd_auth_identity, {"authentication_method": "tls", "name": "laptop", "certificate": pem(b"cert-one")})
    assert lxd.get(TLS)["type"] == "Client certificate"
    del lxd.requests[:]
    result = run(lxd_auth_identity, PENDING)
    assert result["changed"] is False, result
    assert "join_token" not in result
    assert lxd.writes() == []
    assert len(create_only_warnings(result)) == 1, result


def test_the_docs_call_the_join_token_a_secret():
    docs = yaml.safe_load(lxd_auth_identity.DOCUMENTATION)
    returns = yaml.safe_load(lxd_auth_identity.RETURN)
    examples = yaml.safe_load(lxd_auth_identity.EXAMPLES)
    # The same words as lxd_trust_token, lxd_cluster_join_token and lxd_auth_identity_token.
    assert any("This is a secret." in line for line in returns["join_token"]["description"])
    assert any("token is a secret" in note and "no_log=true" in note for note in docs.get("notes", []))
    pending_tasks = [task for task in examples if task["smcavoy.lxd.lxd_auth_identity"].get("pending")]
    assert pending_tasks and all(task.get("no_log") is True for task in pending_tasks)


# The option authentication_method, and its old name type as an alias.

BEARER = "/1.0/auth/identities/bearer/ci"
ALIAS_WARNING = "Both option authentication_method and its alias type are set."


def messages(result: dict) -> list[str]:
    """The warning texts of a result. ansible-core 2.19 returns objects, older versions strings."""
    return [item["event"]["msg"] if isinstance(item, dict) else str(item) for item in result.get("warnings", [])]


def test_authentication_method_names_the_identity_kind(lxd, run):
    result = run(lxd_auth_identity, {"authentication_method": "bearer", "name": "ci", "groups": ["ops"]})
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert lxd.get(BEARER)["groups"] == ["ops"]
    # The returned object is the identity of LXD: there type is another field than the authentication method.
    assert result["identity"]["authentication_method"] == "bearer"
    assert result["identity"]["type"] == "Client token bearer"
    assert ALIAS_WARNING not in messages(result)


def test_the_old_name_type_is_an_alias_with_the_same_result(lxd, run):
    new = run(lxd_auth_identity, {"authentication_method": "bearer", "name": "ci", "groups": ["ops"]})
    assert new.get("changed") is True, new
    del lxd.requests[:]
    old = run(lxd_auth_identity, {"type": "bearer", "name": "ci", "groups": ["ops"]})
    assert old["changed"] is False, old
    assert lxd.writes() == []
    assert old["identity"] == new["identity"]
    assert old["invocation"]["module_args"]["authentication_method"] == "bearer"
    assert ALIAS_WARNING not in messages(old)

    # A create and a delete through the old name act on the same object as the new name.
    assert run(lxd_auth_identity, {"type": "bearer", "name": "ci", "state": "absent"})["changed"] is True
    assert lxd.get(BEARER) is None
    assert run(lxd_auth_identity, {"type": "bearer", "name": "ci"})["changed"] is True
    assert run(lxd_auth_identity, {"authentication_method": "bearer", "name": "ci"})["changed"] is False


@pytest.mark.parametrize("first", ["authentication_method", "type"])
def test_both_names_with_different_values_use_the_alias_and_warn(lxd, run, first):
    # This is the rule of ansible-core for an option and its alias in one task: the value of the alias wins, with a warning.
    values = {"authentication_method": "tls", "type": "bearer"}
    second = "type" if first == "authentication_method" else "authentication_method"
    result = run(lxd_auth_identity, {first: values[first], second: values[second], "name": "ci"})
    assert result.get("changed") is True, result
    assert ALIAS_WARNING in messages(result)
    assert result["invocation"]["module_args"]["authentication_method"] == "bearer"
    assert result["identity"]["authentication_method"] == "bearer"
    assert lxd.get(BEARER) is not None
    assert lxd.get("/1.0/auth/identities/tls/ci") is None


def test_the_name_is_required_under_its_new_name(lxd, run):
    result = run(lxd_auth_identity, {"name": "ci"})
    assert result.get("failed") is True, result
    assert result["msg"] == "missing required arguments: authentication_method"


def test_docs_and_argument_spec_agree_on_the_alias():
    options = yaml.safe_load(lxd_auth_identity.DOCUMENTATION)["options"]
    spec = lxd_auth_identity.get_argument_spec()
    assert "type" not in options and "type" not in spec
    assert options["authentication_method"]["aliases"] == ["type"]
    assert spec["authentication_method"]["aliases"] == ["type"]
    assert options["authentication_method"]["choices"] == spec["authentication_method"]["choices"] == ["tls", "bearer", "oidc"]
    for task in yaml.safe_load(lxd_auth_identity.EXAMPLES):
        assert "type" not in task["smcavoy.lxd.lxd_auth_identity"], task
