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


def start_only_with_the_old_configuration(inst: dict[str, t.Any]) -> str | None:
    """Refuse the start with the change of INSTANCE_ARGS or DEVICE_ARGS, as LXD does for a device whose parent is gone."""
    if inst["config"].get("migration.stateful") or "data" in inst["devices"]:
        return START_ERROR
    return None


@pytest.mark.parametrize(("module", "args"), CASES)
def test_failed_start_after_the_write_takes_the_change_back(web, run, module, args):
    web.get(PATH)["config"] = {"user.keep": "1", "volatile.last_state.power": "RUNNING"}
    web.start_checks["web"] = start_only_with_the_old_configuration
    result = run(module, args)
    assert result.get("failed") is True, result
    # Before: the instance stayed stopped with the new configuration, and the module sent one start.
    assert actions(web) == ["stop", "start", "start"]
    assert web.get(PATH)["status"] == "Running"
    # The instance runs again, so the record of LXD says RUNNING. The fake keeps this record as LXD does.
    assert web.get(PATH)["config"] == {"user.keep": "1", "volatile.last_state.power": "RUNNING", "volatile.last_state.ready": "false"}
    assert web.get(PATH)["devices"] == {}
    assert result["msg"] == (
        f"{START_ERROR}. The module stopped instance web and wrote the change, but the start failed. "
        "The module took the change back and started the instance again: the instance runs with its old configuration."
    )


def test_failed_start_puts_a_changed_device_back_and_keeps_the_other_devices(web, run):
    old = {"type": "disk", "path": "/data", "source": "/srv/old"}
    web.get(PATH)["devices"] = {"data": dict(old), "eth0": {"type": "nic", "network": "lxdbr0"}}
    web.start_checks["web"] = lambda inst: START_ERROR if inst["devices"]["data"]["source"] == "/srv/data" else None
    result = run(lxd_instance_device, DEVICE_ARGS)
    assert result.get("failed") is True, result
    assert web.get(PATH)["devices"] == {"data": old, "eth0": {"type": "nic", "network": "lxdbr0"}}
    assert web.get(PATH)["status"] == "Running"
    assert "took the change back and started the instance again" in result["msg"]


@pytest.mark.parametrize(("module", "args"), CASES)
def test_failed_start_and_failed_rollback_say_that_the_new_configuration_is_in_place(web, run, module, args):
    def start(inst: dict[str, t.Any]) -> str:
        # From now on LXD refuses each write to the stopped instance, so the rollback fails.
        web.stopped_refusals["web"] = STOPPED_REFUSAL
        return START_ERROR

    web.start_checks["web"] = start
    result = run(module, args)
    assert result.get("failed") is True, result
    assert actions(web) == ["stop", "start"]
    assert web.get(PATH)["status"] == "Stopped"
    assert web.get(PATH)["config"] or web.get(PATH)["devices"]
    assert result["msg"].startswith(START_ERROR)
    assert "could not take the change back: the instance does not run and has the new configuration" in result["msg"]
    assert result["msg"].endswith(f"The rollback failed: {STOPPED_REFUSAL}")


@pytest.mark.parametrize(("module", "args"), CASES)
def test_failed_start_before_and_after_the_rollback_says_that_the_instance_does_not_run(web, run, module, args):
    web.start_errors["web"] = START_ERROR
    result = run(module, args)
    assert result.get("failed") is True, result
    # Before: the instance stayed stopped with the new configuration.
    assert actions(web) == ["stop", "start", "start"]
    assert web.get(PATH)["status"] == "Stopped"
    assert web.get(PATH)["config"] == {}
    assert web.get(PATH)["devices"] == {}
    assert result["msg"].startswith(START_ERROR)
    assert "took the change back, but the instance did not start again: the instance does not run, and it has its old configuration" in result["msg"]
    assert result["msg"].endswith(f"The second start failed: {START_ERROR}")


# The records of LXD (volatile.*) in the write after the stop. Seen live on LXD 6.10.2: a stop sets
# volatile.last_state.power to STOPPED and removes volatile.eth0.host_name, the ETag of the read before the stop no
# longer matches, and a stopped instance with volatile.last_state.power RUNNING starts when the LXD daemon starts.

RECORDS = {
    "user.keep": "1",
    "volatile.eth0.host_name": "veth5cf72308",
    "volatile.eth0.hwaddr": "00:16:3e:2e:e8:b8",
    "volatile.last_state.power": "RUNNING",
}
STOPPED_RECORDS = {"volatile.eth0.hwaddr": "00:16:3e:2e:e8:b8", "volatile.last_state.power": "STOPPED", "volatile.last_state.ready": "false"}


@pytest.fixture
def recorded(web):
    """The instance web with the records of a running instance and a NIC."""
    web.get(PATH)["config"] = dict(RECORDS)
    web.get(PATH)["devices"] = {"eth0": {"type": "nic", "network": "lxdbr0"}}
    return web


