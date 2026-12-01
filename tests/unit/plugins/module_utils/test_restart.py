# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""The list of LXD errors that a restart of the instance cures, and the stop, write, start sequence."""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClientError
from ansible_collections.smcavoy.lxd.plugins.module_utils._restart import live_refusal, stopped_config, write_stopped

# The errors of LXD 6.10.2, as a client gets them. "live" marks an error that a test server answered; the other
# errors are from the LXD source (lxd/instance/drivers), and need hardware or a setup that the test server lacks.
CURED = [
    pytest.param('Key "raw.qemu" cannot be updated when VM is running', "raw.qemu", id="vm-key-live"),
    pytest.param('Cannot update key "limits.cpu" when using CPU pinning and the VM is running', "limits.cpu", id="vm-cpu-old-pinning-live"),
    pytest.param("Cannot change CPU pinning when VM is running", "limits.cpu", id="vm-cpu-new-pinning-live"),
    pytest.param(
        "Failed updating memory limit: Cannot increase memory size beyond boot time size when VM is running (Boot time size 512MiB, new size 1024MiB)",
        "limits.memory",
        id="vm-memory-growth-live",
    ),
    pytest.param("Failed updating memory limit: Cannot live update memory limit when using huge pages", "limits.memory", id="vm-memory-hugepages-source"),
    pytest.param('Failed adding device "ipv": Device cannot be added when instance is running', "device ipv", id="device-add-live"),
    pytest.param('Failed stopping device "ipv": Device cannot be stopped when instance is running', "device ipv", id="device-stop-live"),
    pytest.param('Failed removing device "gpu0": Device cannot be removed when instance is running', "device gpu0", id="device-remove-source"),
    pytest.param('Failed starting device "gpu0": Device cannot be started when instance is running', "device gpu0", id="device-start-source"),
    pytest.param(
        'Failed starting device "eth9": Failed setting up device via monitor: No PCIe slots available for hotplugging',
        "device eth9",
        id="vm-no-pcie-slot-source",
    ),
    pytest.param(
        'Failed starting device "eth9": Failed setting up device via monitor: No unused PCIe ports available for hotplugging',
        "device eth9",
        id="vm-no-pcie-port-source",
    ),
]
NOT_CURED = [
    "Invalid config: Invalid CPU limit syntax",
    "Invalid config: Invalid value: lots",
    'Invalid config: "security.secureboot" is not supported for "virtual-machine"',
    'Invalid devices: Device validation failed for "ipv": Invalid value for device option "parent": Required value',
    "Failed updating cpu limit: Cannot allocate more CPUs than available",
    'Failed add validation for device "live-data": Missing source path "/srv/live" for disk "live-data"',
    'Failed starting device "ipv": Parent device "nope0" does not exist',
    'Failed start validation for device "eth0": Instance DNS name "c1" conflict between "eth0" and "ipv" because both are connected to same network',
    'Instance is busy running a "stop" operation',
    "The instance is already running",
    "Renaming of running instance not allowed",
    "Instance is not running",
    "Precondition Failed",
]


@pytest.mark.parametrize(("message", "named"), CURED)
def test_live_refusal_names_the_key_or_the_device(message, named):
    assert live_refusal(message) == named
    assert live_refusal("LXD operation 01a2230c-42a4-7e92-a37e-e81d2ef20ad7 failed: " + message) == named


@pytest.mark.parametrize("message", NOT_CURED)
def test_live_refusal_is_none_for_an_error_that_a_restart_does_not_cure(message):
    assert live_refusal(message) is None


def test_write_stopped_keeps_the_error_of_the_write():
    calls = []

    def write():
        calls.append("write")
        raise LXDClientError("Precondition Failed", status=412)

    with pytest.raises(LXDClientError) as caught:
        write_stopped("web", write, lambda: calls.append("undo"), lambda: calls.append("start"))
    assert calls == ["write", "start"]
    # The module runs a second time after a 412: the error keeps its status.
    assert caught.value.status == 412
    assert caught.value.message.startswith("Precondition Failed. The module stopped instance web for this change and started it again")


def failing(calls, name, errors):
    """Return a step that records its name and raises the next error of O(errors), if one is left."""

    def step():
        calls.append(name)
        error = errors.pop(0) if errors else None
        if error is not None:
            raise error

    return step


