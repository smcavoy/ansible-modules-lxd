<!--
Copyright (c) 2026, Sean McAvoy
GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The pull runner: the full LXD suite, started from the side of the test machine

The full integration suite needs LXD servers that GitHub cannot reach, and GitHub must hold no LXD key. So a
machine of the maintainer asks GitHub what is new, runs the suite for one exact commit, and posts a short result.
`poller.py` does one such poll and exits. A timer outside this repository starts it. Host names, paths, units and
secrets stay outside the repository.

The design, the security analysis and the open items are in `docs/design/04-pull-runner.md`. Read it before you
allow a pull request author other than yourself.

## What one poll does

1. It takes a lock (`flock` on `<state_dir>/lock`). A second start while a poll runs prints one line and exits
   with 0.
2. It reads from GitHub: the head commit of `branch`, the tags of the form `X.Y.Z`, and the open pull requests
   that have the label now.
3. It tests, in this order, each new release tag, the head of `branch`, and each labelled pull request that passes
   the rules below. At most `max_runs` runs start in one poll; the rest waits for the next poll.
4. For each run: a clean export of exactly that commit in a new folder of `work_dir`, the status `pending`, the
   suite command with a timeout, the full log in `<state_dir>/logs/<kind>-<sha>-<time>.log`, then the status
   `success`, `failure` or `error`, and for a pull request one comment.
5. For a release tag that passed, it prints the Galaxy checks, and publishes only when `galaxy_publish` is on.

```
python3 ci/pull-runner/poller.py --config /etc/pull-runner/pull-runner.ini
python3 ci/pull-runner/poller.py --config /etc/pull-runner/pull-runner.ini --dry-run
```

`--dry-run` reads GitHub and Galaxy and prints what a poll would do. It sends no write to GitHub, starts no run,
publishes nothing and does not change the state file. It works without `token_file` on a public repository
(GitHub then allows 60 requests in an hour).

`--forget KIND:SHA` drops the record of one run (`main:<sha>`, `tag:<sha>` or `pr:<sha>`), so that the next poll
tests that commit again. `--forget-galaxy SHA` drops the Galaxy result of a tag commit.

Exit codes: 0 the poll is done; 2 a config error; 75 GitHub or the network did not answer as needed (rate limit,
HTTP error). After 75 nothing is marked as tested, and the next poll goes on. A timer can treat 75 as a success.

Needs: Python 3.11.4 or newer, `git`, `bash`. For the Galaxy step also `ansible-galaxy`. Standard library only.

## The config file

One INI file with the section `[pull-runner]`. `pull-runner.example.ini` has every key with an example value.
An unknown key is an error.

| Key | Default | Meaning |
| --- | --- | --- |
| `repo` | none, required | The GitHub repository, `owner/name`. |
| `label_user` | none, required | The one GitHub user whose `full-test` label counts. |
| `allowed_authors` | empty | Authors whose pull requests can run, separated by commas. Empty: no pull request runs. |
| `token_file` | none | File with the GitHub token, one line, mode 0600. Required except with `--dry-run`. |
| `state_dir` | none, required | Folder of the state file, the lock and the logs. |
| `work_dir` | none, required | Folder of the bare git copy and of the export of a run. |
| `env_file` | empty | File with the environment of the LXD run (`NAME=value` lines in shell syntax: the `LXD_CI_*` variables). |
| `branch` | `main` | The trusted branch. |
| `label` | `full-test` | The label that asks for a run of a pull request. |
| `context` | `lxd-full` | The context of the commit status. |
| `command` | `bash ci/run-lxd.sh` | The suite command. It starts in the root of the export. |
| `run_prefix` | empty | Words put before the command, to run it as another user, for example `sudo -n -u lxd-ci --`. |
| `trusted_paths` | `ci` | Paths that a pull request run takes from `branch`, not from the pull request. |
| `timeout_minutes` | `300` | The run gets SIGTERM after this time, and SIGKILL 20 s later. |
| `keep_logs` | `30` | The newest logs that stay in `<state_dir>/logs`. |
| `max_runs` | `1` | Runs that one poll can start. |
| `max_attempts` | `2` | Starts of a run that ends without a result (a crash), before the status `runner error`. |
| `push_margin_seconds` | `5` | A push this close before the label counts as a push after the label. |
| `require_sha_comment` | `false` | A pull request also needs a comment `full-test <full SHA>` of `label_user`. |
| `galaxy_publish` | `false` | Publish a release tag that passed. |
| `galaxy_key_file` | none | File with the Galaxy API key, one line, mode 0600. Read only for a publish. |
| `galaxy_url` | `https://galaxy.ansible.com/` | The Galaxy server. |
| `galaxy_command` | `ansible-galaxy` | The command for the build and the publish. |
| `api_url`, `clone_url` | GitHub | The API URL and the git URL. Change them only for a test. |

