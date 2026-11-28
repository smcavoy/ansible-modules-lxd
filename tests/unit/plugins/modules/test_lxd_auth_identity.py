# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_auth_identity: the create-only warning of O(pending), and the join token as a secret in the docs."""

from __future__ import annotations

import base64

import yaml  # type: ignore[import-untyped]

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_auth_identity

TLS = "/1.0/auth/identities/tls/laptop"
PENDING = {"type": "tls", "name": "laptop", "pending": True}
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
    for args in (dict(PENDING, groups=["ops"]), {"type": "tls", "name": "laptop", "groups": ["dev"]}):
        result = run(lxd_auth_identity, args)
        assert result["changed"] is True, result
        assert create_only_warnings(result) == [], result
    assert lxd.get(TLS)["groups"] == ["dev"]
    assert lxd.get(TLS)["type"] == "Client certificate (pending)"


def test_pending_on_an_identity_that_does_not_wait_warns(lxd, run):
    run(lxd_auth_identity, {"type": "tls", "name": "laptop", "certificate": pem(b"cert-one")})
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
