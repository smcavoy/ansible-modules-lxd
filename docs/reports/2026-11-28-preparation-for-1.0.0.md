<!--
Copyright (c) 2026, Sean McAvoy
GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Preparation for 1.0.0: one new refusal and a batch of fixes (2026-11-28)

## Result

- One new refusal and ten fixes, each with a unit test that fails on the old code. No option name, no default and
  no name of a return value changed.
- Fast checks: pass (493 module, 118 module_utils and 22 controller unit tests on each ansible-core version).
- Full run on LXD 6.10.2 on this tree: 79 of 79 passed (pass 79, fail 0, error 0, timeout 0, skip 0). The suite
  has one more target, `lxd_instance_vm`.
- Decided by the owner on 2026-11-28, no code change: the stated minimum stays "LXD 6.10.1 or newer";
  `lxd_instance_file` still fails for a directory that exists with another owner or mode, and `lxd_image` still
  fails for `expires_at: ""` on an image with a date.

## The changes

The IDs are those of the review of 2026-11-13.

| ID | Module | What changed | Seen on a live LXD 6.10.2 |
|---|---|---|---|
| new | `lxd_network_load_balancer` | Refuses the listen address `0.0.0.0` or `::`, as `lxd_network_forward` does. | Yes, for `0.0.0.0` on an OVN network: each create made one more load balancer at a new address. `::` was not tried. |
| M14 | `lxd_storage_pool` | A second run for a pool made on a block device makes no change. The module compares the task's `source` with `volatile.initial_source`. | Yes: zfs, lvm and btrfs on loop devices. |
| M16 | `lxd_instance`, `lxd_instance_device` | `allow_restart` uses one list of the LXD errors that a stop, write and start cures (`LIVE_REFUSALS`). `lxd_instance_device` no longer restarts for any error that holds a word such as "running" or "live". | Yes for containers and for the main VM errors. From the LXD source only: huge pages, the two PCIe errors, the "removing" and "starting" device wordings. |
| L15 | `lxd_instance`, `lxd_instance_device` | When the write after the stop fails, the module starts the instance again and says so in the error. The modules do not stop an ephemeral instance for a change: LXD deletes it at the stop. | Yes for `lxd_instance`. For `lxd_instance_device` and for "the start fails too": unit tests only. |
| L5 | `lxd_image` | An upload whose alias step failed converges: the next run finds the image by its fingerprint and finishes the settings and aliases. | Yes. The variant with a connection break: unit test only. |
| L6 | `lxd_image` | `public: true` works in a project with `features.images=false`; the module still refuses it in a project with its own images. | Yes. |
| L8 | `lxd_cluster` | After a connection break in the wait for a join, the module reads the cluster state and reports success when the server is a member. | Yes, with a proxy that cut the connection in a real join. |
| L9 | `lxd_auth_identity` | No false "create only" warning for a pending identity. The docs call `join_token` a secret. | Yes, but not for an identity whose token was used. |
| L13 | `lxd_trust_certificate` | Another `type` on an entry that exists is a warning and no change. Before, the task failed with the 403 of LXD. | Yes. |
| L14 | `lxd_cluster_link` | The run that confirms a pending public link returns `pending`. | Yes, between two servers. |
| L19 | `lxd_instance` (spec) | The spec no longer lists `refresh` for a copy source. The module never had it. | Docs only. |

## What a task writer can notice

- `lxd_network_load_balancer` fails for `listen_address: 0.0.0.0` or `::` before any request.
- `lxd_instance_device` with `allow_restart: true` restarts in fewer cases: only for the errors of the list.
- The error of `lxd_instance` without `allow_restart` now ends with what LXD said.
- `lxd_trust_certificate`: `type` has the default `client`. A task without `type` on an entry of the type `metrics`
  now gets a warning. Before, it failed.
- `lxd_image`: when LXD holds the image of the file only as a cached image, the module uses it and warns that LXD
  can remove a cached image. In check mode a source file that does not exist yet does not fail the task.

## Not proven, and what stays open

- M14 on a cluster (a `source` per member): unit test only. On a real disk: not tried, only loop devices. The
  integration case tests btrfs and zfs; lvm is not in it, because one of nine lvm creates on a loop device failed
  with "Device or resource busy" and the cause is not known.
- L5: a publish from an instance makes a new image on each run, so a failed alias step leaves an image without an
  alias, and the next run makes one more. A fingerprint cannot fix that.
- L8: with `server_cert` set, the module waits for the whole `timeout` after such a break before it reads the
  cluster state, because the joined server presents the cluster certificate at once. A fix needs a change in the
  client.
- L15: when the write works and only the start fails, the instance stays stopped with the new configuration. The
  error says so. A rollback is a design choice and is not built.
- `lxd_instance_device` without `allow_restart` returns the plain LXD error, without the hint to set the option.
- Not in this batch: L23, L24.

## The tests on the sandboxes

- `lxd_storage_pool` makes two loop devices in the sandbox and removes them at the end.
- `lxd_instance_vm` starts a small virtual machine in a sandbox (512 MiB, about 70 seconds). The sandboxes run
  nested virtual machines; no change to the sandbox image was necessary.
- `lxd_instance` and `lxd_instance_device` use an ipvlan NIC on a bridge of its own.
