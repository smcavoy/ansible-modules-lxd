# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""lxd_trust_certificate: the type of an entry that exists."""

from __future__ import annotations

import base64
import hashlib
import json

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_trust_certificate

DER = b"certificate one"
CERT = "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(DER).decode() + "\n-----END CERTIFICATE-----"
FP = hashlib.sha256(DER).hexdigest()
ENTRY = f"/1.0/certificates/{FP}"
WARNING = "type applies only on create"


def type_warnings(result: dict) -> list[str]:
    return [str(item) for item in result.get("warnings", []) if WARNING in str(item)]


@pytest.mark.parametrize(("first", "second"), [("client", "metrics"), ("metrics", "client")])
@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_another_type_on_an_entry_that_exists_is_a_warning_and_no_change(lxd, run, first, second, check_mode):
    # Seen live on LXD 6.10.2: a PUT or a PATCH with another type answers 403 "The certificate type cannot be changed".
    assert run(lxd_trust_certificate, {"certificate": CERT, "name": "ci", "type": first})["changed"] is True
    assert lxd.get(ENTRY)["type"] == first
    del lxd.requests[:]
    result = run(lxd_trust_certificate, {"certificate": CERT, "name": "ci", "type": second}, check_mode=check_mode, diff=True)
    # Before: check mode predicted a change, and the run failed with the answer of LXD.
    assert result.get("failed") is not True, result
    assert result["changed"] is False, result
    assert result["diff"]["before"] == result["diff"]["after"]
    assert result["certificate"]["type"] == first
    assert len(type_warnings(result)) == 1, result
    assert lxd.writes() == []
    assert lxd.get(ENTRY)["type"] == first


def test_another_type_does_not_stop_the_other_options(lxd, run):
    run(lxd_trust_certificate, {"certificate": CERT, "name": "ci"})
    del lxd.requests[:]
    result = run(lxd_trust_certificate, {"fingerprint": FP, "name": "renamed", "type": "metrics"}, diff=True)
    assert result["changed"] is True, result
    after = {"name": "renamed", "type": "client", "restricted": False, "projects": []}
    assert result["diff"]["after"] == after
    assert lxd.writes() == [("PUT", ENTRY, dict(after, certificate=CERT + "\n"))]
    assert len(type_warnings(result)) == 1, result
    assert lxd.get(ENTRY)["type"] == "client" and lxd.get(ENTRY)["name"] == "renamed"


@pytest.mark.parametrize("kind", ["client", "metrics"])
def test_the_same_type_has_no_warning_and_a_new_entry_gets_the_type(lxd, run, kind):
    args = {"certificate": CERT, "name": "ci", "type": kind}
    result = run(lxd_trust_certificate, args)
    assert result["changed"] is True and result["certificate"]["type"] == kind, result
    result = run(lxd_trust_certificate, args)
    assert result["changed"] is False and type_warnings(result) == [], result


def test_the_fake_server_refuses_another_type_as_lxd_does(lxd, run):
    run(lxd_trust_certificate, {"certificate": CERT, "name": "ci"})
    for method, body in (("PUT", {"name": "ci", "type": "metrics", "restricted": False, "projects": []}), ("PATCH", {"type": "metrics"})):
        answer = lxd.handle(method, ENTRY, json.dumps(body).encode(), {"Content-Type": "application/json"})
        assert answer.status == 403, answer
        assert b"The certificate type cannot be changed" in answer.body
