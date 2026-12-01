# lxd_instance

## 1. Purpose

Create, configure, start, stop, and delete LXD containers and virtual machines.

## 2. API

| Path | Method | Response | Use |
|---|---|---|---|
| `/1.0/instances/{name}?recursion=1` | `GET` | sync, `ETag` | Read config and state. |
| `/1.0/instances` | `POST` | async | Create. `?target=` selects the member. |
| `/1.0/instances/{name}` | `PUT` | async, checks `If-Match` | Update config, devices, profiles, and description. |
| `/1.0/instances/{name}/state` | `PUT` | async | `start`, `stop`, `restart`, `freeze`, `unfreeze`. |
| `/1.0/instances/{name}` | `DELETE` | async | Delete. `?force=true` stops a running instance first. |

Required API extensions: `instances`. With `force` on delete: `instance_force_delete`.
A registry source needs `image_registries`. `wait_for` with `ready` needs `instance_ready_state`.

## 3. Identity

`name` and `project`. The module does not rename or move instances.

## 4. Options

| Option | Type | Default | Required | Rule |
|---|---|---|---|---|
| `name` | str | | yes | The instance name. |
| `project` | str | | no | The project. |
| `target` | str | | no | Create-only. A member, or `@<group>`. Rule R6. |
| `state` | str | `started` | no | `present`, `started`, `stopped`, `frozen`, `restarted`, or `absent`. |
| `type` | str | `container` | no | Create-only. `container` or `virtual-machine`. |
| `source` | dict | | no | Create-only. See the source table. |
| `profiles` | list | | no | The profile list. Order matters. `null` means "do not manage". `[]` means no profiles. |
| `config` | dict | | no | Rule R4. |
| `config_mode` | str | `merge` | no | Rule R4. |
| `devices` | dict | | no | Rule R5. Only instance devices, not profile devices. |
| `devices_mode` | str | `merge` | no | Rule R5. |
| `ephemeral` | bool | | no | `null` means "do not manage". |
| `description` | str | | no | `null` means "do not manage". |
| `instance_type` | str | | no | Create-only. A cloud instance type, for example `c2-m4`. |
| `force` | bool | `false` | no | Force a stop. With `state: absent`, delete a running instance in one call. |
| `stop_timeout` | int | `30` | no | Seconds for a clean stop. Then the module fails, unless `force` is true. |
| `allow_restart` | bool | `false` | no | Restart the instance when LXD cannot apply a change live. |
| `wait_for` | list of dict | | no | Conditions after a start. See the wait table. |
| `wait_timeout` | int | `300` | no | Seconds for all `wait_for` conditions. |

Source forms. `source` holds exactly one form:

| Form | Keys | Request `source` |
|---|---|---|
| Image | `image` (alias or fingerprint), optional `image_registry`, `project` | `type: image`, with `alias` or `fingerprint`. |
| Copy | `instance`, optional `snapshot`, `project`, `instance_only` | `type: copy`, `source: <name>` or `<name>/<snapshot>`. |
| Empty | `empty: true` | `type: none`. |
| Backup | `backup_path` on the controller, optional `pool` | No JSON. A binary `POST /1.0/instances` with the file, `X-LXD-name`, and `X-LXD-pool`. Then the module applies the managed fields like an update. Needs `container_backup` and `backup_override_name`, and `container_backup_override_pool` for `pool`. |

Without `image_registry`, an image source uses the local image store.
A copy has no `refresh` key. The module does not implement the refresh of an existing copy (`source.refresh` of the LXD API):
`source` applies only on create, and on an existing instance the module warns and ignores it.

Wait conditions:

| Type | Pass when |
|---|---|
| `agent` | A VM agent answers. `state.processes` is 0 or more. Containers pass at once. |
| `ipv4` | A NIC, other than `lo`, has a global IPv4 address. Optional `nic` names the NIC. |
| `ipv6` | The same for a global IPv6 address. |
| `ready` | The instance status is `Ready`. The guest sets it through `/dev/lxd`. |
| `delay` | `seconds` passed. |

## 5. Computed keys

`volatile.*` and `image.*`.

## 6. Behavior per state

### `present`, `started`, `stopped`, `frozen`

| Case | Action |
|---|---|
| Absent | `POST /1.0/instances`. Then apply the state. `present` and `stopped` leave the new instance stopped. |
| Present, same config | No config request. |
| Present, different config | `PUT` with the full object: `config`, `devices`, `profiles`, `ephemeral`, `description`. |
| Present, wrong run state | `PUT .../state` with the action for the wanted state. |
| `type`, `source`, or `instance_type` differs on an existing instance | Warn and continue. Rule R10. |

`present` does not change the run state of an existing instance.
`started` on a frozen instance sends `unfreeze`. `frozen` on a stopped instance sends `start`, then `freeze`.
`stopped` sends `stop` with `timeout: stop_timeout`. If the stop fails and `force` is true, the module sends `stop` with `force: true`.

