# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""The pull-based runner ci/pull-runner/poller.py: what it tests, what it refuses, and what leaves the machine.

GitHub and Galaxy are a fake HTTP client. The repository is a real git repository in a temporary folder. The suite
command and ansible-galaxy are small scripts that print what the real ones print. No test opens a network connection.
"""

from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import typing as t
import urllib.parse
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "ci" / "pull-runner" / "poller.py"


def load() -> t.Any:
    """Return the script as a new module."""
    loader = importlib.machinery.SourceFileLoader("pull_runner_poller", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses looks the module up by name.
    sys.modules[loader.name] = module
    # No __pycache__ beside the script: the licence check of the fast checks would find the file.
    keep = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


ci = load()

TOKEN = "ghp_TESTTOKEN0123456789"
GALAXY_KEY = "galaxykey0123456789"
LABEL_TIME = "2026-01-01T10:00:00Z"

FAKE_SUITE = r"""
import os, pathlib, sys, time
here = pathlib.Path(__file__).parent
mode = (here / "mode").read_text().strip()
with open(here / "runs", "a") as handle:
    handle.write(os.getcwd() + "\n")
print("ENVIRONMENT " + " ".join(f"{k}={v}" for k, v in sorted(os.environ.items())))
print("MARKER " + pathlib.Path("ci/marker").read_text().strip())
print("job 1a2b3c4d: pushing the collection to lxdtest-runner")
print("[10:00:00] sandbox s1 on host01.internal.example (192.0.2.40) in project secret-ci-project")
if mode == "hang":
    sys.stdout.flush()
    time.sleep(120)
if mode == "silent":
    sys.exit(0)
print()
if mode == "pass":
    print(f"{'PASS':8} {'target':9} {'lxd_network':32} {12:6.0f} s")
    print(f"{'PASS':8} {'scenario':9} {'SC-WEB':32} {40:6.0f} s")
    print(f"{'SKIP':8} {'target':9} {'lxd_image':32} {0:6.0f} s  no ceph on host01.internal.example")
    print("\nRUN 20260101-100000  pass 2  fail 0  error 0  timeout 0  skip 1")
    print("=== TESTS PASSED (runner exit code 0)")
    sys.exit(0)
print(f"{'PASS':8} {'target':9} {'lxd_image':32} {12:6.0f} s")
print(f"{'FAIL':8} {'target':9} {'lxd_network':32} {33:6.0f} s  fatal: [host01.internal.example]: 192.0.2.40 refused in secret-ci-project")
print(f"{'TIMEOUT':8} {'scenario':9} {'SC-WEB':32} {900:6.0f} s  after 900 s")
print(f"{'FAIL':8} {'target':9} {'host01.internal.example':32} {1:6.0f} s")
print(f"{'ERROR':8} {'target':9} {'secret-ci-project':32} {1:6.0f} s")
print("\nRUN 20260101-100000  pass 1  fail 2  error 1  timeout 1  skip 0")
print("ERROR sandbox s1 at 192.0.2.40 runs LXD 6.10.1")
print("----- fail: target-lxd_network: fatal: [host01.internal.example]")
print("PASS     target    host01.internal.example  1 s")
print("=== TESTS FAILED (runner exit code 1)")
sys.exit(1)
"""

FAKE_GALAXY = r"""
import json, os, pathlib, sys
here = pathlib.Path(__file__).parent
with open(here / "galaxy-calls", "a") as handle:
    handle.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ)}) + "\n")
if sys.argv[2] == "build":
    tree = pathlib.Path(sys.argv[-1])
    version = [line.split()[1] for line in (tree / "galaxy.yml").read_text().splitlines() if line.startswith("version:")][0]
    (pathlib.Path(sys.argv[4]) / f"smcavoy-lxd-{version}.tar.gz").write_bytes(b"package")
