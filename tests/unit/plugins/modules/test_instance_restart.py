# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""allow_restart of lxd_instance and lxd_instance_device: the stop, write, start for a change that LXD refuses on a running instance."""

from __future__ import annotations

import typing as t

import pytest

from ansible_collections.smcavoy.lxd.plugins.modules import lxd_instance, lxd_instance_device

PATH = "/1.0/instances/web"
# LXD 6.10.2 for a config key of a running VM that is not in its live-update list.
KEY_REFUSAL = 'Key "migration.stateful" cannot be updated when VM is running'
# What LXD answers when the same write fails on the stopped instance too.
STOPPED_REFUSAL = 'Failed add validation for device "data": Missing source path "/srv/data" for disk "data"'
START_ERROR = "Failed to start device \"eth0\": Parent device 'br9' doesn't exist"
STATE = PATH + "/state"

INSTANCE_ARGS: dict[str, t.Any] = {"name": "web", "config": {"migration.stateful": "true"}, "allow_restart": True}
DEVICE_ARGS: dict[str, t.Any] = {
    "instance": "web",
    "name": "data",
    "properties": {"type": "disk", "path": "/data", "source": "/srv/data"},
    "allow_restart": True,
}


@pytest.fixture
def web(lxd):
    inst: dict[str, t.Any] = {"name": "web", "type": "virtual-machine", "description": "", "config": {}, "devices": {}, "profiles": ["default"]}
    inst.update(ephemeral=False, status="Running", location="none", used_by=[], architecture="x86_64")
    lxd.add(PATH, inst)
    lxd.live_refusals["web"] = KEY_REFUSAL
    lxd.cold_only.add("web")
    return lxd


def actions(lxd) -> list[str]:
    """Return the state actions that the server got, in order."""
    return [body["action"] for method, target, body in lxd.writes() if method == "PUT" and target.split("?")[0] == STATE]


CASES = [pytest.param(lxd_instance, INSTANCE_ARGS, id="lxd_instance"), pytest.param(lxd_instance_device, DEVICE_ARGS, id="lxd_instance_device")]


@pytest.mark.parametrize(("module", "args"), CASES)
def test_restart_applies_the_change(web, run, module, args):
    result = run(module, args)
    assert result.get("failed") is not True, result
    assert result["changed"] is True
    assert result["restarted"] is True
    assert actions(web) == ["stop", "start"]
    assert web.get(PATH)["status"] == "Running"


@pytest.mark.parametrize(("module", "args"), CASES)
def test_failed_write_after_the_stop_starts_the_instance_again(web, run, module, args):
    web.stopped_refusals["web"] = STOPPED_REFUSAL
    result = run(module, args)
    assert result.get("failed") is True, result
    # Before: the module left the instance stopped.
    assert actions(web) == ["stop", "start"]
    assert web.get(PATH)["status"] == "Running"
    assert STOPPED_REFUSAL in result["msg"]
    assert "started it again: the instance runs with its old configuration" in result["msg"]
    assert web.get(PATH)["config"] == {}
    assert web.get(PATH)["devices"] == {}


@pytest.mark.parametrize(("module", "args"), CASES)
def test_failed_write_and_failed_start_say_that_the_instance_does_not_run(web, run, module, args):
    web.stopped_refusals["web"] = STOPPED_REFUSAL
    web.start_errors["web"] = START_ERROR
    result = run(module, args)
    assert result.get("failed") is True, result
    # Before: the module did not try the start, and the message did not say that the instance is stopped.
    assert actions(web) == ["stop", "start"]
    assert web.get(PATH)["status"] == "Stopped"
    assert result["msg"].startswith(STOPPED_REFUSAL)
    assert "could not start it again: the instance does not run" in result["msg"]
    assert START_ERROR in result["msg"]


@pytest.mark.parametrize(("module", "args"), CASES)
def test_failed_start_after_the_write_says_that_the_change_is_in_place(web, run, module, args):
    web.start_errors["web"] = START_ERROR
    result = run(module, args)
    assert result.get("failed") is True, result
    assert web.get(PATH)["status"] == "Stopped"
    assert result["msg"].startswith(START_ERROR)
    # Before: only the LXD error of the start.
    assert "wrote the change, but the start failed: the instance does not run" in result["msg"]


@pytest.mark.parametrize(("module", "args"), CASES)
def test_ephemeral_instance_is_not_stopped_for_a_change(web, run, module, args):
    web.get(PATH)["ephemeral"] = True
    result = run(module, args)
    assert result.get("failed") is True, result
    # Before: the stop deleted the instance, and the second write answered "not found".
    assert web.get(PATH) is not None
    assert actions(web) == []
    assert "is ephemeral: LXD deletes it when it stops" in result["msg"]


# ----------------------------------------------------------------------
# The errors of LXD 6.10.2 that a restart cures, each with what the failure message names.