The poller never reads `env_file`. A shell of the run reads it (`set -a; . <env_file>`), so the file can belong to
the user of `run_prefix` and the poller user needs no read access. The run gets a new environment: `PATH`, `HOME`,
`LANG` and what `env_file` sets. No variable of the poller process reaches it. The GitHub token and the Galaxy key
are never in an environment variable of the poller; the Galaxy key is in the environment of the one
`ansible-galaxy collection publish` process only.

With `run_prefix`, the other user must be able to read `work_dir` and to run `bash`. The poller makes the folder
`ci-results` of the export writable for it.

## The state file

`<state_dir>/state.json`. Keep it; without it the next poll tests the head of `branch` again and treats every tag
as old.

- `runs`: one record for each commit and kind (`main`, `tag`, `pr`): result, description, time, log name, and
  for a tag the Galaxy result. A commit is never tested twice for the same kind.
- `labels`: the commit that each label event covers.
- `refusals`: refusals that have their status, so that each is posted once.
- The first poll (no state file) records every release tag that exists as `skipped`. Old releases get no run.

A crash: the record of a run says `running` from its start to its result. A poll that finds such a record holds
the lock, so that run is dead. It starts the run once more (`max_attempts = 2`). When that one also ends without a
result, the commit gets the status `error` with "runner error: the run stopped without a result", and no third
run. A run that reached its timeout has a result (`error`) and does not start again. Use `--forget` for a new run.

A result that GitHub did not accept (an HTTP error after the run) stays in the record, and the next poll posts it.
The suite does not run again for it.

## The pull request rules

A pull request runs only when all of these hold. Each refusal is a status `error` on the head commit, posted once.

1. It has the label now, and the newest `labeled` event for the label in its timeline is of `label_user`.
   Refusal: "refused: the full-test label was not added by the allowed user".
2. Its author is in `allowed_authors`. Refusal: "refused: the author of the pull request is not in the allowed
   list of the runner". The reason: the test project keeps its CI key in the runner container between runs, so
   code of an outside author must not run there until that changes.
3. The head commit is the commit that the label covers. Refusal: "needs a new full-test label: the head changed
   after the label, or that cannot be ruled out", and the poller removes the label. Remove the label and add it
   again to cover the new head. `docs/design/04-pull-runner.md` explains how the poller knows the commit, and
   the limit of that method. `require_sha_comment = true` closes the limit: the owner writes the comment
   `full-test <full SHA>` and then adds the label.

The same rules hold for a pull request from a fork and from a branch of the repository.

## Which code of a pull request runs where

- On the machine of the poller, as the poller user (it holds the GitHub token and can read the Galaxy key):
  `poller.py` and `git`. No file of a tested tree is executed. The poller reads the folder names under
  `tests/integration/targets` and `tests/scenarios`, and for a tag `galaxy.yml`.
- On the machine of the poller, as the run user, with the LXD variables: the suite command. For a pull request
  run the paths of `trusted_paths` (`ci/`) come from `branch`, so `ci/run-lxd.sh` and `ci/lxd_remote.py` are the
  merged ones. They read the files of the pull request (they pack the tree, and hash `tests/lxd/sandbox/`), and
  execute none of them.
- Inside the runner container and the sandboxes of the test server: everything else of the pull request
  (`tests/lxd/lxdtest`, the targets, the modules, the sandbox recipe).

So a change to `ci/` in a pull request is not what its full run uses. Keep `command` inside `trusted_paths`.

## What leaves the machine

The log stays in `state_dir`. The status and the comment are built from parsed fields only: the result, the
counts, and the names of tests that did not pass. A name is used only when the tested tree has a folder of that
name under `tests/integration/targets` or `tests/scenarios` and the name has only letters, digits, `_` and `-`.
All other text of the log is dropped. The description has at most 140 characters. There is no `target_url`.

## Galaxy

Off by default. After a poll finds a release tag whose full run passed, it prints these checks:

1. the full run of the tag commit passed (a run of the kind `tag`; a pull request run never counts);
2. the tag still names that commit;
3. the tag commit is the head of `branch` or an ancestor of it;
4. the tag is the `version` of `galaxy.yml` in that commit;
5. Galaxy does not have that version (the version URL answers 404; another answer than 200 or 404 means "ask
   again at the next poll").

Only when all hold and `galaxy_publish = true`, it builds the package from a clean export of the tag and runs
`ansible-galaxy collection publish`. The key goes in `ANSIBLE_GALAXY_SERVER_RELEASE_TOKEN`, not on the command
line. A publish that fails is not tried again; look at `<state_dir>/logs/galaxy-<tag>-<time>.log`, then use
`--forget-galaxy <sha>`. The poller creates no tag.

## What the owner provides

- A GitHub token for the one repository. As a fine-grained token: "Commit statuses" read and write, "Pull
  requests" read and write (the comment and the removal of the label), "Metadata" read. Nothing else.
- The label `full-test` in the repository.
- The config file, the folders, `env_file` for the LXD run, and a timer that starts one poll, for example every
  5 minutes. With systemd: a `oneshot` service with `SuccessExitStatus=75` and a timer with `OnUnitActiveSec=5min`.
- A copy of `poller.py` that the owner updates by hand from `branch`. The poller does not update itself.
