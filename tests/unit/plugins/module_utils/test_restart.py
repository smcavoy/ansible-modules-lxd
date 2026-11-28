# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""The list of LXD errors that a restart of the instance cures, and the stop, write, start sequence."""

from __future__ import annotations

import pytest

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClientError
from ansible_collections.smcavoy.lxd.plugins.module_utils._restart import live_refusal, write_stopped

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
        write_stopped("web", write, lambda: calls.append("start"))
    assert calls == ["write", "start"]
    # The module runs a second time after a 412: the error keeps its status.
    assert caught.value.status == 412
    assert caught.value.message.startswith("Precondition Failed. The module stopped instance web for this change and started it again")
