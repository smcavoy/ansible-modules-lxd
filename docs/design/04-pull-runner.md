# The pull runner: design and security analysis

Status: built as `ci/pull-runner/poller.py` with unit tests against fakes. It has not run against a live LXD
server, and it has posted nothing to GitHub. `ci/pull-runner/README.md` is the manual; this file gives the reasons.

## 1. Why pull

The full suite needs an LXD server with nested virtual machines. GitHub cannot reach it, and GitHub must hold no
key for it. A job on a machine of the maintainer asks GitHub what is new, tests one exact commit, and posts a
commit status with the context `lxd-full`. The public repository holds only generic code.

## 2. Threats and answers

| Threat | Answer |
| --- | --- |
| Someone opens a pull request with hostile code and it runs with the LXD key. | No run without the label of `label_user`, read from the timeline event, not from the label list. Authors outside `allowed_authors` are refused. |
| The owner labels a reviewed commit, then the author pushes another one. | The label covers one commit (section 3). Another head is refused and the label is removed. |
| Code of a pull request runs on the machine that holds the GitHub token. | The driver (`ci/`) of a pull request run comes from the main branch (section 4). The run has a new environment and can run as another user. |
| The log shows host names, addresses and the project name. | The log stays on the machine. The status and the comment hold parsed fields only (section 5). |
| A wrong package goes to Galaxy. | Five checks and a switch that is off (README). Never from a pull request. |
| The token goes to another host. | The HTTP client follows no redirect and sends the token only to URLs under `api_url`. |

## 3. Which commit a label covers

The `labeled` event of the timeline has an actor and a time, and no commit. Facts read from the API of this
repository on 2026-11-29, without a token:

- `head_ref_force_pushed` events have `created_at` (a time of GitHub) and `commit_id` (the new head).
- `committed` events have no `created_at`. They stand in the timeline at the committer date of the commit, which
  the author of the commit sets. So a commit with an old date can stand before a label that is older than its
  push. A `committed` event after the label proves a push; none proves nothing.
- A normal push (not forced) makes no event with a time of GitHub.
- `pushed_at` of a repository is the time of the last push to any of its branches. For the force push of one pull
  request it was 2 s before the `created_at` of the event.
- The repository activity endpoint lists pushes with a time, but only for branches of that repository. It does
  not help for a fork.

The method of the poller:

1. At the first poll that sees a label event (by its `id`), the poller binds the event to the head commit that the
   API gives, and stores that. From then on only that commit runs for that event. A new head is refused; a new
   label event makes a new binding. Just before the run it reads the head again, and after `git fetch` of
   `refs/pull/<n>/head` it compares the commit once more. So the run is always the bound commit.
2. Before it binds, it must rule out a push between the label and this poll. It refuses when
   - a `head_ref_force_pushed` event is newer than the label minus `push_margin_seconds`, or
   - a `committed` event stands after the label event, or
   - `pushed_at` of the head repository (read after the head commit) is newer than the label minus the margin, or
     is not known.

   The third check is the one with a time that the pull request author does not control. It also refuses when
   another branch of the head repository got a push after the label. Then remove the label and add it again.

The race that stays. The window is from the label to the first poll after it: the timer interval plus the time a
running suite takes (a poll does not start while another runs), so minutes to hours. Inside that window a push is
missed only if `pushed_at` does not show it. That is not known to happen, and it is not proven impossible: GitHub
does not document `pushed_at` as a security signal, a copy of the value could be stale, and it is not tested how
an update of a branch through the API or the "Update branch" button changes it. None of this was tested with a
real push, because the work so far wrote nothing to GitHub.

The control without a race: `require_sha_comment = true`. Then the owner writes the comment `full-test <full
SHA>` and adds the label. The poller takes the newest such comment of `label_user` from the timeline and runs only
when the head is that commit. GitHub lets only the comment author and the maintainers of the repository edit a
comment. Use this before any outside author is in `allowed_authors`. Today the default refuses outside authors, so
the race concerns only pushes of the owner.

## 4. Which code runs where

Read from `ci/run-lxd.sh`, `ci/lxd_remote.py`, `ci/bootstrap.py` and `tests/lxd/lxdtest`:

- `ci/run-lxd.sh` starts `ci/lxd_remote.py`. That script takes its tree from its own place (`ROOT` is the parent
  of `ci/`). It packs the tree, pushes it into the runner container through the LXD API, starts
  `tests/lxd/lxdtest` there, prints the output, pulls a results archive and unpacks it with the `data` filter of
  `tarfile`. It executes no file of the tree on the machine where it runs. It reads `tests/lxd/sandbox/*` for the
  image name. `ci/bootstrap.py` is the same: it sends the sandbox recipe to the server and runs it there.
- So only `ci/` is executed on the machine of the poller. For a pull request run the poller exports the pull
  request commit and then replaces `ci/` with the `ci/` of the main branch. `ROOT` needs no change for that,
  because the tree under test and the driver are in one folder. A link named `ci` or `ci-results` in the pull
  request is removed first, and the export refuses a link that leaves the folder.
- `tests/lxd/lxdtest`, the playbooks, the modules and the sandbox recipe of the pull request run in the runner
  container and in the sandboxes.

Protected: the GitHub token and the Galaxy key (not in the environment of the run, not readable by the run user
when `run_prefix` names another user and the files have the mode 0600), and the poller machine from pull request
code.

Not protected:

- The LXD client key of the test project. The run user holds it, and the runner container keeps its own copy
  between runs. Code of a pull request runs in that container. That is why `allowed_authors` exists.
- The verdict of a pull request run. The pull request can change its own tests and `lxdtest`, so "success" means
  "the suite of this pull request passed", not more. Review the diff of `tests/` before the label.
- One bit for each test. Which tests fail is visible in the status, so hostile code in an allowed pull request
  could signal a few bits. Free text cannot leave.
- Without `run_prefix` the run has the user of the poller and could read the token file. The trusted driver is
  then the only guard.

## 5. The result parser

`tests/lxd/lxdtest` prints one line for each test (`report`):
`f"{status.upper():8} {kind:9} {name:32} {seconds:6.0f} s{reason}"`, with the status `PASS`, `FAIL`, `ERROR`,
`TIMEOUT` or `SKIP` and the kind `target` or `scenario`. `ci/lxd_remote.py` ends with
`=== TESTS PASSED (runner exit code 0)` or `=== TESTS FAILED (runner exit code <n>)`.

The poller matches these two forms with anchored patterns and drops every other line and the reason. Each test
counts once (the first line wins). `success` needs all of: exit code 0, the final line `PASSED`, at least one
`PASS`, and no `FAIL`, `ERROR` or `TIMEOUT`. With a test that did not pass the state is `failure`. Everything else
is `error` ("runner error"), also a timeout.

## 6. Open items

- No run against a live LXD server and no write to GitHub yet. The first real use should start with `--dry-run`.
- After a timeout the poller stops the local command. The suite in the runner container can go on until its own
  end; the run lock of `lxdtest` then makes the next run wait.
- With `run_prefix` and `sudo`, the stop after a timeout relies on `sudo` passing SIGTERM on. Not tested.
- A release tag gets its own run, also when the same commit passed as the head of the main branch.
- The runner container keeps the CI key between runs. When that changes, outside authors can be allowed.
