# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_cluster_link: the return value pending when a task confirms a public link that exists."""

from __future__ import annotations

import base64
import hashlib

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_cluster_link

REMOTE_DER = b"the certificate of the other cluster"
REMOTE_PEM = "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(REMOTE_DER).decode() + "\n-----END CERTIFICATE-----"
REMOTE_FP = hashlib.sha256(REMOTE_DER).hexdigest()
PUBLIC = {"name": "site-b", "type": "public", "remote_address": "192.0.2.9:8443"}
CONFIRM = dict(PUBLIC, fingerprint=REMOTE_FP)


@pytest.fixture
def pending_link(lxd, run):
    """A public link that waits for its fingerprint."""
    lxd.link_remote_certificate = REMOTE_PEM
    result = run(lxd_cluster_link, PUBLIC)
    assert result["changed"] is True and result["pending"] is True, result
    del lxd.requests[:]
    return lxd


@pytest.mark.parametrize("extra", [{}, {"description": "mirror"}], ids=["confirm-only", "confirm-and-update"])
def test_confirm_of_a_public_link_returns_pending(pending_link, run, extra):
    # The docs promise pending for each run with state=present. Before: the run that only confirms returned no pending.
    result = run(lxd_cluster_link, dict(CONFIRM, **extra))
    assert result["changed"] is True, result
    assert result["pending"] is False
    assert "volatile.pending_certificate" not in result["link"]["config"]


@pytest.mark.parametrize("extra", [{}, {"description": "mirror"}], ids=["confirm-only", "confirm-and-update"])
def test_confirm_of_a_public_link_in_check_mode_predicts_a_link_that_does_not_wait(pending_link, run, extra):
    # Before: no pending for the run that only confirms, and pending=true with an update (the link of the server still waits).
    result = run(lxd_cluster_link, dict(CONFIRM, **extra), check_mode=True)
    assert result["changed"] is True, result
    assert result["pending"] is False
    assert pending_link.writes() == []
    # The link on the server still waits.
    assert run(lxd_cluster_link, PUBLIC)["pending"] is True
