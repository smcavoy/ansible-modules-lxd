<!--
Copyright (c) 2026, Sean McAvoy
GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AGENTS.md: smcavoy.lxd

A guide for people and coding agents who work in this repository. The Ansible collection `smcavoy.lxd` has 63 modules
for the LXD 6.10 REST API, with no Python dependency outside ansible-core. `CONTRIBUTING.md` explains how to send a
change.

## Layout

- `plugins/module_utils/_client.py`: the one HTTP client. Read retries on a new connection, a write never twice,
  ETag with `If-Match`, operation waits in slices of up to 60 s until `timeout`, streamed files (`download_to`,
  `ChainedReader`). The time rule (`docs/design/specs/README.md`, R2): a step (one request with all its attempts,
  or one wait) ends at its deadline, `timeout` seconds after its start, and at most 10 s later
  (`MIN_ATTEMPT_SECONDS`). The DNS lookup (`_create_connection`) and the whole answer of an attempt (`_read_body`) are
  under the same time. `timeout` is the longest silence of a streamed transfer, not its length. `LXDClientError` has
  `status`, `operation`, `outcome_unknown` and `detail`.
- `plugins/module_utils/_module.py`: `LXDModule`, the base of every module. Check mode, diff, one second run after
  a 412 or an "already exists" race, client notes as warnings, `http_log` at `-vvvv`.
- `_resource.py` (plan and diff of plain objects), `_config.py` (config values and merge modes), `_backup.py`,
  `_info.py`, `_time.py`, `_cluster.py`.
- `plugins/modules/`: one file per module. `plugins/doc_fragments/`: the shared options.
- `tests/unit/plugins/module_utils/`: client tests against a fake connection (`FakeServer`, `EarlyAnswer`,
  `FakeClock`).
- `tests/unit/plugins/modules/`: modules through `main()` against the in-memory LXD in `fake_lxd.py`
  (`conftest.py` wires it into `LXDClient._exchange`). Extend the fake when a module needs more of the API; do not
  mock single calls in a test.
- `tests/integration/targets/<target>/`: `tasks/main.yml` starts with a one-line `# Goal:` that `lxdtest` reads.
  `aliases` names the fixture (`lxd/standalone`, `lxd/cluster`, `lxd/cluster-new`, `lxd/multicluster`, `lxd/ovn`,
  `lxd/ceph`) and `unsupported`. Fault targets: `lxd_fault_network`, `lxd_fault_server`, `lxd_create_race`.
- `tests/scenarios/`: playbooks that use many modules together.
- `tests/lxd/lxdtest`: the runner of the integration suite (sandbox VMs, slots, the run lock). `tests/lxd/sandbox/`:
  the sandbox image recipe; `root-gib` is the root disk size.
- `ci/`: `run-fast.sh` (the fast checks), `run-smoke.sh`, `run-lxd.sh`, `bootstrap.py` (sets up a test project and
  the runner on an LXD server), `lxd_remote.py` (drives `lxdtest` in the runner through the LXD API),
  `requirements-fast.txt` (pins).
- `changelogs/fragments/` (one fragment per user-visible change), `docs/design/` (plan and specs).

## How to run the checks

- The fast checks need no LXD server: `ci/run-fast.sh`. They run lint, docs, licences, build, sanity and unit tests.
  GitHub Actions runs them on each pull request (`.github/workflows/fast.yml`): Python 3.11 with ansible-core 2.19,
  3.12 with 2.20 and 2.21, 3.13 with 2.22, and ansible-core devel as a job that can fail.
- `ansible-test` needs the tree at `.../ansible_collections/smcavoy/lxd`. Unit tests alone:
  `ansible-test units --venv --python 3.13`.
- Lint as CI does: `nox` from `antsibull-nox.toml`, or ruff with `--config ruff.toml` from a folder that holds
  `ansible_collections/`. Ruff run from the repository root reports false I001 import-order errors.
- `nox -e lint` reformats files on your machine. CI only checks the format (`ruff format --check`), so commit what
  the formatter changed.
- Line limit 160 for Python (ruff) and YAML (yamllint), changelog fragments included.
- The integration suite needs an LXD server that can run nested virtual machines. `ci/bootstrap.py` sets up a test
  project and a runner container there; `LXD_CI_URL`, `LXD_CI_PROJECT`, `LXD_CI_SERVER_CERT`, `LXD_CI_CLIENT_CERT`
  and `LXD_CI_CLIENT_KEY` tell the scripts how to reach it. It does not run in GitHub Actions. The maintainer runs
  it before a merge that changes modules or tests, and before a release.