OPERATION = "LXD operation 01a2230c-42a4-7e92-a37e-e81d2ef20ad7 failed: "
REFUSALS = {
    "vm-key": ('Key "migration.stateful" cannot be updated when VM is running', "migration.stateful"),
    "vm-cpu-old-pinning": ('Cannot update key "limits.cpu" when using CPU pinning and the VM is running', "limits.cpu"),
    "vm-cpu-new-pinning": ("Cannot change CPU pinning when VM is running", "limits.cpu"),
    "vm-memory-growth": (
        "Failed updating memory limit: Cannot increase memory size beyond boot time size when VM is running (Boot time size 512MiB, new size 640MiB)",
        "limits.memory",
    ),
    "vm-memory-hugepages": ("Failed updating memory limit: Cannot live update memory limit when using huge pages", "limits.memory"),
    "device-add": ('Failed adding device "ipv": Device cannot be added when instance is running', "device ipv"),
    "device-remove": ('Failed removing device "ipv": Device cannot be removed when instance is running', "device ipv"),
    "device-start": ('Failed starting device "ipv": Device cannot be started when instance is running', "device ipv"),
    "device-stop": ('Failed stopping device "ipv": Device cannot be stopped when instance is running', "device ipv"),
    "vm-no-pcie-port": ('Failed starting device "eth9": Failed setting up device via monitor: No unused PCIe ports available for hotplugging', "device eth9"),
}
# Errors that a stopped instance gets too, or that the start then gets. The words "running" and "live" are in some of them.
NO_CURE = {
    "wrong-value": "Invalid config: Invalid CPU limit syntax",
    "more-cpus-than-the-host": "Failed updating cpu limit: Cannot allocate more CPUs than available",
    "device-validation": 'Failed add validation for device "live-data": Missing source path "/srv/live" for disk "live-data"',
    "busy": 'Instance is busy running a "stop" operation',
}
CHANGE: dict[str, t.Any] = {"name": "web", "config": {"user.note": "x"}}
DEVICE_CHANGE: dict[str, t.Any] = {"instance": "web", "name": "live-data", "properties": {"type": "disk", "path": "/data", "source": "/srv/live"}}


@pytest.mark.parametrize(("refusal", "named"), [pytest.param(*value, id=key) for key, value in REFUSALS.items()])
def test_instance_refusal_of_a_live_change_needs_allow_restart(web, run, refusal, named):
    web.live_refusals["web"] = OPERATION + refusal
    result = run(lxd_instance, CHANGE)
    assert result.get("failed") is True, result
    # Before: for all but the first two errors, only the LXD error, with no word about allow_restart.
    assert result["msg"] == f"LXD cannot apply {named} while the instance runs. Set allow_restart. LXD said: {OPERATION}{refusal}"
    assert actions(web) == []
    assert web.get(PATH)["config"] == {}


@pytest.mark.parametrize(("refusal", "named"), [pytest.param(*value, id=key) for key, value in REFUSALS.items()])
def test_instance_restarts_for_each_refusal_of_a_live_change(web, run, refusal, named):
    web.live_refusals["web"] = OPERATION + refusal
    result = run(lxd_instance, dict(CHANGE, allow_restart=True))
    # Before: for all but the first two errors, the task failed with the LXD error.
    assert result.get("failed") is not True, result
    assert result["restarted"] is True
    assert actions(web) == ["stop", "start"]
    assert web.get(PATH)["config"] == {"user.note": "x"}
    assert web.get(PATH)["status"] == "Running"


@pytest.mark.parametrize(("refusal", "named"), [pytest.param(*value, id=key) for key, value in REFUSALS.items() if key.startswith("device") or "pcie" in key])
def test_device_restarts_for_each_refusal_of_a_live_change(web, run, refusal, named):
    web.cold_only.clear()
    web.live_refusals["web"] = OPERATION + refusal
    result = run(lxd_instance_device, dict(DEVICE_CHANGE, allow_restart=True))
    assert result.get("failed") is not True, result
    assert result["restarted"] is True
    assert actions(web) == ["stop", "start"]


@pytest.mark.parametrize("module", [lxd_instance, lxd_instance_device], ids=["lxd_instance", "lxd_instance_device"])
@pytest.mark.parametrize("error", [pytest.param(value, id=key) for key, value in NO_CURE.items()])
def test_no_restart_for_an_error_that_a_restart_does_not_cure(web, run, module, error):
    web.cold_only.clear()
    web.live_refusals["web"] = OPERATION + error
    web.stopped_refusals["web"] = OPERATION + error
    result = run(module, dict(CHANGE if module is lxd_instance else DEVICE_CHANGE, allow_restart=True))
    assert result.get("failed") is True, result
    assert result["msg"] == OPERATION + error
    # Before: lxd_instance_device stopped the instance for each error with "running", "live" or "hotplug" in it.
    assert actions(web) == []
    assert web.get(PATH)["status"] == "Running"
