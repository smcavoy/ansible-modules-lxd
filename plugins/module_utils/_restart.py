# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

# Note that this module util is **PRIVATE** to the collection. It can have breaking changes at any time.
# Do not use this from other collections or standalone plugins/modules!

"""The restart of an instance for a change that LXD refuses while the instance runs: stop, write, start."""

from __future__ import annotations

import typing as t

from ansible_collections.smcavoy.lxd.plugins.module_utils._client import LXDClientError

if t.TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable


def ephemeral_refusal(name: str) -> str:
    """Return the message for a restart that an ephemeral instance cannot have: LXD deletes it when it stops."""
    return f"Instance {name} is ephemeral: LXD deletes it when it stops, so the module does not restart it for this change."


def write_stopped(name: str, write: Callable[[], t.Any], start: Callable[[], t.Any]) -> None:
    """Write a change to an instance that the caller stopped for it, then start the instance.

    When the write fails, start the instance again and raise the error of the write. Its message then says
    whether the instance runs again. When only the start fails, its message says that the change is in place.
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
        exc.message = f"{exc.message}. The module stopped instance {name} and wrote the change, but the start failed: the instance does not run."
        exc.args = (exc.message,)
        raise