- To run one target by hand, copy `tests/integration/integration_config.yml.template` to
  `tests/integration/integration_config.yml`, set the values, and use
  `ansible-test integration --allow-unsupported --local <target>`. Use a server that holds nothing you need: the
  targets create and delete objects.

## Rules

- Every fix ships with a test that fails on the old code. Run the new test against the old code to prove it.
- Check an LXD behaviour on a live server before you code around it (a curl or a short playbook).
- A user-visible change gets a changelog fragment.
- The changelog of a release:
  - Each release has an entry in `CHANGELOG.md` (made by `antsibull-changelog release` from the fragments). No
    release without it.
  - Each release has a section "Breaking Changes / Porting Guide". `antsibull-changelog` leaves out a section with
    no entry. So when no fragment of the release has `breaking_changes`, add the fragment
    `changelogs/fragments/<version>-no-breaking-changes.yml` with the one entry `None.` before
    `antsibull-changelog release`:

    ```yaml
    ---
    breaking_changes:
      - None.
    ```

    Check the section in `CHANGELOG.md` before the release commit. The rule starts with 0.3.0; the entries of the
    older releases stay as they are.
  - What a breaking change is: a change of the name of a field (an option or a return key), of the type of a field,
    or of what a field does or means. The test: a playbook that runs today behaves in another way with the new
    version (it warns, fails or gives an error where it did not). A fix can be a breaking change by this test. Its
    entry says what passed before, what happens now, and what the task writer changes.
  - Each breaking change explains the migration: the old name and the new name with an arrow (for example
    "return key `auth_group` -> `group`"), and what a task must change. A renamed option that keeps the old name as
    an alias is a minor change; its entry shows old name -> new name too, and says that no task must change.
  - `ci/check_interface.py` runs in the fast checks. It compares the options and the return values of each module
    with the last release tag (name, type, elements, required, choices, default, aliases; return key and type; a
    module that is gone). Each change that can break a task needs a `breaking_changes` entry that starts with the
    module name and ` - ` and holds the name of the option or of the return key in double backquotes. An option
    with a new name that keeps the old name as an alias is no finding, and no addition is. The limit: the check
    finds a change of the interface only. It does not find a change of behaviour (for example a value that a module
    now refuses). A person must find those with the test above. On GitHub Actions `ci/run-fast.sh` fetches the tags
    and a missing tag fails; in another tree with no release tag the check prints that it is skipped.
- A release sets the same version in `galaxy.yml` and in `COLLECTION_VERSION` of `plugins/module_utils/_client.py`
  (the User-Agent header). A unit test compares them.
- A release needs a full CI run that passed: the fast checks on GitHub and the full integration run on the LXD
  sandboxes, both green on the exact tree of the commit that gets the tag. A run on an earlier tree does not count:
  after a rebase or any later commit, run both again.
- Each `ansible.builtin.uri` read (GET) in an integration target has `retries: 3`, `delay: 2` and
  `until: <var> is not failed`: a busy test server can reset a connection, and one reset failed a full run. A `uri`
  write is never sent twice: it gets no retries. An assert must be able to fail: no `when` that can skip it.
- Never put a key, a token, a host name or an address of a real server in the repository. Use the names of the CI
  variables and example values (`lxd.example.org`, `192.0.2.10`).
- ansible-core 2.22 masks secrets on the controller. In a unit test the raw module output holds `invocation` and a
  `no_log` return value as they are, and names the secrets in `_ansible_new_secrets`.

## The LXD version of the tests

- Every sandbox of the integration suite runs LXD 6.10.2 or newer (since 2026-11-27). The suite no longer runs on
  LXD 6.10.1. The collection still states "LXD 6.10.1 or newer"; that minimum has no test now.
- `tests/lxd/sandbox/min-lxd-version` holds the minimum. The image build (`prepare.sh`) stops when the snap is older.
  `tests/lxd/lxdtest` reads the snap of each sandbox, prints `sandbox <name>: LXD <version>, snap revision <n>,
  channel <c>`, and fails the run (exit code 2) when one sandbox is older, also when all tests passed.
