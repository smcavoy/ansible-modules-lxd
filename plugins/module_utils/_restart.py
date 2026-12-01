# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

# Note that this module util is **PRIVATE** to the collection. It can have breaking changes at any time.
# Do not use this from other collections or standalone plugins/modules!

"""The restart of an instance for a change that LXD refuses while the instance runs: stop, write, start."""

from __future__ import annotations

import re
import typing as t

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClientError

if t.TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable, Mapping


VOLATILE = "volatile."

# The errors of LXD 6.10.2 for a change that it cannot apply while the instance runs, and that it applies to the
# stopped instance. Each pattern is the wording of one place in the LXD source, with the key or the device that
# the error names, or with the key that the error is about. An error that is not in this list is not a reason
# for a restart: a wrong value fails in the same way on a stopped instance.
LIVE_REFUSALS: tuple[tuple[re.Pattern[str], str | None], ...] = (
    # VM (driver_qemu.go, Update): a config key that is not in the live-update list of a VM, for example
    # migration.stateful, raw.qemu, limits.memory.hugepages, or limits.cpu on an architecture without CPU hot-plug.
    (re.compile(r'Key "(?P<key>[^"]+)" cannot be updated when VM is running'), None),
    # VM (driver_qemu.go, Update): limits.cpu changes, and the old value is a CPU set or range (pinning).
    (re.compile(r'Cannot update key "(?P<key>[^"]+)" when using CPU pinning and the VM is running'), None),
    # VM (driver_qemu.go, Update): the new value of limits.cpu is a CPU set or range (pinning).
    (re.compile(r"Cannot change CPU pinning when VM is running"), "limits.cpu"),
    # VM (driver_qemu.go, updateMemoryLimit): limits.memory grows over the memory that the VM started with.
    (re.compile(r"Cannot increase memory size beyond boot time size when VM is running"), "limits.memory"),
    # VM (driver_qemu.go, updateMemoryLimit): limits.memory changes on a VM with limits.memory.hugepages.
    (re.compile(r"Cannot live update memory limit when using huge pages"), "limits.memory"),
    # Container and VM (driver_common.go, driver_lxc.go, driver_qemu.go): a device that cannot hot-plug is added,
    # removed, or changed. In a container: a NIC with nictype ipvlan, a GPU with gputype mig. In a VM: each device
    # type but disk, NIC (not ipvlan), usb and pci, for example tpm and gpu.
    (
        re.compile(
            r'Failed (?:adding|removing|starting|stopping) device "(?P<device>[^"]+)": '
            r"Device cannot be (?:added|removed|started|stopped) when instance is running"
        ),
        None,
    ),
    # VM (driver_qemu.go, busAllocatePCIeHotplug): the running VM has no free PCIe port for one more device.
    # LXD makes the spare ports when the VM starts.
    (re.compile(r'Failed starting device "(?P<device>[^"]+)": .*No (?:PCIe slots|unused PCIe ports) available for hotplugging'), None),
)


def live_refusal(message: str) -> str | None:
    """Return what LXD refused to change on a running instance: a config key or C(device <name>).

    Return None when the error is not one that a stop, write, start can cure.
    """
    for pattern, about in LIVE_REFUSALS:
        match = pattern.search(message)
        if match:
            groups = match.groupdict()
            if groups.get("device"):
                return f"device {groups['device']}"
            return groups.get("key") or about
    return None


def restart_hint(what: str, message: str) -> str:
    """Return the failure message for a change that needs a restart, in a task that does not allow one.

    O(what) is the result of L(live_refusal), and O(message) is the error of LXD.
    """
    return f"LXD cannot apply {what} while the instance runs. Set allow_restart. LXD said: {message}"


def ephemeral_refusal(name: str) -> str:
    """Return the message for a restart that an ephemeral instance cannot have: LXD deletes it when it stops."""
    return f"Instance {name} is ephemeral: LXD deletes it when it stops, so the module does not restart it for this change."


def stopped_config(now: Mapping[str, str] | None, wanted: Mapping[str, str] | None, other: Mapping[str, str] | None) -> dict[str, str]:
    """Return the config for a write to an instance that the module stopped for a change.

    The C(volatile.*) keys are the records of LXD itself, and a stop changes them: LXD 6.10.2 sets
    C(volatile.last_state.power) to V(STOPPED) and removes C(volatile.<nic>.host_name). So they come from O(now), the
    config that LXD has at this moment, and not from a read before the stop. With C(volatile.last_state.power) of the
    running instance, LXD starts the stopped instance when the daemon starts the next time. A PUT without the
    C(volatile.*) keys deletes them, so the write must hold them.

    Each other key comes from O(wanted). O(other) is the config on the other side of the change: the read before the
    stop for the write of the change, and the changed config for the way back. A C(volatile.*) key that differs
    between O(wanted) and O(other) is a part of the change that the task makes, so it comes from O(wanted) too.
    """
    wanted, other = wanted or {}, other or {}
    config = {key: value for key, value in (now or {}).items() if key.startswith(VOLATILE)}
    config.update({key: value for key, value in wanted.items() if not key.startswith(VOLATILE)})
    for key in sorted(set(wanted) | set(other)):
        if key.startswith(VOLATILE) and wanted.get(key) != other.get(key):
            if key in wanted:
                config[key] = wanted[key]
            else:
                config.pop(key, None)
    return config


def write_stopped(name: str, write: Callable[[], t.Any], undo: Callable[[], t.Any], start: Callable[[], t.Any]) -> None:
    """Write a change to an instance that the caller stopped for it, then start the instance.

    O(undo) writes the old configuration back. Each failure raises an error whose message says which configuration
    the instance has and whether it runs:

    - The write fails: start the instance again and raise the error of the write.
    - The write works and the start fails: take the change back with O(undo), start the instance again, and raise
      the error of the start. The change is not made, so the task must fail.
    - The result of the start is not known (the connection broke): take nothing back, because the instance can run.
    """
    try:
        write()
    except LXDClientError as exc:
        try:
            start()
        except LXDClientError as start_exc:
            note = (
                f"The module stopped instance {name} for this change and could not start it again: the instance does not run. "
                f"The start failed: {start_exc.message}"
            )
        else:
            note = f"The module stopped instance {name} for this change and started it again: the instance runs with its old configuration."
        exc.message = f"{exc.message}. {note}"
        exc.args = (exc.message,)
        raise
    try:
        start()
    except LXDClientError as exc:
        exc.message = f"{exc.message}. The module stopped instance {name} and wrote the change, but the start failed. {_take_back(undo, start, exc)}"
        exc.args = (exc.message,)
        raise


def _take_back(undo: Callable[[], t.Any], start: Callable[[], t.Any], failed_start: LXDClientError) -> str:
    """Take the change back after a failed start and start the instance. Return the sentences that say how that went."""
    if failed_start.outcome_unknown:
        return "The module does not know whether the instance started, so it did not take the change back: the instance has the new configuration."
    try:
        undo()
    except LXDClientError as exc:
        if exc.outcome_unknown:
            state = "the instance does not run, and the module does not know whether it has the old or the new configuration"
        else:
            state = "the instance does not run and has the new configuration"
        return f"The module could not take the change back: {state}. The rollback failed: {exc.message}"
    try:
        start()
    except LXDClientError as exc:
        runs = "the module does not know whether the instance runs" if exc.outcome_unknown else "the instance does not run"
        return (
            f"The module took the change back, but the instance did not start again: {runs}, and it has its old configuration. "
            f"The second start failed: {exc.message}"
        )
    return "The module took the change back and started the instance again: the instance runs with its old configuration."