def test_write_stopped_takes_the_change_back_when_only_the_start_fails():
    calls: list[str] = []
    start = failing(calls, "start", [LXDClientError("Failed to start device", status=400)])
    with pytest.raises(LXDClientError) as caught:
        write_stopped("web", lambda: calls.append("write"), lambda: calls.append("undo"), start)
    # Before: no undo and no second start. The instance stayed stopped with the new configuration.
    assert calls == ["write", "start", "undo", "start"]
    assert caught.value.status == 400
    assert caught.value.message == (
        "Failed to start device. The module stopped instance web and wrote the change, but the start failed. "
        "The module took the change back and started the instance again: the instance runs with its old configuration."
    )


def test_write_stopped_says_when_the_rollback_fails():
    calls: list[str] = []
    start = failing(calls, "start", [LXDClientError("Failed to start device", status=400)])
    undo = failing(calls, "undo", [LXDClientError("Invalid devices", status=400)])
    with pytest.raises(LXDClientError) as caught:
        write_stopped("web", lambda: calls.append("write"), undo, start)
    assert calls == ["write", "start", "undo"]
    assert caught.value.message.startswith("Failed to start device. The module stopped instance web and wrote the change, but the start failed. ")
    assert caught.value.message.endswith(
        "The module could not take the change back: the instance does not run and has the new configuration. The rollback failed: Invalid devices"
    )


def test_write_stopped_says_when_the_start_after_the_rollback_fails():
    calls: list[str] = []
    start = failing(calls, "start", [LXDClientError("Failed to start device", status=400), LXDClientError("No memory", status=500)])
    with pytest.raises(LXDClientError) as caught:
        write_stopped("web", lambda: calls.append("write"), lambda: calls.append("undo"), start)
    assert calls == ["write", "start", "undo", "start"]
    assert caught.value.message.startswith("Failed to start device. ")
    assert caught.value.message.endswith(
        "The module took the change back, but the instance did not start again: the instance does not run, and it has its old configuration. "
        "The second start failed: No memory"
    )


def test_write_stopped_takes_nothing_back_when_the_result_of_the_start_is_not_known():
    calls: list[str] = []
    start = failing(calls, "start", [LXDClientError("The connection broke", outcome_unknown=True)])
    with pytest.raises(LXDClientError) as caught:
        write_stopped("web", lambda: calls.append("write"), lambda: calls.append("undo"), start)
    # The instance can run with the new configuration, so a write of the old one is not safe.
    assert calls == ["write", "start"]
    assert "did not take the change back: the instance has the new configuration" in caught.value.message


# The config of a write to the stopped instance: the volatile.* keys of the moment, and the other keys of the task.

RUNNING = {"user.a": "1", "volatile.eth0.host_name": "veth1", "volatile.eth0.hwaddr": "00:16:3e:00:00:aa", "volatile.last_state.power": "RUNNING"}
STOPPED = {"user.a": "1", "volatile.eth0.hwaddr": "00:16:3e:00:00:aa", "volatile.last_state.power": "STOPPED", "volatile.last_state.ready": "false"}


def test_stopped_config_takes_the_volatile_keys_of_the_moment():
    wanted = dict(RUNNING, **{"user.a": "2", "limits.cpu": "2"})
    assert stopped_config(STOPPED, wanted, RUNNING) == dict(STOPPED, **{"user.a": "2", "limits.cpu": "2"})


def test_stopped_config_removes_a_key_that_the_task_removes():
    wanted = {key: value for key, value in RUNNING.items() if key != "user.a"}
    assert stopped_config(STOPPED, wanted, RUNNING) == {key: value for key, value in STOPPED.items() if key != "user.a"}


def test_stopped_config_keeps_a_volatile_change_of_the_task_and_its_way_back():
    new = dict(RUNNING, **{"volatile.eth0.hwaddr": "00:16:3e:00:00:bb", "volatile.apply_template": "copy"})
    changed = stopped_config(STOPPED, new, RUNNING)
    assert changed == dict(STOPPED, **{"volatile.eth0.hwaddr": "00:16:3e:00:00:bb", "volatile.apply_template": "copy"})
    # The way back: the old value of the changed key, no added key, and the other volatile.* keys of the moment.
    assert stopped_config(changed, RUNNING, new) == STOPPED
    # A volatile.* key that the task removes goes away.
    without = {key: value for key, value in RUNNING.items() if key != "volatile.eth0.hwaddr"}
    assert "volatile.eth0.hwaddr" not in stopped_config(STOPPED, without, RUNNING)


def test_stopped_config_takes_missing_configs_as_empty():
    assert stopped_config(None, None, None) == {}
    assert stopped_config(None, {"user.a": "1"}, None) == {"user.a": "1"}