- `DEFAULT_LXD_CHANNEL` in `ci/lxd_remote.py` is `6/candidate`: on 2026-11-27 `6/stable` had 6.10.1 (revision 41228)
  and `6/candidate` had 6.10.2 (revision 41487). Set it back to `6/stable` when that channel has 6.10.2 or newer;
  the guard fails the run when the change comes too early. `LXD_CI_LXD_CHANNEL` overrides the channel for one run.
- The channel and the minimum are part of the sandbox image alias, so a change of either builds a new image.
- The full suite (78 targets and scenarios on 2026-11-27, 79 since the target `lxd_instance_vm`, 80 since the
  target `lxd_auth_oidc`) passed on LXD
  6.10.2 with no change to a module or a test. No difference in behaviour from 6.10.1 is known. The facts in the
  next section were found on 6.10.1.
- LXD 6.10.3 is the tested version since 0.3.2; the minimum stays at 6.10.2. The full suite passed on 6.10.3 (80 of
  80) with no change to a module. In December 2026 both `6/stable` and `6/candidate` have 6.10.3; the sandbox image
  of a month takes the snap of its channel when it is built.

## LXD 6.10.1 behaviour that the code depends on

- An expired `/operations/<id>/wait` slice answers HTTP 500 "context deadline exceeded"; the operation still runs.
- LXD keeps a finished operation only a short time; after a restart it knows none. The wait then gets 404.
- During its shutdown LXD answers HTTP 500 "... sql: database is closed".
- A command of `lxd_instance_exec` runs on in the instance when LXD restarts. A new run of the task runs it twice.
- LXD can answer an upload (403 on a file it cannot overwrite, 500 on a full disk) before it reads the body and
  then reset the connection. The answer is still readable; `_exchange` reads it.
- LXD cannot overwrite a file that root in the instance does not own when the mode gives no write to others;
  `lxd_instance_file` deletes it and writes it again.
- The `fingerprint` field of an instance source also takes an alias.
- The project limit `limits.disk` counts the configured disk sizes, not use. A VM root disk cannot be smaller
  than its image.
- On a full btrfs pool, exec fails (LXD cannot record the output) and so can a delete; grow the pool instead.
- A `PUT` of a network or a storage pool with `?target=<member>` replaces the whole config, the global keys too.
  Send the config of the member view with the new member-specific keys.
- The automatic cluster roles are `database-voter`, `database-standby` and `database-leader`. The evacuation modes
  are `stop`, `migrate` and `live-migrate`; LXD refuses any other name.
- A file `POST` for a directory that exists answers success and changes nothing. LXD does not replace a link, does
  not set the owner or mode of a link, and drops the setuid, setgid and sticky bits. A `GET` of a link returns its
  target as an absolute path.
- LXD stores ACL rules, forward ports and load balancer backends without spaces in their lists, and IP addresses in
  the canonical form. It returns the URL of a project entity in a permission with `?project=default`.
- A bearer identity keeps the type `Client token bearer` after its token expires; read `expires_at`. Expiry units
  are `S`, `M`, `H`, `d`, `w`, `m`, `y` (`1h` is not valid).
- An image update ignores the zero time in `expires_at`, so the expiry date of an image cannot go away. A snapshot
  create without `expires_at` uses `snapshots.expiry`; the zero time means "never".
- Only custom, container and virtual-machine volumes have a `/state`; an image volume answers 400.
- A restart of a frozen instance without `force` fails ("Instance is not running"); unfreeze it first.
- A failed `HEAD` has no body; the same path as a `GET` gives the error text.
- The listen address `0.0.0.0` or `::` of a network forward means "allocate an address"; a bridge refuses that.
  A load balancer on an OVN network is the same: each create with `0.0.0.0` makes one more load balancer at a new
  address, and none exists at `0.0.0.0` (seen on 6.10.2). Both modules refuse the unspecified address.
- A `GET` of one instance with `all-projects=true` answers 400; the list with `all-projects=true` and a filter works.
  The filter ignores the case of the value.
- LXD does not delete a cluster group that has members or that is in use (`used_by`: a project with
  `restricted.cluster.groups`, an instance placed with `target=@group`).
- LXD returns the proxy URL of `core.proxy_http` and `core.proxy_https` with its password.

## LXD 6.10.2 behaviour that the code depends on

Found on 2026-11-28, on LXD 6.10.2.