sys.exit(int((here / "galaxy-exit").read_text()) if (here / "galaxy-exit").exists() else 0)
"""


class Origin:
    """A git repository that plays the GitHub repository."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")
        self.write("galaxy.yml", "namespace: smcavoy\nname: lxd\nversion: 1.2.3\n")
        self.write("ci/marker", "ci-of-main\n")
        for name in ("tests/integration/targets/lxd_network", "tests/integration/targets/lxd_image", "tests/scenarios/SC-WEB"):
            self.write(f"{name}/aliases", "lxd/standalone\n")
        self.main = self.commit("first")

    def git(self, *args: str) -> str:
        env = {"PATH": os.environ["PATH"], "HOME": str(self.path), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for who in ("AUTHOR", "COMMITTER"):
            env |= {f"GIT_{who}_NAME": "Test", f"GIT_{who}_EMAIL": "test@example.org"}
        return subprocess.run(["git", "-C", str(self.path), *args], env=env, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name: str, text: str) -> None:
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def pull(self, number: int, marker: str = "ci-of-the-pull-request") -> str:
        """Make a commit that only the pull request ref has. It changes ci/, which must not run on the poller machine."""
        self.git("checkout", "-q", "-b", f"pr-{number}-{marker}", "main")
        self.write("ci/marker", marker + "\n")
        self.write("plugins/change.py", f"# {marker}\n")
        sha = self.commit(f"pull request {number}")
        self.git("update-ref", f"refs/pull/{number}/head", sha)
        self.git("checkout", "-q", "main")
        return sha


class Hub:
    """The fake HTTP client: GitHub and Galaxy."""

    def __init__(self, origin: Origin) -> None:
        self.main = origin.main
        self.tags: list[tuple[str, str]] = []
        self.pulls: dict[int, dict] = {}
        self.timelines: dict[int, list[dict]] = {}
        self.pushed_at = "2026-01-01T09:00:00Z"
        self.galaxy_status = 404
        self.calls: list[tuple[str, str]] = []
        self.writes: list[tuple[str, str, t.Any]] = []
        self.fail: list[tuple[str, str, t.Any]] = []
        self.hosts_with_token: set[str] = set()

    def add_pull(self, number: int, sha: str, author: str = "owner", actor: str = "owner", labelled: bool = True, event_id: int = 100) -> None:
        labels = [{"name": "full-test"}] if labelled else [{"name": "bug"}]
        head = {"sha": sha, "repo": {"full_name": "fork/repo"}}
        self.pulls[number] = {"number": number, "updated_at": f"u-{sha}-{event_id}", "user": {"login": author}, "labels": labels, "head": head}
        self.timelines[number] = [{"event": "labeled", "id": event_id, "actor": {"login": actor}, "created_at": LABEL_TIME, "label": {"name": "full-test"}}]

    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None = None, timeout: float = 30.0) -> t.Any:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        self.calls.append((method, path))
        if "Authorization" in headers:
            self.hosts_with_token.add(parsed.hostname or "")
        for fail_method, pattern, failure in self.fail:
            if fail_method == method and re.search(pattern, path):
                if isinstance(failure, Exception):
                    raise failure
                return failure
        if parsed.hostname == "galaxy.example.org":
            return ci.Response(self.galaxy_status, {}, b"{}")
        data = json.loads(body) if body else None
        if method != "GET":
            assert headers.get("Authorization") == f"Bearer {TOKEN}"
            self.writes.append((method, path, data))
            if method == "DELETE":
                number = int(path.split("/")[5])
                self.pulls[number]["labels"] = []
            return ci.Response(201 if method == "POST" else 200, {}, b"{}")
        answer: t.Any
        if path == "/repos/o/r/git/ref/heads/main":
            answer = {"object": {"sha": self.main}}
        elif path == "/repos/o/r/tags":
            answer = [{"name": name, "commit": {"sha": sha}} for name, sha in self.tags] + [{"name": "v9", "commit": {"sha": self.main}}]
        elif path == "/repos/o/r/pulls":
            answer = list(self.pulls.values())
        elif path.startswith("/repos/o/r/pulls/"):
            answer = self.pulls[int(path.rsplit("/", 1)[1])]
        elif path.endswith("/timeline"):
            answer = self.timelines[int(path.split("/")[5])]
        elif path == "/repos/fork/repo":
            answer = {"pushed_at": self.pushed_at}
        else:
            return ci.Response(404, {}, b"{}")
        return ci.Response(200, {}, json.dumps(answer).encode())

    def statuses(self, sha: str | None = None) -> list[tuple[str, str]]:
        """Return (state, description) of the posted statuses, in order."""
        found = []
        for method, path, data in self.writes:
            if method == "POST" and "/statuses/" in path and (sha is None or path.endswith(sha)):
                assert set(data) == {"state", "context", "description"}, "a status has no target_url and no other field"
                assert data["context"] == "lxd-full" and len(data["description"]) <= 140
                found.append((data["state"], data["description"]))
        return found

    def comments(self) -> list[str]:
        return [data["body"] for method, path, data in self.writes if method == "POST" and path.endswith("/comments")]

    def label_removals(self) -> list[str]:
        return [path for method, path, _data in self.writes if method == "DELETE"]