LXD applies most changes to a running instance live. It refuses some, and applies them to the stopped instance.
The module knows these errors of LXD 6.10.2 (`LIVE_REFUSALS` in `plugins/module_utils/_restart.py`):

| LXD error | Instance | Cause | Names |
|---|---|---|---|
| `Key "<key>" cannot be updated when VM is running` | VM | A config key outside the live-update list of a VM, for example `migration.stateful`, `raw.qemu`, `limits.memory.hugepages`. | The key |
| `Cannot update key "limits.cpu" when using CPU pinning and the VM is running` | VM | `limits.cpu` changes and its old value is a CPU set or range. | `limits.cpu` |
| `Cannot change CPU pinning when VM is running` | VM | The new value of `limits.cpu` is a CPU set or range. | `limits.cpu` |
| `Cannot increase memory size beyond boot time size when VM is running` | VM | `limits.memory` grows over the memory that the VM started with. | `limits.memory` |
| `Cannot live update memory limit when using huge pages` | VM | `limits.memory` changes with `limits.memory.hugepages`. Not seen live. | `limits.memory` |
| `Failed adding device "<name>": Device cannot be added when instance is running`, and the same for `removing`, `starting`, `stopping` | Container, VM | A device that cannot hot-plug: in a container an `ipvlan` NIC or a `mig` GPU, in a VM for example `tpm`. | `device <name>` |
| `Failed starting device "<name>": ... No PCIe slots available for hotplugging` or `No unused PCIe ports available for hotplugging` | VM | The running VM has no free PCIe port for one more device. Not seen live. | `device <name>` |

With `allow_restart: true`, the module then stops the instance, sends the `PUT`, and starts it again.
The `PUT` to the stopped instance is made on a new read of the instance, with its ETag: a stop changes the ETag, and
LXD answers 412 to the ETag of the read before the stop. The `volatile.*` keys of that `PUT` are the ones of the new
read, because they are the records of LXD and a stop changes them (it sets `volatile.last_state.power` to `STOPPED`
and removes `volatile.<nic>.host_name`). With `volatile.last_state.power: RUNNING`, LXD starts a stopped instance
when its daemon starts the next time. A `PUT` without the `volatile.*` keys would delete them. A `volatile.*` key
that the task itself changes is written as the task wants it. Each other key is written as the module planned it
from the read before the stop.
Without it, the module fails and names the key or the device.
Any other error fails the task without a restart, also with `allow_restart: true`: a wrong value, or
`Cannot allocate more CPUs than available`, fails on a stopped instance too.

If the `PUT` to the stopped instance fails too, the module sends `start` and fails with the error of the `PUT`.
The message says whether the instance runs again.

If the `PUT` works and only the `start` fails, the change is not made, so the module takes it back: it writes the
fields as it read them before the change, with the ETag of a new read, sends `start` again, and fails with the error
of the first `start`. The `volatile.*` keys stay as LXD has them at that moment: a stop and a failed start change them.
Both writes to the stopped instance are made in this one way (`stopped_config` in `_restart.py`).
The message says which configuration the instance has and whether it runs. When the result of the `start` is not
known (the connection broke), the module takes nothing back, because the instance can run.
The module does not stop an ephemeral instance for a change: LXD deletes an ephemeral instance when it stops.

### `restarted`

| Case | Action |
|---|---|
| Absent | Create, then start. |
| Present | Apply config changes, then send `restart`. Always `changed: true`. |

### `absent`

| Case | Action |
|---|---|
| Absent | No request. `changed: false`. |
| Present, stopped | `DELETE`. |
| Present, running | With `force: true`, `DELETE ?force=true`. Without it, `stop`, then `DELETE`. |

## 7. Check and diff mode

The diff holds `config`, `devices`, `profiles`, `ephemeral`, `description`, and `state`.
In check mode, `wait_for` does not run.

## 8. Return values

| Key | Type | Rule |
|---|---|---|
| `instance` | dict | The instance from `GET ?recursion=1`, after the change and after `wait_for`. `null` after a delete. |
| `addresses` | dict | NIC name to a list of global addresses, from `instance.state.network`. |
| `restarted` | bool | True when `allow_restart` caused a restart. |

```yaml
instance:
  name: web1
  type: container
  status: Running
  location: none
  profiles:
    - default
  config:
    limits.cpu: "2"
    image.os: Alpine
    volatile.base_image: 32cc6e69adc3...
  devices: {}
  ephemeral: false
  state:
    status: Running
    processes: 4
    network:
      eth0:
        addresses:
          - family: inet
            address: 10.99.0.12
            netmask: "24"
            scope: global
addresses:
  eth0:
    - 10.99.0.12
restarted: false
```

## 9. Errors