- LXD replaces `source` of a storage pool made on a block device: zfs with `zfs.pool_name`, lvm with `lvm.vg_name`
  (both default to the pool name), btrfs with the bare UUID of the file system. The value of the request stays in
  `volatile.initial_source`. A `PUT` that changes `source` of a created pool fails in the operation: "Pool source
  cannot be changed when not in pending state".
- An lvm pool create on a loop device can fail now and then with "Device or resource busy" at the thin pool step.
  The `lxd_storage_pool` target tests btrfs and zfs on loop devices, not lvm.
- A running instance refuses some changes. `LIVE_REFUSALS` in `plugins/module_utils/_restart.py` lists the errors
  that a stop, write and start cures, each with its place in the LXD source. Containers refuse no config key; they
  refuse devices that cannot hot-plug (an ipvlan NIC). VMs refuse keys outside the live-update list, CPU pinning
  changes, and memory growth over the start value. "Cannot allocate more CPUs than available" is not in the list:
  the start fails too.
- LXD adds devices in the order of their names and stops at the first failure. LXD deletes an ephemeral instance
  at its stop. After a failed device add, a `volatile.<device>.name` key can stay.
- An ipvlan NIC whose parent is the managed bridge of `eth0` fails at the start with a DNS name conflict; use a
  second bridge. The clean stop of a VM seconds after its start can time out; wait for the agent or use `force`.
  `security.secureboot` is not a valid VM key; `boot.mode` replaces it.
- A `PUT` or `PATCH` of a trust store entry with another `type` answers 403 "The certificate type cannot be
  changed".
- A pending TLS identity has the type `Client certificate (pending)`, and a `GET` of it holds no secret. The answer
  to the create holds the token.
- Cluster links work between two servers that are not clustered. A pending public link also has
  `volatile.pending_address`.
- A second upload of the same image files fails in the operation with "Image with same fingerprint already
  exists", also when LXD holds the image only as a cached image. A registry pull or a copy from a project of an
  image that exists answers success. The fingerprint of a split image is the SHA-256 of the metadata file followed
  by the rootfs file.
- LXD writes `features.images` into every new project. In a project with its own images, `public: true` answers
  400 "Images can only be marked public in the default project". Through a project with `features.images=false`
  the request makes the image of the default project public.
- A join token lists the addresses of the members that are online and not evacuated, in join order. Each presents
  the same cluster certificate, and `lxd init` uses the first that connects. On a certificate whose fingerprint is
  not the one of the token, `lxd init` stops and tries no other address; `lxd_cluster` does the same. LXD 6.10.2
  accepted a join token whose address list was changed.
- A server that joins a cluster presents the cluster certificate at once, so a wait that reconnects with the old
  pinned certificate fails until its timeout. A member that was removed from a cluster no longer listens on its
  HTTPS port.
- Permissions of an auth group: a `url` that does not match `entity_type` answers 400 "Entity type does not
  correspond to entity reference". An entity that does not exist answers 400 "Could not resolve permission URLs",
  but only when the group can view the project; else the error names the project. LXD accepts a name with a
  reserved character only percent-encoded, returns `/` as `%2F` and a space as `%20`, and returns `:`, `@`, `+` and
  `=` not encoded. A raw `:` or a raw space in the URL of an entity of a project (image alias, profile, storage
  volume, network zone) answers HTTP 500, so LXD refuses such a URL in the form in which it returns it.
  `lxd_auth_group` compares and sends each path segment as `quote(unquote(segment), safe="")`. A raw `/` in a
  name cannot work: write `%2F`.
- More on permissions of an auth group. 20 entity types can get a permission; 9 cannot (`container`,
  `instance_backup`, `instance_snapshot`, `cluster_member`, `cluster_group`, `storage_volume_backup`,
  `storage_volume_snapshot`, `operation`, `warning`). `lxd_auth_group` has one table of the 20 types
  (`ENTITY_FORMS`); a new type of LXD needs a row there, and works with `url` until then. The view of a project
  comes from `can_view`, `viewer`, `operator`, `can_edit` or `can_delete` on the project, or `admin`,
  `viewer`, `can_view_projects` or `project_manager` on the server; `can_view_instances` and
  `can_create_instances` on the project do not give it. The refusal has two texts: "the entity cannot be viewed by
  the group" for one permission, "Members of the group cannot view" for more than one. LXD does not find a
  fingerprint in upper case. An identity that the auth API made is an `identity` entity; a certificate of the trust
  store is a `certificate` entity; the wrong type answers "Failed finding entity ID". A volume on a member-local
  pool of a cluster needs `target` in the URL, and LXD returns the query as `project=...&target=...`. A placement
  group needs a cluster.