class World:
    """One poller setup in a temporary folder."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.origin = Origin(tmp_path / "origin")
        self.hub = Hub(self.origin)
        self.tools = tmp_path / "tools"
        self.tools.mkdir()
        (self.tools / "fake_suite.py").write_text(FAKE_SUITE)
        (self.tools / "fake_galaxy.py").write_text(FAKE_GALAXY)
        self.mode("pass")
        (tmp_path / "lxd.env").write_text("LXD_CI_PROJECT=project-from-the-env-file\n")
        self.key_file = tmp_path / "galaxy-key"
        self.key_file.write_text(GALAXY_KEY + "\n")
        self.key_file.chmod(0o600)
        self.output: list[str] = []
        self.options: dict[str, t.Any] = {}

    def mode(self, mode: str) -> None:
        (self.tools / "mode").write_text(mode)

    def config(self) -> t.Any:
        values: dict[str, t.Any] = dict(
            repo="o/r",
            label_user="owner",
            allowed_authors=("owner",),
            state_dir=self.tmp / "state",
            work_dir=self.tmp / "work",
            env_file=str(self.tmp / "lxd.env"),
            clone_url=str(self.origin.path),
            command=(sys.executable, str(self.tools / "fake_suite.py")),
            max_runs=5,
            galaxy_url="https://galaxy.example.org/",
            galaxy_key_file=str(self.key_file),
            galaxy_command=(sys.executable, str(self.tools / "fake_galaxy.py")),
        )
        values.update(self.options)
        cfg = ci.Config(**values)
        cfg.state_dir.mkdir(exist_ok=True)
        cfg.work_dir.mkdir(exist_ok=True)
        return cfg

    def poll(self, dry_run: bool = False) -> t.Any:
        """Do one poll as a new process would: a new Poller that reads the state file."""
        poller = ci.Poller(self.config(), self.hub, dry_run=dry_run, token=TOKEN, say=self.output.append)
        poller.poll()
        return poller

    def state(self) -> dict:
        return json.loads((self.tmp / "state" / "state.json").read_text())

    def runs(self) -> int:
        """Return how often the suite command ran."""
        path = self.tools / "runs"
        return len(path.read_text().splitlines()) if path.exists() else 0

    def log(self, kind: str, sha: str) -> str:
        logs = sorted((self.tmp / "state" / "logs").glob(f"{kind}-{sha}-*.log"))
        return logs[-1].read_text()

    def galaxy_calls(self) -> list[dict]:
        path = self.tools / "galaxy-calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def sent(self) -> str:
        """Return every body that went to GitHub, as one text."""
        return json.dumps([data for _method, _path, data in self.hub.writes])


@pytest.fixture(name="world")
def world_fixture(tmp_path: Path) -> World:
    return World(tmp_path)


def baseline(world: World) -> None:
    """Do the first poll, which tests main, and forget its calls."""
    world.poll()
    world.hub.writes.clear()
    world.hub.calls.clear()


# ----------------------------------------------------------------------
# What is found, and what runs once


def test_main_tag_and_labelled_pull_request_are_tested(world: World) -> None:
    baseline(world)
    assert world.runs() == 1 and world.state()["runs"][f"main:{world.origin.main}"]["result"] == "success"
    world.origin.write("plugins/new.py", "# new\n")
    world.origin.write("galaxy.yml", "namespace: smcavoy\nname: lxd\nversion: 1.3.0\n")
    new_main = world.origin.commit("second")
    world.origin.git("tag", "1.3.0")
    pr = world.origin.pull(5)
    world.hub.main = new_main
    world.hub.tags = [("1.3.0", new_main)]
    world.hub.add_pull(5, pr)
    world.poll()
    assert world.runs() == 4
    for sha in (new_main, pr):
        assert world.hub.statuses(sha)[0] == ("pending", "the full LXD suite runs")
        assert world.hub.statuses(sha)[-1] == ("success", "passed: 2 passed, 1 skipped")
    runs = world.state()["runs"]
    assert {key.split(":")[0] for key in runs} == {"main", "tag", "pr"}
    assert runs[f"tag:{new_main}"]["ref"] == "1.3.0" and runs[f"pr:{pr}"]["pull"] == 5
    assert len(world.hub.comments()) == 1 and pr in world.hub.comments()[0] and "**success**" in world.hub.comments()[0]
    assert world.hub.hosts_with_token == {"api.github.com"}
    assert not list((world.tmp / "work").glob("run-*")), "the export of a run is removed"


def test_first_poll_does_not_test_old_tags(world: World) -> None:
    world.origin.git("tag", "1.2.3")
    world.hub.tags = [("1.2.3", world.origin.main)]
    world.poll()
    assert world.runs() == 1
    assert world.state()["runs"][f"tag:{world.origin.main}"]["result"] == "skipped"
    assert not world.galaxy_calls()


def test_a_commit_is_not_tested_twice(world: World) -> None:
    baseline(world)
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    world.poll()
    assert world.runs() == 2
    world.hub.writes.clear()
    world.poll()
    world.hub.pulls[5]["updated_at"] = "changed by a comment"
    world.poll()
    assert world.runs() == 2 and not world.hub.writes


def test_max_runs_leaves_the_rest_for_the_next_poll(world: World) -> None:
    world.options["max_runs"] = 1
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    world.poll()
    assert world.runs() == 1 and f"pr:{pr}" not in world.state()["runs"]
    world.poll()
    assert world.runs() == 2 and world.state()["runs"][f"pr:{pr}"]["result"] == "success"


# ----------------------------------------------------------------------
# The pull request rules


def test_pull_request_without_the_label_never_runs(world: World) -> None:
    baseline(world)
    world.hub.add_pull(5, world.origin.pull(5), labelled=False)
    world.poll()
    assert world.runs() == 1 and not world.hub.writes
    assert not [call for call in world.hub.calls if "timeline" in call[1]]


def test_label_by_another_user_is_refused(world: World) -> None:
    baseline(world)
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr, actor="someone-else")
    world.poll()
    assert world.runs() == 1
    assert world.hub.statuses(pr) == [("error", "refused: the full-test label was not added by the allowed user")]
    world.poll()
    assert len(world.hub.statuses(pr)) == 1, "the refusal is posted once"


def test_author_not_allowed_is_refused(world: World) -> None:
    baseline(world)
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr, author="outside-author")
    world.poll()
    assert world.runs() == 1
    assert world.hub.statuses(pr) == [("error", "refused: the author of the pull request is not in the allowed list of the runner")]


def test_new_push_after_the_label_is_refused(world: World) -> None:
    world.options["max_runs"] = 1
    old = world.origin.pull(5, "first-push")
    world.hub.add_pull(5, old)
    world.poll()  # This poll tests main and binds the label to the head. The pull request waits.
    assert world.state()["labels"]["5:100"]["sha"] == old and world.runs() == 1
    new = world.origin.pull(5, "second-push")
    world.hub.add_pull(5, new)  # the same label event, a new head
    world.poll()
    assert world.runs() == 1, "the new head does not run"
    assert world.hub.statuses(new) == [("error", ci.TEXT_NEW_LABEL)] and "needs a new full-test label" in ci.TEXT_NEW_LABEL
    assert world.hub.label_removals() == ["/repos/o/r/issues/5/labels/full-test"]
    assert not world.hub.statuses(old)
    # A new label (a new event) by the allowed user covers the new head.
    world.hub.add_pull(5, new, event_id=101)
    world.poll()
    assert world.runs() == 2 and world.hub.statuses(new)[-1][0] == "success"


def test_push_between_the_label_and_the_first_poll_is_refused(world: World) -> None:
    baseline(world)
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    world.hub.pushed_at = "2026-01-01T10:00:30Z"  # the head repository got a push 30 s after the label
    world.poll()
    assert world.runs() == 1 and world.hub.statuses(pr) == [("error", ci.TEXT_NEW_LABEL)]
    assert world.hub.label_removals() and "5:100" not in world.state()["labels"]


def test_head_that_moves_before_the_run_is_not_run(world: World) -> None:
    baseline(world)
    old = world.origin.pull(5, "first-push")
    world.hub.add_pull(5, old)
    world.origin.pull(5, "second-push")  # git has a newer head than the answer of the API
    world.poll()
    assert world.runs() == 1 and f"pr:{old}" not in world.state()["runs"]
    assert not world.hub.statuses(old)


def pull_and_timeline(head: str = "a" * 40, author: str = "owner") -> tuple[dict, list[dict]]:
    label = {"event": "labeled", "id": 1, "actor": {"login": "Owner"}, "created_at": LABEL_TIME, "label": {"name": "full-test"}}
    return {"number": 5, "user": {"login": author}, "head": {"sha": head}}, [label]


def decide(
    tmp_path: Path, pull: dict, timeline: list[dict], pushed_at: str | None = "2026-01-01T09:00:00Z", bound: str | None = None, **options: t.Any
) -> t.Any:
    cfg = ci.Config(repo="o/r", label_user="owner", allowed_authors=("owner",), state_dir=tmp_path, work_dir=tmp_path, **options)
    return ci.decide_pull(cfg, pull, timeline, pushed_at, bound)


def test_decide_pull_rules(tmp_path: Path) -> None:
    pull, timeline = pull_and_timeline()
    assert decide(tmp_path, pull, timeline).action == "run"
    assert decide(tmp_path, pull, timeline, bound="a" * 40).action == "run"
    assert decide(tmp_path, pull, timeline, bound="b" * 40).code == "push"
    assert decide(tmp_path, pull, []).code == "actor", "the label alone, with no event, is not enough"
    # The newest label event counts: an older one by the allowed user does not help.
    other = dict(timeline[0], id=2, actor={"login": "someone-else"})
    assert decide(tmp_path, pull, timeline + [other]).code == "actor"
    assert decide(tmp_path, pull, [other] + timeline).action == "run"
    # A label with another name by the allowed user does not count.
    assert decide(tmp_path, pull, [dict(timeline[0], label={"name": "bug"})]).code == "actor"
    assert decide(tmp_path, pull_and_timeline(author="outside")[0], timeline).code == "author"
    # Signs of a push after the label, each with a time of GitHub or a place in the timeline.
    forced = {"event": "head_ref_force_pushed", "created_at": "2026-01-01T10:00:01Z", "commit_id": "a" * 40}
    assert decide(tmp_path, pull, timeline + [forced]).code == "push"
    assert decide(tmp_path, pull, [dict(forced, created_at="2026-01-01T09:59:00Z")] + timeline).action == "run"
    assert decide(tmp_path, pull, timeline + [{"event": "committed", "sha": "a" * 40}]).code == "push"
    assert decide(tmp_path, pull, [{"event": "committed", "sha": "a" * 40}] + timeline).action == "run"
    assert decide(tmp_path, pull, timeline, pushed_at="2026-01-01T10:00:00Z").code == "push"
    assert decide(tmp_path, pull, timeline, pushed_at="2026-01-01T09:59:57Z").code == "push", "inside the margin of 5 s"
    assert decide(tmp_path, pull, timeline, pushed_at="2026-01-01T09:59:54Z").action == "run"
    assert decide(tmp_path, pull, timeline, pushed_at=None).code == "push", "a head repository that is gone proves nothing"
    assert decide(tmp_path, pull, timeline, pushed_at="2026-01-01T10:00:30Z").remove_label is True


def test_empty_allowed_authors_refuses_every_pull_request(tmp_path: Path) -> None:
    pull, timeline = pull_and_timeline()
    cfg = ci.Config(repo="o/r", label_user="owner", state_dir=tmp_path, work_dir=tmp_path)
    assert ci.decide_pull(cfg, pull, timeline, "2026-01-01T09:00:00Z", None).code == "author"


def test_sha_comment_closes_the_race(tmp_path: Path) -> None:
    pull, timeline = pull_and_timeline()

    def comment(body: str, user: str = "owner") -> dict:
        return {"event": "commented", "user": {"login": user}, "actor": {"login": user}, "body": body}

    assert decide(tmp_path, pull, timeline, require_sha_comment=True).code == "pin"
    assert decide(tmp_path, pull, timeline + [comment("full-test " + "a" * 40)], require_sha_comment=True).action == "run"
    assert decide(tmp_path, pull, timeline + [comment("full-test " + "b" * 40)], require_sha_comment=True).code == "push"
    assert decide(tmp_path, pull, timeline + [comment("full-test " + "a" * 40, user="outside")], require_sha_comment=True).code == "pin"
    assert decide(tmp_path, pull, timeline + [comment("please run full-test " + "a" * 40)], require_sha_comment=True).code == "pin"


def test_pull_request_runs_the_driver_of_main_and_gets_no_secret(world: World) -> None:
    baseline(world)
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    os.environ["PULL_RUNNER_TEST_SECRET"] = "secret-of-the-poller-process"
    try:
        world.poll()
    finally:
        del os.environ["PULL_RUNNER_TEST_SECRET"]
    log = world.log("pr", pr)
    assert "MARKER ci-of-main" in log, "ci/ of the run comes from main, not from the pull request"
    tree = Path((world.tools / "runs").read_text().splitlines()[-1])
    assert tree.name == "tree" and tree.parent.parent == world.tmp / "work", "the run is in a new folder of the work folder"
    assert "LXD_CI_PROJECT=project-from-the-env-file" in log, "the environment file reaches the run"
    environment = [line for line in log.splitlines() if line.startswith("ENVIRONMENT ")][0]
    assert TOKEN not in log and GALAXY_KEY not in log and "secret-of-the-poller-process" not in log
    assert "GITHUB" not in environment and "GALAXY" not in environment and "PULL_RUNNER_TEST_SECRET" not in environment


def test_tree_of_the_pull_request_is_the_labelled_commit(world: World) -> None:
    baseline(world)
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    seen: dict[str, t.Any] = {}
    real = ci.execute

    def spy(cfg: t.Any, tree: Path, log_path: Path) -> tuple[int, bool]:
        seen["change"] = (tree / "plugins" / "change.py").read_text()
        seen["results"] = (tree / "ci-results").is_dir() and not (tree / "ci-results").is_symlink()
        seen["git"] = (tree / ".git").exists()
        return real(cfg, tree, log_path)

    ci.execute = spy
    try:
        world.poll()
    finally:
        ci.execute = real
    assert seen == {"change": "# ci-of-the-pull-request\n", "results": True, "git": False}


def test_run_as_another_user_is_a_prefix_of_the_command(tmp_path: Path) -> None:
    cfg = ci.Config(
        repo="o/r", label_user="owner", state_dir=tmp_path, work_dir=tmp_path, env_file="/etc/x.env", run_prefix=("sudo", "-n", "-u", "lxdci", "--")
    )
    argv = ci.run_argv(cfg, Path("/work/tree"))
    assert argv[:7] == ["sudo", "-n", "-u", "lxdci", "--", "bash", "-c"]
    assert argv[8:] == ["pull-runner", "/etc/x.env", "/work/tree", "bash", "ci/run-lxd.sh"]


# ----------------------------------------------------------------------
# The result


def test_failed_run_names_only_folders_of_the_tree(world: World) -> None:
    baseline(world)
    world.mode("fail")
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    world.poll()
    assert world.hub.statuses(pr)[-1] == ("failure", "failed: 4 of 5 did not pass: lxd_network, SC-WEB and 2 unnamed")
    comment = world.hub.comments()[0]
    assert "`lxd_network`, `SC-WEB`" in comment and "pass 1, fail 2, error 1, timeout 1, skip 0" in comment
    # The log on the machine has the internal names. Nothing of them is in what went to GitHub.
    log = world.log("pr", pr)
    sent = world.sent()
    for internal in ("host01", "internal.example", "192.0.2.40", "secret-ci-project", "lxdtest-runner", "1a2b3c4d", "fatal", str(world.tmp)):
        assert internal in log or internal == str(world.tmp)
        assert internal not in sent
    assert world.state()["runs"][f"pr:{pr}"]["result"] == "failure"


def test_parse_log_drops_everything_but_checked_fields() -> None:
    names = {"lxd_network", "SC-WEB"}
    text = "\n".join(
        [
            "FAIL     target    lxd_network                          3 s  fatal: host01.internal.example 192.0.2.40 secret-ci-project",
            "FAIL     target    host01.internal.example              3 s",
            "FAIL     target    192.0.2.40                          3 s",
            "ERROR    target    secret-ci-project                    3 s",
            "ERROR sandbox s1 at 192.0.2.40 runs LXD 6.10.1",
            "FAIL     target    lxd_network                          3 s  a second line for the same test is not counted",
            " FAIL    target    SC-WEB                               3 s",
            "FAIL     host      SC-WEB                               3 s",
            "=== TESTS FAILED (runner exit code 1) on host01.internal.example",
            "=== TESTS FAILED (runner exit code 1)",
        ]
    )
    summary = ci.parse_log(text, names)
    assert summary.not_passed == ["lxd_network"] and summary.final == "failed"
    assert summary.counts == {"pass": 0, "fail": 3, "error": 1, "timeout": 0, "skip": 0}
    state, description = ci.classify(1, False, summary, 300)
    comment = ci.comment_text(state, description, "a" * 40, summary)
    for internal in ("host01", "192.0.2.40", "secret-ci-project", "sandbox", "fatal"):
        assert internal not in description + comment
    assert description == "failed: 4 of 4 did not pass: lxd_network and 3 unnamed"


def test_known_names_are_folders_with_safe_names(tmp_path: Path) -> None:
    targets = tmp_path / "tests" / "integration" / "targets"
    for name in ("lxd_network", "host01.internal.example", "with space", "x" * 65):
        (targets / name).mkdir(parents=True)
    (targets / "a_file").write_text("")
    (targets / "a_link").symlink_to(targets / "lxd_network")
    (tmp_path / "tests" / "scenarios" / "SC-WEB").mkdir(parents=True)
    assert ci.known_names(tmp_path) == {"lxd_network", "SC-WEB"}


def test_description_fits_the_limit() -> None:
    names = [f"lxd_target_number_{number}" for number in range(40)]
    summary = ci.Summary({"pass": 1, "fail": 45, "error": 0, "timeout": 0, "skip": 0}, names, "failed")
    state, description = ci.classify(1, False, summary, 300)
    assert state == "failure" and len(description) <= 140 and description.endswith("more and 5 unnamed")
    assert description.startswith("failed: 45 of 46 did not pass: lxd_target_number_0, ")
    assert ci.classify(0, False, ci.Summary({"pass": 0, "fail": 0, "error": 0, "timeout": 0, "skip": 0}, [], "passed"), 300)[0] == "error"
    assert ci.classify(0, False, ci.Summary({"pass": 3, "fail": 0, "error": 0, "timeout": 0, "skip": 0}, [], ""), 300)[0] == "error"
    assert ci.classify(0, False, ci.Summary({"pass": 3, "fail": 1, "error": 0, "timeout": 0, "skip": 0}, [], "passed"), 300)[0] == "failure"


def test_run_without_a_report_is_an_error(world: World) -> None:
    world.mode("silent")
    world.poll()
    assert world.hub.statuses(world.origin.main)[-1] == ("error", "runner error: the run ended with exit code 0 and no usable result")


def test_run_that_times_out(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ci, "KILL_GRACE_SECONDS", 5)
    world.options["timeout_minutes"] = 0.02
    world.mode("hang")
    world.poll()
    assert world.hub.statuses(world.origin.main)[-1] == ("error", "runner error: the run was stopped after 0.02 minutes")
    rec = world.state()["runs"][f"main:{world.origin.main}"]
    assert rec["state"] == "done" and rec["result"] == "error"
    world.poll()
    assert world.runs() == 1, "a run that timed out has a result; it does not run again"


def test_old_logs_are_removed(world: World) -> None:
    world.options["keep_logs"] = 2
    logs = world.tmp / "state" / "logs"
    logs.mkdir(parents=True)
    for number in range(4):
        (logs / f"main-old{number}.log").write_text("old")
        os.utime(logs / f"main-old{number}.log", (1000 + number, 1000 + number))
    world.poll()
    names = sorted(item.name for item in logs.iterdir())
    assert len(names) == 2 and "main-old3.log" in names and any(world.origin.main in name for name in names)


# ----------------------------------------------------------------------
# The lock, the crash rule, HTTP errors, the dry run


def write_ini(world: World, extra: str = "") -> Path:
    path = world.tmp / "poller.ini"
    path.write_text(
        f"[pull-runner]\nrepo = o/r\nlabel_user = owner\nstate_dir = {world.tmp}/state\nwork_dir = {world.tmp}/work\n"
        f"clone_url = {world.origin.path}\ncommand = {sys.executable} {world.tools}/fake_suite.py\n{extra}"
    )
    return path


def test_second_start_exits_at_once(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    ini = write_ini(world)
    (world.tmp / "state").mkdir()
    with open(world.tmp / "state" / "lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert ci.main(["--config", str(ini)], http=world.hub) == 0
    assert "Another poll holds the lock" in capsys.readouterr().out
    assert not world.hub.calls and world.runs() == 0


def test_main_runs_a_poll_and_needs_a_token(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert ci.main(["--config", str(write_ini(world))], http=world.hub) == 2
    assert "token_file is not set" in capsys.readouterr().err
    token_file = world.tmp / "token"
    token_file.write_text(TOKEN + "\n")
    token_file.chmod(0o644)
    ini = write_ini(world, f"token_file = {token_file}\n")
    assert ci.main(["--config", str(ini)], http=world.hub) == 2
    assert "mode 0600" in capsys.readouterr().err and not world.hub.calls
    token_file.chmod(0o600)
    assert ci.main(["--config", str(ini)], http=world.hub) == 0
    assert world.runs() == 1 and world.hub.statuses(world.origin.main)[-1][0] == "success"
    assert TOKEN not in capsys.readouterr().out
    assert ci.main(["--config", str(ini), "--forget", f"main:{world.origin.main}"], http=world.hub) == 0
    assert ci.main(["--config", str(ini)], http=world.hub) == 0
    assert world.runs() == 2


def test_unknown_config_key_is_an_error(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert ci.main(["--config", str(write_ini(world, "alowed_authors = owner\n"))], http=world.hub) == 2
    assert "unknown config key: alowed_authors" in capsys.readouterr().err


def test_example_config_loads() -> None:
    cfg = ci.load_config(str(SCRIPT.parent / "pull-runner.example.ini"))
    assert cfg.galaxy_publish is False and cfg.require_sha_comment is False
    assert cfg.command == ("bash", "ci/run-lxd.sh") and cfg.trusted_paths == ("ci",) and cfg.label == "full-test"


def crash(*_args: t.Any) -> tuple[int, bool]:
    """Stand in for the run: the poller process dies in the middle of it."""
    raise KeyboardInterrupt


def test_crash_in_a_run_gives_one_more_try_then_runner_error(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    key = f"main:{world.origin.main}"
    with monkeypatch.context() as patch:
        patch.setattr(ci, "execute", crash)
        with pytest.raises(KeyboardInterrupt):
            world.poll()
        rec = world.state()["runs"][key]
        assert rec["state"] == "running" and rec["attempts"] == 1 and "result" not in rec, "no result that the run did not give"
        assert world.hub.statuses() == [("pending", "the full LXD suite runs")]
        with pytest.raises(KeyboardInterrupt):
            world.poll()
        assert world.state()["runs"][key]["attempts"] == 2 and "result" not in world.state()["runs"][key]
    world.poll()
    assert world.runs() == 0, "after two runs without a result there is no third run"
    assert world.hub.statuses()[-1] == ("error", "runner error: the run stopped without a result")
    assert world.state()["runs"][key]["result"] == "error"


def test_crash_then_a_good_second_run(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(ci, "execute", crash)
        with pytest.raises(KeyboardInterrupt):
            world.poll()
    world.poll()
    rec = world.state()["runs"][f"main:{world.origin.main}"]
    assert world.runs() == 1 and rec["result"] == "success" and rec["attempts"] == 2


def test_rate_limit_and_http_errors_mark_nothing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    token_file = world.tmp / "token"
    token_file.write_text(TOKEN + "\n")
    token_file.chmod(0o600)
    ini = write_ini(world, f"token_file = {token_file}\n")
    limited = ci.Response(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1800000000"}, b'{"message": "API rate limit exceeded for 192.0.2.7"}')
    for answer in (limited, ci.Response(502, {}, b"bad gateway"), ci.ApiError("no answer"), ci.Response(200, {}, b"<html>")):
        world.hub.fail = [("GET", "/git/ref/heads/main$", answer)]
        assert ci.main(["--config", str(ini)], http=world.hub) == 75
        assert "The poll stops" in capsys.readouterr().out
    # The status pending cannot be set: no run, and nothing is marked.
    world.hub.fail = [("POST", "/statuses/", ci.Response(500, {}, b""))]
    assert ci.main(["--config", str(ini)], http=world.hub) == 75
    assert world.runs() == 0 and world.state()["runs"] == {}
    world.hub.fail = []
    assert ci.main(["--config", str(ini)], http=world.hub) == 0
    assert world.runs() == 1


def test_result_that_cannot_be_posted_is_posted_by_the_next_poll(world: World) -> None:
    baseline(world)
    world.mode("fail")
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    posts = {"count": 0}

    def flaky(method: str, url: str, headers: dict[str, str], body: bytes | None = None, timeout: float = 30.0) -> t.Any:
        if method == "POST" and "/statuses/" in url:
            posts["count"] += 1
            if posts["count"] == 2:
                return ci.Response(502, {}, b"")
        return real(method, url, headers, body, timeout)

    real = world.hub.request
    world.hub.request = flaky  # type: ignore[method-assign]
    with pytest.raises(ci.ApiError):
        world.poll()
    rec = world.state()["runs"][f"pr:{pr}"]
    assert rec["result"] == "failure" and rec["posted"] is False and rec["comment_posted"] is False
    assert world.hub.statuses(pr) == [("pending", "the full LXD suite runs")] and not world.hub.comments()
    world.poll()
    assert world.runs() == 2, "the result is posted without a new run"
    assert world.hub.statuses(pr)[-1][0] == "failure" and len(world.hub.comments()) == 1
    assert world.state()["runs"][f"pr:{pr}"]["posted"] is True


def test_dry_run_writes_nothing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.origin.git("tag", "1.2.3")
    pr = world.origin.pull(5)
    bad = world.origin.pull(6, "another")
    world.hub.add_pull(5, pr)
    world.hub.add_pull(6, bad, actor="someone-else")
    assert ci.main(["--config", str(write_ini(world, "allowed_authors = owner\nmax_runs = 5\n")), "--dry-run"], http=world.hub) == 0
    out = capsys.readouterr().out
    assert not world.hub.writes and world.runs() == 0
    assert not (world.tmp / "state" / "state.json").exists() and not (world.tmp / "state" / "logs").exists()
    assert not world.hub.hosts_with_token, "a dry run works without a token"
    assert f"dry run: would test main main at {world.origin.main}" in out
    assert f"dry run: would test pr #5 at {pr}" in out
    assert f"dry run: would set the status of {bad} to error: refused: the full-test label was not added" in out


# ----------------------------------------------------------------------
# Galaxy


def release(world: World, version: str = "1.3.0", tag: str = "1.3.0", on_main: bool = True) -> str:
    """Make a release commit with a tag after the first poll, and return the commit."""
    baseline(world)
    if not on_main:
        world.origin.git("checkout", "-q", "-b", "side")
    world.origin.write("galaxy.yml", f"namespace: smcavoy\nname: lxd\nversion: {version}\n")
    sha = world.origin.commit(f"release {version}")
    world.origin.git("tag", tag)
    world.origin.git("checkout", "-q", "main")
    if on_main:
        world.hub.main = sha
    world.hub.tags = [(tag, sha)]
    return sha


def test_galaxy_is_off_by_default(world: World) -> None:
    sha = release(world)
    world.poll()
    assert world.state()["runs"][f"tag:{sha}"]["result"] == "success"
    assert world.state()["runs"][f"tag:{sha}"]["galaxy"]["state"] == "off"
    assert not world.galaxy_calls()
    assert any("galaxy_publish is off, so no publish" in line for line in world.output)
    assert sum("ok      " in line for line in world.output) == 5, "the checks are printed"


def test_galaxy_publishes_when_every_check_holds(world: World) -> None:
    world.options["galaxy_publish"] = True
    sha = release(world)
    os.environ["PULL_RUNNER_TEST_SECRET"] = "secret-of-the-poller-process"
    try:
        world.poll()
    finally:
        del os.environ["PULL_RUNNER_TEST_SECRET"]
    build, publish = world.galaxy_calls()
    assert build["argv"][:3] == ["collection", "build", "--output-path"]
    assert publish["argv"][:4] == ["collection", "publish", "--server", "release"] and publish["argv"][4].endswith("/smcavoy-lxd-1.3.0.tar.gz")
    assert GALAXY_KEY not in json.dumps(build) and GALAXY_KEY not in " ".join(publish["argv"])
    assert publish["env"]["ANSIBLE_GALAXY_SERVER_RELEASE_TOKEN"] == GALAXY_KEY
    assert publish["env"]["ANSIBLE_CONFIG"].endswith("/ansible.cfg"), "ansible-galaxy refuses /dev/null as its config"
    assert publish["env"]["ANSIBLE_GALAXY_SERVER_RELEASE_URL"] == "https://galaxy.example.org/" and publish["env"]["ANSIBLE_GALAXY_SERVER_LIST"] == "release"
    assert TOKEN not in json.dumps([build, publish]) and "PULL_RUNNER_TEST_SECRET" not in publish["env"]
    assert world.state()["runs"][f"tag:{sha}"]["galaxy"]["state"] == "published"
    assert GALAXY_KEY not in (world.tmp / "state" / "state.json").read_text() and GALAXY_KEY not in world.sent()
    world.poll()
    assert len(world.galaxy_calls()) == 2, "one publish only"


def test_galaxy_switch_can_be_set_later(world: World) -> None:
    release(world)
    world.poll()
    world.poll()
    assert not world.galaxy_calls()
    world.options["galaxy_publish"] = True
    world.poll()
    assert len(world.galaxy_calls()) == 2 and world.runs() == 3, "no new run of the suite"


@pytest.mark.parametrize(
    "case, text",
    [
        ("not-on-main", "NOT MET  the tag commit is on main"),
        ("version", "NOT MET  the tag 1.3.0 is the version in galaxy.yml (1.2.9)"),
        ("on-galaxy", "NOT MET  Galaxy does not have smcavoy.lxd 1.3.0 yet (HTTP 200, 404 is needed)"),
        ("galaxy-down", "NOT MET  Galaxy does not have smcavoy.lxd 1.3.0 yet (HTTP 503, 404 is needed)"),
        ("failed-run", ""),
        ("dry-run", "dry run: would build smcavoy-lxd-1.3.0.tar.gz"),
    ],
)
def test_galaxy_conditions(world: World, case: str, text: str) -> None:
    world.options["galaxy_publish"] = True
    sha = release(world, version="1.2.9" if case == "version" else "1.3.0", on_main=case != "not-on-main")
    world.hub.galaxy_status = {"on-galaxy": 200, "galaxy-down": 503}.get(case, 404)
    if case == "failed-run":
        world.mode("fail")
    if case == "dry-run":
        world.options["galaxy_publish"] = False
        world.poll()
        world.options["galaxy_publish"] = True
        world.output.clear()
        world.poll(dry_run=True)
    else:
        world.poll()
    assert not world.galaxy_calls(), "no build and no publish"
    assert any(text in line for line in world.output)
    if case == "failed-run":
        assert world.state()["runs"][f"tag:{sha}"]["result"] == "failure" and not any(line.startswith("galaxy") for line in world.output)
    if case == "galaxy-down":
        # Galaxy gave no clear answer. The next poll asks again and publishes.
        world.hub.galaxy_status = 404
        world.poll()
        assert len(world.galaxy_calls()) == 2


def test_galaxy_never_for_a_pull_request_or_main(world: World) -> None:
    world.options["galaxy_publish"] = True
    baseline(world)
    pr = world.origin.pull(5)
    world.hub.add_pull(5, pr)
    poller = world.poll()
    assert world.state()["runs"][f"pr:{pr}"]["result"] == "success"
    # Also when a tag appears that names a commit which passed only as a pull request or as main: the tag gets its own run first.
    for kind, sha in (("pr", pr), ("main", world.origin.main)):
        poller.runs[f"tag:{sha}"] = dict(poller.runs[f"{kind}:{sha}"])
        poller.galaxy("1.2.3", sha)
    assert not world.galaxy_calls()


def test_failed_publish_is_not_tried_again(world: World) -> None:
    world.options["galaxy_publish"] = True
    (world.tools / "galaxy-exit").write_text("1")
    sha = release(world)
    world.poll()
    assert world.state()["runs"][f"tag:{sha}"]["galaxy"]["state"] == "failed"
    calls = len(world.galaxy_calls())
    world.poll()
    assert len(world.galaxy_calls()) == calls


def test_galaxy_key_file_must_be_private(world: World) -> None:
    world.options["galaxy_publish"] = True
    world.key_file.chmod(0o640)
    release(world)
    with pytest.raises(ci.ConfigError, match="mode 0600"):
        world.poll()
    assert not world.galaxy_calls()