def puts_while_stopped(lxd) -> list[dict[str, t.Any]]:
    """Return the bodies of the writes to the instance that came after the first stop."""
    writes = [(target.split("?")[0], body) for method, target, body in lxd.writes() if method == "PUT"]
    first_stop = writes.index((STATE, next(body for target, body in writes if target == STATE and body["action"] == "stop")))
    return [body for target, body in writes[first_stop + 1 :] if target == PATH]


def volatile(config: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in config.items() if key.startswith("volatile.")}


@pytest.mark.parametrize(("module", "args"), CASES)
def test_write_after_the_stop_holds_the_records_of_the_stopped_instance(recorded, run, module, args):
    result = run(module, args)
    assert result.get("failed") is not True, result
    assert result["restarted"] is True
    bodies = puts_while_stopped(recorded)
    assert len(bodies) == 1
    # Before: lxd_instance sent the records that it read from the running instance (RUNNING and the host interface name).
    assert volatile(bodies[0]["config"]) == STOPPED_RECORDS
    assert bodies[0]["config"]["user.keep"] == "1"
    # The start then makes the records of the running instance, with a new host interface name.
    after = recorded.get(PATH)["config"]
    assert after["volatile.last_state.power"] == "RUNNING"
    assert after["volatile.eth0.host_name"] != RECORDS["volatile.eth0.host_name"]


@pytest.mark.parametrize(("module", "args"), CASES)
def test_instance_that_stays_stopped_keeps_the_records_of_a_stopped_instance(recorded, run, module, args):
    # No start works, so the instance stays stopped after the write and after the rollback.
    recorded.start_errors["web"] = START_ERROR
    result = run(module, args)
    assert result.get("failed") is True, result
    assert actions(recorded) == ["stop", "start", "start"]
    assert recorded.get(PATH)["status"] == "Stopped"
    # Before: lxd_instance left volatile.last_state.power RUNNING and the old volatile.eth0.host_name on the stopped
    # instance, and with that record LXD starts the instance when its daemon starts the next time.
    assert recorded.get(PATH)["config"] == dict(STOPPED_RECORDS, **{"user.keep": "1"})
    for body in puts_while_stopped(recorded):
        assert volatile(body["config"]) == STOPPED_RECORDS


def test_volatile_key_of_the_task_is_written_and_taken_back(recorded, run):
    # A task can set a volatile.* key, for example the MAC address of a NIC. It is a part of the change.
    recorded.start_checks["web"] = start_only_with_the_old_configuration
    args = dict(INSTANCE_ARGS, config={"migration.stateful": "true", "volatile.eth0.hwaddr": "00:16:3e:00:00:01"})
    result = run(lxd_instance, args)
    assert result.get("failed") is True, result
    change, rollback = puts_while_stopped(recorded)
    assert volatile(change["config"]) == dict(STOPPED_RECORDS, **{"volatile.eth0.hwaddr": "00:16:3e:00:00:01"})
    assert change["config"]["migration.stateful"] == "true"
    assert volatile(rollback["config"]) == STOPPED_RECORDS
    assert "migration.stateful" not in rollback["config"]
    assert recorded.get(PATH)["status"] == "Running"
    assert recorded.get(PATH)["config"]["volatile.eth0.hwaddr"] == RECORDS["volatile.eth0.hwaddr"]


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


@pytest.mark.parametrize(("refusal", "named"), [pytest.param(*value, id=key) for key, value in REFUSALS.items()])
def test_device_refusal_of_a_live_change_needs_allow_restart(web, run, refusal, named):
    web.cold_only.clear()
    web.live_refusals["web"] = OPERATION + refusal
    result = run(lxd_instance_device, DEVICE_CHANGE)
    assert result.get("failed") is True, result
    # Before: only the LXD error, with no word about allow_restart. The wording is the one of lxd_instance.
    assert result["msg"] == f"LXD cannot apply {named} while the instance runs. Set allow_restart. LXD said: {OPERATION}{refusal}"
    assert actions(web) == []
    assert web.get(PATH)["devices"] == {}


@pytest.mark.parametrize("module", [lxd_instance, lxd_instance_device], ids=["lxd_instance", "lxd_instance_device"])
@pytest.mark.parametrize("error", [pytest.param(value, id=key) for key, value in NO_CURE.items()])
def test_no_hint_for_an_error_that_a_restart_does_not_cure(web, run, module, error):
    web.cold_only.clear()
    web.live_refusals["web"] = OPERATION + error
    result = run(module, CHANGE if module is lxd_instance else DEVICE_CHANGE)
    assert result.get("failed") is True, result
    assert result["msg"] == OPERATION + error
    assert actions(web) == []


def test_no_hint_for_a_refusal_on_a_stopped_instance(web, run):
    # A stopped instance does not get these errors from LXD. If it does, a restart is not the cure.
    web.get(PATH)["status"] = "Stopped"
    web.stopped_refusals["web"] = OPERATION + REFUSALS["device-add"][0]
    result = run(lxd_instance_device, DEVICE_CHANGE)
    assert result.get("failed") is True, result
    assert result["msg"] == OPERATION + REFUSALS["device-add"][0]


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