- Stop and start. A stop changes the ETag of an instance: it sets `volatile.last_state.power` to `STOPPED`, removes
  `volatile.<nic>.host_name` and adds `volatile.last_state.ready`. A stopped instance with
  `volatile.last_state.power: RUNNING` starts when the LXD daemon starts. So a write to an instance that the
  module stopped takes its `volatile.*` keys from a new read (`stopped_config()` in `_restart.py`), never from the
  read before the stop. A start that fails in its validation leaves the volatile keys as they are. A change that
  LXD accepts on a running container and that fails every later start: `raw.lxc` with
  `lxc.hook.pre-start = /bin/false`.
- Buckets. Only a `cephobject` pool has buckets: LXD 6.8 removed the local buckets, MinIO and
  `core.storage_buckets_address`. A bucket has no cluster member (`location` is empty, also in a cluster), so the
  URL of a bucket in a permission never has `target`, and `storage_volume` is the only type with that field. LXD
  refuses a bucket URL with `target`: "Failed finding entity ID" with `can_view`, and with another entitlement "the
  entity cannot be viewed by the group", so the hint of `lxd_auth_group` about the view of the project is wrong in
  that one case. One object gateway endpoint serves one `cephobject` pool.
- OIDC. LXD makes an OIDC identity at the first request with `Authorization: Bearer <access token>`. It sends the
  token to the `userinfo` endpoint of the issuer and does not read it, so an opaque token works. The claims `sub`,
  `email` and `email_verified: true` are required (the snap of `6/candidate` refuses a login without
  `email_verified`; the source tag 6.10.2 has no such check). The `id` of the identity is the email. The request
  needs a User-Agent in the form of the LXD client with `(cookiejar)`, else 403 "OIDC authentication requires
  persistent cookie support". An unknown token answers 401. An `http://` issuer on a plain address works; LXD reads
  its discovery document in the request that sets `oidc.issuer` with `oidc.client.id`, and answers 500 "Discovery has
  failed" and keeps the old config when it cannot. A mapping of an identity provider group made after the login
  takes effect at once in `effective_groups`. When an identity is deleted, LXD removes the permissions on it. The
  target `lxd_auth_oidc` starts its own small provider (`files/oidc_provider.py`) on the controller, so the test
  server must be able to open a connection to the controller.
- Names: an image alias accepts `/`, `:`, `@`, `+`, `=` and a space. A profile accepts all but `/`. A project, a
  storage pool and a custom volume accept `:`, `@`, `+` and `=`. A bridge network and an instance accept none.
- Restricted client certificates (an entry of the trust store with `restricted: true`; seen on 6.10.2 and 6.10.3). LXD
  has no entitlement for the entity types `instance_snapshot`, `instance_backup`, `storage_volume_snapshot` and
  `storage_volume_backup`, so it answers each read, `PUT`, `PATCH`, rename and `DELETE` of such an object, and the list
  of them, with HTTP 500 'No entitlements can be granted against entities of type "..."', also for an object that does
  not exist. The create (a `POST` to the collection) and a restore pass, because LXD checks them against the parent.
  `no_entitlements()` in `_client.py` finds that answer. The read of the instance with `recursion=1` holds its snapshots
  (with `size` -1) for such a certificate; the list of the custom volumes of a pool holds each volume snapshot as a volume
  named `<volume>/<snapshot>`, without `expires_at`. An identity with permissions from a group does not get the refusal.
  Backups (seen on 6.10.1 and 6.10.3): the instance read with `recursion=1` holds the instance backups in `backups`
  (all fields). LXD shows a volume backup nowhere to such a certificate: not in the volume read, not in the volume list.
  A create of a backup that exists ends in a failed operation with "Backup for instance "<i>/<b>" already exists" (or
  "for storage volume"). LXD checks the delete of an instance backup as `can_edit`, of a volume backup as `can_delete`,
  and the download of a volume backup as `can_edit`. The download of an instance backup works on 6.10.3 and gets the
  refusal on 6.10.1.
- With an option and its alias in one task, ansible-core 2.19 uses the value of the alias and warns "Both option
  X and its alias Y are set."
- With ansible-core 2.19, the items of a registered result of a task with `loop` have no `warnings`. Assert on
  the warnings of a task without a loop.