| Case | Message |
|---|---|
| Absent and no `source`. | `source is required to create instance <name>` |
| A change needs a restart, without `allow_restart`. | `LXD cannot apply <key> while the instance runs. Set allow_restart. LXD said: <error>` For a device, `<key>` is `device <name>`. |
| The write to the instance that the module stopped fails. | The LXD error, then `The module stopped instance <name> for this change and started it again: the instance runs with its old configuration.` |
| That write fails and the start fails too. | The LXD error, then `The module stopped instance <name> for this change and could not start it again: the instance does not run. The start failed: <error>` |
| The write works and the start fails. | The LXD error of the start, then `The module stopped instance <name> and wrote the change, but the start failed. The module took the change back and started the instance again: the instance runs with its old configuration.` |
| The start fails and the write of the old configuration fails too. | The LXD error of the start, then `... but the start failed. The module could not take the change back: the instance does not run and has the new configuration. The rollback failed: <error>` |
| The start fails, also after the rollback. | The LXD error of the start, then `... but the start failed. The module took the change back, but the instance did not start again: the instance does not run, and it has its old configuration. The second start failed: <error>` |
| The result of the start is not known. | The error of the start, then `... but the start failed. The module does not know whether the instance started, so it did not take the change back: the instance has the new configuration.` |
| A change needs a restart of an ephemeral instance. | `LXD cannot apply <key> while the instance runs. Instance <name> is ephemeral: LXD deletes it when it stops, so the module does not restart it for this change.` |
| `wait_for` does not pass in time. | `instance <name> did not reach <condition> in <n> seconds` |
| A stop does not finish in `stop_timeout`. | `instance <name> did not stop in <n> seconds. Set force to force the stop.` |
| A start on an evacuated member. | The LXD error `Cluster member is evacuated` |
| A start in a standby replica project. | The LXD error `Cannot start instances in a standby replica project` |

## 10. Cluster behavior

`target` places the instance on create. On an existing instance, a different `target` gives a warning, not a move.
The result `instance.location` shows the member.

## 11. Tests

| Target | Fixture | Cases |
|---|---|---|
| `lxd_instance` | `lxd/standalone` | C1 to C12 on a container. IN1 to IN9. IN14 to IN17. |
| `lxd_instance_vm` | `lxd/standalone`, `lxd/needs/vm` | IN10 to IN12. IN18. |
| `lxd_instance_cluster` | `lxd/cluster` | IN13. |

| ID | Goal | Pass when |
|---|---|---|
| IN1 | `state: stopped` stops a running container. | `status` is `Stopped`. |
| IN2 | `state: frozen` freezes, and `started` thaws. | `status` is `Frozen`, then `Running`. |
| IN3 | `restarted` always reports a change. | `changed` is true on the second run. |
| IN4 | `wait_for: ipv4` returns an address. | `addresses.eth0` holds an IPv4 address. |
| IN5 | `profiles: []` removes all profiles. | The instance has no profiles. |
| IN6 | Profile devices do not count as instance devices. | `devices_mode: exact` with `{}` makes no change. |
| IN7 | A copy from a snapshot. | The copy has the file from the snapshot time. |
| IN8 | `force` deletes a running container in one call. | The container is gone. |
| IN9 | `present` keeps the run state. | A stopped instance stays stopped. |
| IN10 | A VM with `wait_for: agent`. | The agent answers. `state.processes` is more than 0. |
| IN11 | A key that needs a restart fails without `allow_restart`: more `limits.memory` than at the start, and `migration.stateful`. | `msg` names the key. The VM runs on. |
| IN12 | The same change with `allow_restart`. | `restarted` is true. The key has the new value. |
| IN13 | `target` places the instance on member 2. | `location` is member 2. |
| IN14 | An `ipvlan` NIC for a running container fails without `allow_restart`. | `msg` names the device. The container runs on. |
| IN15 | The same change with `allow_restart`. | `restarted` is true. A second run makes no change. |
| IN16 | A wrong value with `allow_restart`, on a container. | The LXD error. The process ID of the container is the same. |
| IN17 | A change that LXD refuses on the running and on the stopped container. | The LXD error. The container runs again with its old devices. |
| IN18 | A wrong value with `allow_restart`, on a VM. | The LXD error. The process ID of the VM is the same. |
| IN19 | A change that LXD accepts on the stopped container and that stops the start (an `ipvlan` NIC on the bridge of `eth0`), with `allow_restart`. | The LXD error of the start. The container runs again with its old config and devices. |

VM tests upload the split image `lxd_image_vm_meta` and `lxd_image_vm_rootfs`, and use it with
`config: {"boot.mode": "uefi-nosecureboot"}`, one CPU and 384 MiB of memory.

## 12. Hardware exceptions

GPU, PCI, USB, SR-IOV, and InfiniBand devices. Live migration between members. See section 13 of the testing framework.

## 13. Open questions

1. Should `state` default to `started`, as here, or to `present`? The community.general module uses `started`.
2. Should a different `target` on an existing instance move it? This spec warns only. A move is a rename-like action that the plan leaves out.
3. Should the copy source get `refresh`, to update an existing copy from its source? An earlier text of this spec listed the key. The module never had it.
