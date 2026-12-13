# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_server_config and the refusal of LXD 6.10.3 to change oidc.issuer while OIDC identities exist (issue 74)."""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClient
from ansible_collections.smcavoy.lxd.plugins.modules import lxd_server_config

ISSUER = "https://idp.example/realms/lxd"
REFUSAL = "OIDC issuer cannot be changed while OIDC identities exist"


@pytest.fixture(autouse=True)
def real_extension_check(lxd, monkeypatch):
    """The lxd fixture makes every extension present. These tests need the extensions of the in-memory server."""
    monkeypatch.setattr(LXDClient, "missing_extensions", lambda self, names: [n for n in names if n not in (self.server().get("api_extensions") or [])])


@pytest.fixture
def oidc(lxd):
    """An LXD 6.10.3 server with an issuer and one OIDC identity."""
    lxd.server_info["api_extensions"].append("oidc_email_verification_claim")
    lxd.server_info["config"] = {"oidc.issuer": ISSUER, "oidc.client.id": "lxd"}
    lxd.add("/1.0/auth/identities/oidc/alice", {"name": "alice", "authentication_method": "oidc", "type": "OIDC client", "groups": []})
    return lxd


@pytest.mark.parametrize("issuer", [ISSUER + "/other", None], ids=["change", "removal"])
def test_check_mode_predicts_the_refusal(oidc, run, issuer):
    real = run(lxd_server_config, {"config": {"oidc.issuer": issuer}})
    assert real.get("failed") is True, real
    assert REFUSAL in real["msg"]

    result = run(lxd_server_config, {"config": {"oidc.issuer": issuer}}, check_mode=True)
    # Before: changed, and no failure.
    assert result.get("failed") is True, result
    assert REFUSAL in result["msg"]
    assert "alice" in result["msg"]
    assert oidc.server_info["config"]["oidc.issuer"] == ISSUER


def test_check_mode_predicts_the_change_without_an_oidc_identity(oidc, run):
    del oidc.objects[oidc.key("/1.0/auth/identities/oidc/alice", None)]
    result = run(lxd_server_config, {"config": {"oidc.issuer": ISSUER + "/other"}}, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True


def test_check_mode_predicts_the_change_on_a_server_without_the_refusal(oidc, run):
    # LXD 6.10.2 and older have no such refusal and no such extension.
    oidc.server_info["api_extensions"].remove("oidc_email_verification_claim")
    result = run(lxd_server_config, {"config": {"oidc.issuer": ISSUER + "/other"}}, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True


def test_another_key_needs_no_read_of_the_identities(oidc, run):
    result = run(lxd_server_config, {"config": {"oidc.client.id": "other"}}, check_mode=True)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert not [request for request in oidc.requests if request[1].startswith("/1.0/auth/identities")]
