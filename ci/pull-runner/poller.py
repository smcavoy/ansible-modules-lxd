# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pull-based runner of the full LXD suite: one poll, then exit.

The full suite needs LXD servers that GitHub cannot reach, and GitHub must hold no LXD key. So a machine of the
maintainer runs this script on a timer. One poll:

1. finds the head commit of the main branch, the release tags (X.Y.Z) and the open pull requests with the label;
2. for a pull request, checks who added the label, who wrote the pull request and which commit the label covers;
3. makes a clean export of exactly that commit, runs the suite command, and keeps the full log on this machine;
4. posts a commit status (and for a pull request one comment) that holds only parsed and checked fields;
5. for a release tag that passed, and only when the switch is on, builds the collection and publishes it to Galaxy.

Usage:
    python3 ci/pull-runner/poller.py --config /path/to/pull-runner.ini [--dry-run] [--forget KIND:SHA]

README.md in this folder explains each config key, the security rules and what they do not cover.
The script needs Python 3.11.4 or newer and git. It uses the standard library only.

Exit codes: 0 the poll is done (also when another poll holds the lock); 2 a config error; 75 GitHub or the network
did not answer as needed, the next poll tries again.
"""

from __future__ import annotations

import argparse
import configparser
import dataclasses
import datetime
import fcntl
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import typing as t
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SECTION = "pull-runner"
EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_TEMPFAIL = 75
DESCRIPTION_LIMIT = 140
# After the timeout the run gets SIGTERM, and SIGKILL this many seconds later.
KILL_GRACE_SECONDS = 20
MAX_PAGES = 20
COMMENT_NAMES = 30

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
TAG_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# The lines that tests/lxd/lxdtest prints in its report, and the last line of ci/lxd_remote.py.
RESULT_LINE_RE = re.compile(r"^(PASS|FAIL|ERROR|TIMEOUT|SKIP) +(target|scenario) +(\S+) +(\d{1,7}) s(?:  .*)?$")
FINAL_LINE_RE = re.compile(r"^=== TESTS (PASSED|FAILED) \(runner exit code (\d{1,3})\)$")
PIN_COMMENT_RE = re.compile(r"^full-test ([0-9a-f]{40})$")

TEXT_PENDING = "the full LXD suite runs"
TEXT_NEW_LABEL = "needs a new full-test label: the head changed after the label, or that cannot be ruled out"
TEXT_ACTOR = "refused: the full-test label was not added by the allowed user"
TEXT_AUTHOR = "refused: the author of the pull request is not in the allowed list of the runner"
TEXT_PIN = "refused: needs a comment 'full-test <commit SHA>' by the allowed user, then a new label"
TEXT_CRASH = "runner error: the run stopped without a result"


class ConfigError(Exception):
    """The config file, a secret file or a command line value is not usable."""


class ApiError(Exception):
    """GitHub, Galaxy or the network did not answer as needed. Nothing is marked as tested."""


class RunSkip(Exception):
    """A run cannot start now. Nothing is marked; a later poll looks again."""


# ----------------------------------------------------------------------
# Config


@dataclasses.dataclass
class Config:
    """The values of the config file. README.md explains each key."""

    repo: str
    label_user: str
    state_dir: Path
    work_dir: Path
    token_file: str = ""
    env_file: str = ""
    allowed_authors: tuple[str, ...] = ()
    api_url: str = "https://api.github.com"
    clone_url: str = ""
    branch: str = "main"
    label: str = "full-test"
    context: str = "lxd-full"
    command: tuple[str, ...] = ("bash", "ci/run-lxd.sh")
    run_prefix: tuple[str, ...] = ()
    trusted_paths: tuple[str, ...] = ("ci",)
    timeout_minutes: float = 300.0
    keep_logs: int = 30
    max_runs: int = 1
    max_attempts: int = 2
    push_margin_seconds: int = 5
    require_sha_comment: bool = False
    galaxy_publish: bool = False
    galaxy_key_file: str = ""
    galaxy_url: str = "https://galaxy.ansible.com/"
    galaxy_command: tuple[str, ...] = ("ansible-galaxy",)

    def __post_init__(self) -> None:
        if not REPO_RE.match(self.repo):
            raise ConfigError("repo must have the form owner/name")
        if not self.label_user:
            raise ConfigError("label_user is not set")
        if not self.clone_url:
            self.clone_url = f"https://github.com/{self.repo}.git"
        if not self.api_url.startswith("https://"):
            raise ConfigError("api_url must start with https://")
        self.api_url = self.api_url.rstrip("/")
        for path in self.trusted_paths:
            if path.startswith("/") or ".." in Path(path).parts or not path.strip("./"):
                raise ConfigError(f"trusted_paths: {path!r} must be a path inside the repository")
        if not self.command:
            raise ConfigError("command is empty")
        if self.max_attempts < 1 or self.max_runs < 1 or self.keep_logs < 1 or self.timeout_minutes <= 0:
            raise ConfigError("max_attempts, max_runs, keep_logs and timeout_minutes must be greater than 0")


def load_config(path: str) -> Config:
    """Read the config file. An unknown key is an error, so a typing mistake cannot switch a rule off."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding="utf-8") as handle:
            parser.read_file(handle)
    except (OSError, configparser.Error) as exc:
        raise ConfigError(f"cannot read the config file: {exc}") from exc
    if not parser.has_section(SECTION):
        raise ConfigError(f"the config file has no section [{SECTION}]")
    fields = {field.name: field for field in dataclasses.fields(Config)}
    values: dict[str, t.Any] = {}
    for key, raw in parser.items(SECTION):
        if key not in fields:
            raise ConfigError(f"unknown config key: {key}")
        kind = fields[key].type
        try:
            if kind == "Path":
                values[key] = Path(raw)
            elif kind == "bool":
                values[key] = parser.getboolean(SECTION, key)
            elif kind == "int":
                values[key] = int(raw)
            elif kind == "float":
                values[key] = float(raw)
            elif key in ("allowed_authors", "trusted_paths"):
                values[key] = tuple(item for item in re.split(r"[,\s]+", raw) if item)
            elif kind.startswith("tuple"):
                values[key] = tuple(shlex.split(raw))
            else:
                values[key] = raw.strip()
        except ValueError as exc:
            raise ConfigError(f"config key {key}: {exc}") from exc
    for key in ("repo", "label_user", "state_dir", "work_dir"):
        if key not in values:
            raise ConfigError(f"config key {key} is not set")
    return Config(**values)


def read_secret(path: str, what: str) -> str:
    """Return the text of a secret file. Refuse a file that the group or others can read."""
    try:
        mode = os.stat(path).st_mode
        if mode & 0o077:
            raise ConfigError(f"the {what} file must have the mode 0600: the group or others can read it")
        with open(path, encoding="utf-8") as handle:
            value = handle.read().strip()
    except OSError as exc:
        raise ConfigError(f"cannot read the {what} file: {exc.strerror}") from exc
    if not value or "\n" in value:
        raise ConfigError(f"the {what} file must hold one line")
    return value


def utc_now() -> str:
    """Return the time in UTC as GitHub writes it."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text: object) -> datetime.datetime | None:
    """Return a GitHub time stamp as a datetime, or None."""
    try:
        return datetime.datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


# ----------------------------------------------------------------------
# HTTP: the one client. The tests replace it with a fake.


@dataclasses.dataclass
class Response:
    """One HTTP answer."""

    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> t.Any:
        """Return the decoded body."""
        try:
            return json.loads(self.body or b"null")
        except ValueError as exc:
            raise ApiError("an answer is not JSON") from exc


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Follow no redirect: the token must not go to another host."""

    def redirect_request(self, *args: t.Any, **kwargs: t.Any) -> None:
        return None


class Http:
    """Send one HTTPS request and return the answer. An HTTP error status is an answer, not an exception."""

    def __init__(self) -> None:
        self.opener = urllib.request.build_opener(_NoRedirect)

    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None = None, timeout: float = 30.0) -> Response:
        """Send the request. Raise ApiError when no HTTP answer comes."""
        if not url.startswith("https://"):
            raise ApiError("only https:// URLs are allowed")
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
        except urllib.error.HTTPError as exc:
            return Response(exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read())
        except (OSError, urllib.error.URLError) as exc:
            raise ApiError(f"no answer to {method} {urllib.parse.urlparse(url).path}: {type(exc).__name__}") from exc


class GitHub:
    """The GitHub calls of the poller. Every write goes through write(), which a dry run turns into a printed line."""

    def __init__(self, http: t.Any, cfg: Config, token: str, dry_run: bool, say: t.Callable[[str], None]) -> None:
        self.http = http
        self.cfg = cfg
        self.token = token
        self.dry_run = dry_run
        self.say = say
        self.base = f"{cfg.api_url}/repos/{cfg.repo}"

    def call(self, method: str, url: str, body: object = None, ok: tuple[int, ...] = (200,)) -> Response:
        """Send one request to the API. Raise ApiError for the rate limit and for a status that is not expected."""
        if not url.startswith(self.cfg.api_url + "/"):
            raise ApiError("a URL outside the API was refused")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "lxd-pull-runner"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        resp = self.http.request(method, url, headers, data)
        path = urllib.parse.urlparse(url).path
        if resp.status in (403, 429) and (resp.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in resp.headers):
            reset = resp.headers.get("x-ratelimit-reset") or resp.headers.get("retry-after") or "?"
            raise ApiError(f"the GitHub rate limit is used up on {method} {path} (reset or wait: {reset})")
        if resp.status not in ok:
            raise ApiError(f"HTTP {resp.status} on {method} {path}")
        return resp

    def pages(self, url: str) -> list[t.Any]:
        """Return the items of a list, over all its pages."""
        items: list[t.Any] = []
        for _page in range(MAX_PAGES):
            resp = self.call("GET", url)
            data = resp.json()
            if not isinstance(data, list):
                raise ApiError("a list answer is not a list")
            items.extend(data)
            match = re.search(r'<([^>]+)>;\s*rel="next"', resp.headers.get("link", ""))
            if not match:
                return items
            url = match.group(1)
        raise ApiError("a list has too many pages")

    def branch_head(self) -> str:
        """Return the head commit of the main branch."""
        data = self.call("GET", f"{self.base}/git/ref/heads/{self.cfg.branch}").json()
        return check_sha((data.get("object") or {}).get("sha"))

    def tags(self) -> list[tuple[str, str]]:
        """Return the release tags as (name, commit), oldest version first."""
        found = []
        for item in self.pages(f"{self.base}/tags?per_page=100"):
            name = str(item.get("name"))
            if TAG_RE.match(name):
                found.append((name, check_sha((item.get("commit") or {}).get("sha"))))
        return sorted(found, key=lambda pair: tuple(int(part) for part in pair[0].split(".")))

    def labelled_pulls(self) -> list[dict]:
        """Return the open pull requests that have the label now."""
        pulls = []
        for item in self.pages(f"{self.base}/pulls?state=open&per_page=100"):
            if any(label.get("name") == self.cfg.label for label in item.get("labels") or []):
                check_sha((item.get("head") or {}).get("sha"))
                int(item["number"])
                pulls.append(item)
        return pulls

    def pull_head(self, number: int) -> str:
        """Return the head commit of a pull request now."""
        return check_sha((self.call("GET", f"{self.base}/pulls/{number}").json().get("head") or {}).get("sha"))

    def timeline(self, number: int) -> list[dict]:
        """Return the timeline events of a pull request, oldest first."""
        return self.pages(f"{self.base}/issues/{number}/timeline?per_page=100")

    def repo_pushed_at(self, full_name: str) -> str:
        """Return the time of the last push to a repository (any branch), as GitHub recorded it."""
        if not REPO_RE.match(full_name):
            raise ApiError("the name of the head repository is not valid")
        return str(self.call("GET", f"{self.cfg.api_url}/repos/{full_name}").json().get("pushed_at") or "")

    def write(self, method: str, url: str, body: object, ok: tuple[int, ...], what: str) -> None:
        """Send a write, or print it in a dry run."""
        if self.dry_run:
            self.say(f"dry run: would {what}")
            return
        self.call(method, url, body, ok)

    def post_status(self, sha: str, state: str, description: str) -> None:
        """Set the commit status. It has no target_url."""
        description = description[:DESCRIPTION_LIMIT]
        body = {"state": state, "context": self.cfg.context, "description": description}
        self.write("POST", f"{self.base}/statuses/{check_sha(sha)}", body, (201,), f"set the status of {sha} to {state}: {description}")

    def post_comment(self, number: int, text: str) -> None:
        """Add one comment to a pull request."""
        self.write("POST", f"{self.base}/issues/{int(number)}/comments", {"body": text}, (201,), f"comment on pull request {number}: {text!r}")

    def remove_label(self, number: int) -> None:
        """Remove the label from a pull request."""
        name = urllib.parse.quote(self.cfg.label, safe="")
        self.write(
            "DELETE", f"{self.base}/issues/{int(number)}/labels/{name}", None, (200, 204), f"remove the label {self.cfg.label} from pull request {number}"
        )


def check_sha(value: object) -> str:
    """Return a full commit SHA. Anything else from the API stops the poll."""
    if not isinstance(value, str) or not SHA_RE.match(value):
        raise ApiError("an answer holds no valid commit SHA")
    return value


# ----------------------------------------------------------------------
# The pull request rules


@dataclasses.dataclass
class Decision:
    """What to do with a labelled pull request."""

    action: str  # "run" or "refuse"
    code: str = ""
    text: str = ""
    remove_label: bool = False
    why: str = ""


def newest_label_event(timeline: list[dict], label: str) -> tuple[int, dict] | None:
    """Return the position and the newest `labeled` event of the label."""
    found = None
    for index, event in enumerate(timeline):
        if event.get("event") == "labeled" and (event.get("label") or {}).get("name") == label:
            found = (index, event)
    return found


def same_user(left: object, right: object) -> bool:
    """Compare two GitHub logins. GitHub ignores the case."""
    return isinstance(left, str) and isinstance(right, str) and bool(left) and left.lower() == right.lower()


def decide_pull(cfg: Config, pull: dict, timeline: list[dict], pushed_at: str | None, bound_sha: str | None) -> Decision:
    """Apply the rules to one labelled pull request.

    pushed_at is the last push time of the head repository; it is needed only when the label has no bound commit yet.
    bound_sha is the commit that an earlier poll bound to this label event, or None.
    """
    head = pull["head"]["sha"]
    found = newest_label_event(timeline, cfg.label)
    if found is None:
        return Decision("refuse", "actor", TEXT_ACTOR, why="the timeline has no labeled event for the label")
    index, event = found
    if not same_user((event.get("actor") or {}).get("login"), cfg.label_user):
        return Decision("refuse", "actor", TEXT_ACTOR, why="another user added the label")
    author = (pull.get("user") or {}).get("login")
    if not any(same_user(author, allowed) for allowed in cfg.allowed_authors):
        return Decision("refuse", "author", TEXT_AUTHOR, why="the author is not in allowed_authors")
    if bound_sha is not None:
        if bound_sha != head:
            return Decision("refuse", "push", TEXT_NEW_LABEL, remove_label=True, why="the head is not the commit that the label covers")
        return Decision("run")

    # First sight of this label event. The event has no commit, so prove that the head did not move since the label.
    if cfg.require_sha_comment:
        pins = [
            PIN_COMMENT_RE.match(str(item.get("body") or "").strip())
            for item in timeline
            if item.get("event") == "commented" and same_user((item.get("user") or item.get("actor") or {}).get("login"), cfg.label_user)
        ]
        named = [pin.group(1) for pin in pins if pin]
        if not named:
            return Decision("refuse", "pin", TEXT_PIN, why="no comment of the allowed user names a commit")
        if named[-1] != head:
            return Decision("refuse", "push", TEXT_NEW_LABEL, remove_label=True, why="the comment of the allowed user names another commit")
    labelled = parse_time(event.get("created_at"))
    if labelled is None:
        return Decision("refuse", "push", TEXT_NEW_LABEL, remove_label=True, why="the label event has no time")
    limit = labelled - datetime.timedelta(seconds=cfg.push_margin_seconds)
    for position, item in enumerate(timeline):
        kind = item.get("event")
        if kind == "head_ref_force_pushed":
            when = parse_time(item.get("created_at"))
            if when is None or when >= limit:
                return Decision("refuse", "push", TEXT_NEW_LABEL, remove_label=True, why="a force push is newer than the label")
        elif kind == "committed" and position > index:
            return Decision("refuse", "push", TEXT_NEW_LABEL, remove_label=True, why="the timeline lists a commit after the label")
    pushed = parse_time(pushed_at)
    if pushed is None:
        return Decision("refuse", "push", TEXT_NEW_LABEL, remove_label=True, why="the last push time of the head repository is not known")
    if pushed >= limit:
        return Decision("refuse", "push", TEXT_NEW_LABEL, remove_label=True, why="the head repository got a push after the label, or seconds before it")
    return Decision("run")


# ----------------------------------------------------------------------
# The result: only parsed and checked fields leave the machine


@dataclasses.dataclass
class Summary:
    """What the poller takes from a log. No free text of the log is in it."""

    counts: dict[str, int]
    not_passed: list[str]
    final: str


def known_names(tree: Path) -> set[str]:
    """Return the names of the targets and scenarios of a tree: its folders, with safe characters only."""
    names: set[str] = set()
    for base in (tree / "tests" / "integration" / "targets", tree / "tests" / "scenarios"):
        if base.is_dir() and not base.is_symlink():
            names.update(item.name for item in base.iterdir() if item.is_dir() and not item.is_symlink() and NAME_RE.match(item.name))
    return names


def parse_log(text: str, names: set[str]) -> Summary:
    """Read the report lines of a log. Count each test once. Keep a name only when the tested tree has that folder."""
    counts = {"pass": 0, "fail": 0, "error": 0, "timeout": 0, "skip": 0}
    not_passed: list[str] = []
    seen: set[tuple[str, str]] = set()
    final = ""
    for line in text.splitlines():
        match = RESULT_LINE_RE.match(line)
        if match:
            status, kind, name = match.group(1).lower(), match.group(2), match.group(3)
            if (kind, name) in seen:
                continue
            seen.add((kind, name))
            counts[status] += 1
            if status in ("fail", "error", "timeout") and name in names and name not in not_passed:
                not_passed.append(name)
            continue
        last = FINAL_LINE_RE.match(line)
        if last:
            final = last.group(1).lower()
    return Summary(counts, not_passed, final)


def fit(prefix: str, names: list[str], limit: int = DESCRIPTION_LIMIT) -> str:
    """Return prefix and as many names as fit into the limit, with the number of the rest."""
    for shown in range(len(names), -1, -1):
        rest = len(names) - shown
        text = prefix + ", ".join(names[:shown]) + (f"{' ' if shown else ''}+{rest} more" if rest else "")
        if len(text) <= limit:
            return text
    return prefix[:limit]


def classify(code: int, timed_out: bool, summary: Summary, timeout_minutes: float) -> tuple[str, str]:
    """Return the status state and its description for a finished run."""
    counts = summary.counts
    bad = counts["fail"] + counts["error"] + counts["timeout"]
    total = sum(counts.values())
    if timed_out:
        return "error", f"runner error: the run was stopped after {timeout_minutes:g} minutes"
    if code == 0 and summary.final == "passed" and bad == 0 and counts["pass"] > 0:
        return "success", f"passed: {counts['pass']} passed, {counts['skip']} skipped"
    if bad:
        unnamed = bad - len(summary.not_passed)
        prefix = f"failed: {bad} of {total} did not pass"
        if not summary.not_passed:
            return "failure", prefix
        text = fit(prefix + ": ", summary.not_passed, DESCRIPTION_LIMIT - (len(f" and {unnamed} unnamed") if unnamed else 0))
        return "failure", text + (f" and {unnamed} unnamed" if unnamed else "")
    return "error", f"runner error: the run ended with exit code {max(0, min(code, 999))} and no usable result"


def comment_text(state: str, description: str, sha: str, summary: Summary | None) -> str:
    """Return the comment for a pull request. It holds the same checked fields as the status."""
    lines = [f"Full LXD suite on `{sha}`: **{state}**.", "", description + "."]
    if summary is not None and sum(summary.counts.values()) > 0:
        lines += ["", "Counts: " + ", ".join(f"{name} {value}" for name, value in summary.counts.items()) + "."]
        if summary.not_passed:
            shown = summary.not_passed[:COMMENT_NAMES]
            more = len(summary.not_passed) - len(shown)
            lines += ["", "Did not pass: " + ", ".join(f"`{name}`" for name in shown) + (f" and {more} more" if more else "") + "."]
    lines += ["", "The log stays on the machine of the runner."]
    return "\n".join(lines)


# ----------------------------------------------------------------------
# State


class State:
    """The state file: tested commits, label bindings, refusals. A dry run never writes it."""

    def __init__(self, path: Path, read_only: bool) -> None:
        self.path = path
        self.read_only = read_only
        self.data: dict[str, t.Any] = {"version": 1, "baseline": False, "runs": {}, "labels": {}, "refusals": {}, "pulls": {}}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ConfigError(f"the state file is not readable JSON: {exc}") from exc
            if not isinstance(loaded, dict) or loaded.get("version") != 1:
                raise ConfigError("the state file has an unknown form")
            self.data.update(loaded)

    def save(self) -> None:
        """Write the file in one step, so that a crash leaves the old or the new file."""
        if self.read_only:
            return
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, indent=1, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)


# ----------------------------------------------------------------------
# git and the run


def clean_env() -> dict[str, str]:
    """Return the environment of every child process: no variable of the poller but PATH, HOME and the locale."""
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/"), "LANG": "C.UTF-8"}


class Git:
    """A bare repository in the work folder that holds what the poller fetched. No human works in it."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.dir = cfg.work_dir / "mirror.git"

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
        """Run git on the bare repository, with no prompt and no config of a user."""
        env = clean_env() | {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        proc = subprocess.run(["git", "--git-dir", str(self.dir), *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, check=False)
        if check and proc.returncode != 0:
            raise RunSkip(f"git {args[0]} failed with exit code {proc.returncode}")
        return proc

    def fetch(self, ref: str, local: str) -> str:
        """Fetch one ref of the repository and return its commit."""
        if not self.dir.exists():
            self.dir.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q", "--bare", str(self.dir)], env=clean_env(), stdin=subprocess.DEVNULL, check=True)
        self.git("fetch", "-q", "--no-tags", "--force", self.cfg.clone_url, f"+{ref}:{local}")
        return self.git("rev-parse", "--verify", f"{local}^{{commit}}").stdout.decode().strip()

    def is_ancestor(self, sha: str, of: str) -> bool:
        """Return True when sha is `of` or an ancestor of it."""
        return self.git("merge-base", "--is-ancestor", sha, of, check=False).returncode == 0

    def show(self, sha: str, path: str) -> str:
        """Return the text of one file of a commit."""
        return self.git("show", f"{sha}:{path}").stdout.decode(errors="replace")

    def export(self, sha: str, dest: Path, paths: tuple[str, ...] = ()) -> None:
        """Unpack the files of a commit (or some of its paths) into dest. A link that leaves dest stops the export."""
        data = self.git("archive", "--format=tar", sha, "--", *paths).stdout
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                tar.extractall(dest, filter="data")
        except (tarfile.TarError, OSError) as exc:
            raise RunSkip(f"the tree of {sha} cannot be unpacked: {type(exc).__name__}") from exc


def remove_path(path: Path) -> None:
    """Remove a file, a link or a folder."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def run_argv(cfg: Config, tree: Path) -> list[str]:
    """Return the command of a run. A shell of the run reads the environment file, so the poller never holds its values."""
    script = 'if [ -n "$1" ]; then set -a; . "$1"; set +a; fi; cd "$2" || exit 97; shift 2; exec "$@"'
    return [*cfg.run_prefix, "bash", "-c", script, "pull-runner", cfg.env_file, str(tree), *cfg.command]


def execute(cfg: Config, tree: Path, log_path: Path) -> tuple[int, bool]:
    """Run the suite command in the tree, with the log in a file. Return the exit code and whether the timeout ended it."""
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(  # pylint: disable=consider-using-with
            run_argv(cfg, tree), env=clean_env(), cwd="/", stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            return proc.wait(timeout=cfg.timeout_minutes * 60), False
        except subprocess.TimeoutExpired:
            pass
        # The process can belong to another user (run_prefix). Then only the signal to the prefix command works, and it passes the signal on.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for send in (lambda s=sig: proc.send_signal(s), lambda s=sig: os.killpg(proc.pid, s)):
                try:
                    send()
                except OSError:
                    pass
            try:
                proc.wait(timeout=KILL_GRACE_SECONDS)
                break
            except subprocess.TimeoutExpired:
                continue
        try:
            # Children that outlived the first process of the run.
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        return proc.returncode if proc.returncode is not None else -1, True


def prune_logs(folder: Path, keep: int) -> None:
    """Delete all but the newest logs."""
    logs = sorted((item for item in folder.glob("*.log") if item.is_file()), key=lambda item: item.stat().st_mtime, reverse=True)
    for old in logs[keep:]:
        old.unlink(missing_ok=True)


def galaxy_field(text: str, key: str) -> str:
    """Return a plain top-level value of galaxy.yml."""
    match = re.search(rf"^{key}:[ \t]*[\"']?([A-Za-z0-9_.+-]+)[\"']?[ \t]*(?:#.*)?$", text, re.MULTILINE)
    return match.group(1) if match else ""


# ----------------------------------------------------------------------
# The poll


class Poller:
    """One poll."""

    def __init__(self, cfg: Config, http: t.Any, dry_run: bool = False, token: str = "", say: t.Callable[[str], None] | None = None) -> None:
        self.cfg = cfg
        self.http = http
        self.dry_run = dry_run
        self.say = say or (lambda text: print(text, flush=True))
        self.state = State(cfg.state_dir / "state.json", read_only=dry_run)
        self.gh = GitHub(http, cfg, token, dry_run, self.say)
        self.git = Git(cfg)
        self.logs = cfg.state_dir / "logs"
        self.runs_started = 0
        self.main_fetched = ""

    @property
    def runs(self) -> dict[str, dict]:
        return self.state.data["runs"]

    def poll(self) -> None:
        """Do one poll. ApiError leaves it at any point; the state file is correct at each such point."""
        self.repost()
        main_sha = self.gh.branch_head()
        tags = self.gh.tags()
        pulls = self.gh.labelled_pulls()
        if not self.state.data["baseline"]:
            # The first poll does not test the old releases.
            for name, sha in tags:
                self.say(f"first poll: tag {name} exists already, it gets no run")
                self.runs.setdefault(
                    f"tag:{sha}", {"kind": "tag", "sha": sha, "ref": name, "state": "done", "result": "skipped", "posted": True, "finished": utc_now()}
                )
            self.state.data["baseline"] = True
            self.state.save()
        for name, sha in tags:
            self.consider("tag", sha, name)
        self.consider("main", main_sha, self.cfg.branch)
        for pull in pulls:
            self.consider_pull(pull)
        for name, sha in tags:
            self.galaxy(name, sha)

    # -- runs

    def consider(self, kind: str, sha: str, ref: str, pull: int | None = None) -> None:
        """Run a commit when it has no result for this kind. Apply the crash rule."""
        key = f"{kind}:{sha}"
        rec = self.runs.get(key)
        if rec and rec.get("state") == "done":
            return
        if rec and rec.get("state") == "running":
            # This process holds the lock, so no run is alive: the poll that started it ended before it wrote a result.
            if int(rec.get("attempts", 1)) >= self.cfg.max_attempts:
                self.say(f"{kind} {ref} {sha}: {rec.get('attempts')} runs stopped without a result; it gets the status runner error")
                rec.update(state="done", result="error", description=TEXT_CRASH, posted=False, finished=utc_now())
                self.state.save()
                self.publish(rec)
                return
            self.say(f"{kind} {ref} {sha}: the last run stopped without a result; one more try")
        if self.runs_started >= self.cfg.max_runs:
            self.say(f"{kind} {ref} {sha}: waits for the next poll (max_runs = {self.cfg.max_runs})")
            return
        self.runs_started += 1
        try:
            self.run(kind, sha, ref, pull)
        except RunSkip as exc:
            self.say(f"{kind} {ref} {sha}: no run now, nothing is marked: {exc}")

    def fetch_main(self) -> str:
        """Fetch the main branch once in a poll and return its commit."""
        if not self.main_fetched:
            self.main_fetched = self.git.fetch(f"refs/heads/{self.cfg.branch}", "refs/poller/main")
        return self.main_fetched

    def prepare_tree(self, kind: str, sha: str, ref: str, pull: int | None) -> Path:
        """Make a clean export of exactly this commit in a new folder of the work folder."""
        trusted = self.fetch_main()
        if kind == "main":
            if not self.git.is_ancestor(sha, trusted):
                raise RunSkip("the commit is not on the main branch")
        elif kind == "tag":
            if self.git.fetch(f"refs/tags/{ref}", f"refs/poller/tags/{ref}") != sha:
                raise RunSkip("the tag moved since the API answer")
        else:
            if self.gh.pull_head(int(pull or 0)) != sha or self.git.fetch(f"refs/pull/{pull}/head", f"refs/poller/pull/{pull}") != sha:
                raise RunSkip("the head of the pull request moved")
        folder = self.cfg.work_dir / f"run-{kind}-{sha[:12]}-{os.getpid()}"
        remove_path(folder)
        tree = folder / "tree"
        tree.mkdir(parents=True)
        self.git.export(sha, tree)
        if kind == "pr":
            # The driver code runs on this machine, so it comes from the main branch, never from the pull request.
            for path in self.cfg.trusted_paths:
                remove_path(tree / path)
                self.git.export(trusted, tree, (path,))
        # ci/lxd_remote.py writes the results here. A link of the tested tree must not send them elsewhere.
        results = tree / "ci-results"
        remove_path(results)
        results.mkdir()
        if self.cfg.run_prefix:
            results.chmod(0o1777)
        return tree

    def run(self, kind: str, sha: str, ref: str, pull: int | None) -> None:
        """Test one commit and record the result."""
        if self.dry_run:
            self.say(f"dry run: would test {kind} {ref} at {sha}: clean export, status pending, then: {shlex.join(run_argv(self.cfg, Path('<tree>')))}")
            return
        key = f"{kind}:{sha}"
        attempts = int((self.runs.get(key) or {}).get("attempts", 0)) + 1
        tree = self.prepare_tree(kind, sha, ref, pull)
        try:
            self.gh.post_status(sha, "pending", TEXT_PENDING)
            self.logs.mkdir(parents=True, exist_ok=True)
            log_path = self.logs / f"{kind}-{sha}-{utc_now().replace(':', '')}.log"
            rec: dict[str, t.Any] = {"kind": kind, "sha": sha, "ref": ref, "pull": pull, "state": "running", "attempts": attempts}
            rec.update(started=utc_now(), log=log_path.name)
            self.runs[key] = rec
            self.state.save()
            self.say(f"{kind} {ref} {sha}: run {attempts} starts, log {log_path}")
            code, timed_out = execute(self.cfg, tree, log_path)
            summary = parse_log(log_path.read_text(encoding="utf-8", errors="replace"), known_names(tree))
            result, description = classify(code, timed_out, summary, self.cfg.timeout_minutes)
            rec.update(state="done", result=result, description=description, posted=False, finished=utc_now(), exit_code=code, counts=summary.counts)
            if kind == "pr":
                rec.update(comment=comment_text(result, description, sha, summary), comment_posted=False)
            self.state.save()
            self.say(f"{kind} {ref} {sha}: {result}: {description}")
        finally:
            shutil.rmtree(tree.parent, ignore_errors=True)
            prune_logs(self.logs, self.cfg.keep_logs)
        self.publish(rec)

    def publish(self, rec: dict) -> None:
        """Post the result of a finished run. The record keeps what is still to post, for the next poll."""
        if not rec.get("posted"):
            self.gh.post_status(rec["sha"], rec["result"], rec["description"])
            rec["posted"] = True
            self.state.save()
        if rec.get("comment") and not rec.get("comment_posted"):
            self.gh.post_comment(int(rec["pull"]), rec["comment"])
            rec["comment_posted"] = True
            self.state.save()

    def repost(self) -> None:
        """Post the results that an earlier poll could not post."""
        for rec in list(self.runs.values()):
            if (
                rec.get("state") == "done"
                and rec.get("result") != "skipped"
                and (not rec.get("posted") or (rec.get("comment") and not rec.get("comment_posted")))
            ):
                self.say(f"{rec['kind']} {rec['sha']}: posting the result that an earlier poll could not post")
                self.publish(rec)

    # -- pull requests

    def consider_pull(self, pull: dict) -> None:
        """Apply the pull request rules, then run or refuse."""
        number = int(pull["number"])
        sha = pull["head"]["sha"]
        seen = {"updated_at": pull.get("updated_at"), "sha": sha}
        if self.state.data["pulls"].get(str(number)) == seen:
            return
        timeline = self.gh.timeline(number)
        found = newest_label_event(timeline, self.cfg.label)
        event_id = str(found[1].get("id")) if found else "none"
        bound = (self.state.data["labels"].get(f"{number}:{event_id}") or {}).get("sha")
        pushed_at = None
        if found and bound is None:
            head_repo = ((pull.get("head") or {}).get("repo") or {}).get("full_name")
            pushed_at = self.gh.repo_pushed_at(head_repo) if head_repo else None
        decision = decide_pull(self.cfg, pull, timeline, pushed_at, bound)
        if decision.action == "refuse":
            key = f"{number}:{sha}:{event_id}:{decision.code}"
            if key not in self.state.data["refusals"]:
                self.say(f"pull request {number} at {sha}: no run: {decision.why}")
                self.gh.post_status(sha, "error", decision.text)
                if decision.remove_label:
                    try:
                        self.gh.remove_label(number)
                    except ApiError as exc:
                        self.say(f"pull request {number}: the label could not be removed: {exc}")
                self.state.data["refusals"][key] = {"time": utc_now(), "why": decision.why}
            self.state.data["pulls"][str(number)] = seen
            self.state.save()
            return
        if bound is None:
            self.say(f"pull request {number}: the label event {event_id} covers {sha}")
            self.state.data["labels"][f"{number}:{event_id}"] = {"sha": sha, "time": utc_now()}
            self.state.save()
        self.consider("pr", sha, f"#{number}", number)
        if (self.runs.get(f"pr:{sha}") or {}).get("state") == "done":
            self.state.data["pulls"][str(number)] = seen
            self.state.save()

    # -- Galaxy

    def galaxy(self, tag: str, sha: str) -> None:
        """Publish a release tag that passed, when every check holds and the switch is on."""
        rec = self.runs.get(f"tag:{sha}")
        if not rec or rec.get("kind") != "tag" or rec.get("ref") != tag or rec.get("state") != "done" or rec.get("result") != "success":
            return
        done = rec.setdefault("galaxy", {})
        if done.get("state") in ("published", "on-galaxy", "refused", "failed") or (done.get("state") == "off" and not self.cfg.galaxy_publish):
            return
        main = self.fetch_main()
        tag_sha = self.git.fetch(f"refs/tags/{tag}", f"refs/poller/tags/{tag}")
        text = self.git.show(sha, "galaxy.yml")
        namespace, name, version = (galaxy_field(text, key) for key in ("namespace", "name", "version"))
        base = self.cfg.galaxy_url.rstrip("/")
        url = f"{base}/api/v3/plugin/ansible/content/published/collections/index/{namespace}/{name}/versions/{version}/"
        answer = self.http.request("GET", url, {"Accept": "application/json", "User-Agent": "lxd-pull-runner"}).status if namespace and name and version else 0
        checks = [
            ("the full run of the tag commit passed", True),
            ("the tag still names the tested commit", tag_sha == sha),
            (f"the tag commit is on {self.cfg.branch}", tag_sha == sha and self.git.is_ancestor(sha, main)),
            (f"the tag {tag} is the version in galaxy.yml ({version or 'not found'})", version == tag),
            (f"Galaxy does not have {namespace}.{name} {version} yet (HTTP {answer}, 404 is needed)", answer == 404),
        ]
        for label, ok in checks:
            self.say(f"galaxy {tag}: {'ok      ' if ok else 'NOT MET '} {label}")
        if not all(ok for _label, ok in checks):
            if answer == 200:
                done["state"] = "on-galaxy"
            elif answer == 404:
                done["state"] = "refused"
            self.say(f"galaxy {tag}: no publish")
            self.state.save()
            return
        if not self.cfg.galaxy_publish:
            done["state"] = "off"
            self.state.save()
            self.say(f"galaxy {tag}: every check holds; galaxy_publish is off, so no publish")
            return
        if self.dry_run:
            self.say(f"dry run: would build {namespace}-{name}-{version}.tar.gz from the tag and publish it to {base}")
            return
        key = read_secret(self.cfg.galaxy_key_file, "Galaxy key")
        folder = self.cfg.work_dir / f"galaxy-{tag}-{os.getpid()}"
        remove_path(folder)
        (folder / "tree").mkdir(parents=True)
        (folder / "home").mkdir()
        # An empty config of its own: ansible-galaxy must not read the config of a user. It refuses /dev/null.
        (folder / "ansible.cfg").write_text("[defaults]\n", encoding="utf-8")
        self.logs.mkdir(parents=True, exist_ok=True)
        try:
            self.git.export(sha, folder / "tree")
            env = clean_env() | {"HOME": str(folder / "home"), "ANSIBLE_CONFIG": str(folder / "ansible.cfg")}
            package = folder / f"{namespace}-{name}-{version}.tar.gz"
            with open(self.logs / f"galaxy-{tag}-{utc_now().replace(':', '')}.log", "wb") as log:
                build = [*self.cfg.galaxy_command, "collection", "build", "--output-path", str(folder), str(folder / "tree")]
                code = subprocess.run(build, env=env, cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
                if code == 0 and package.is_file():
                    # The key goes to ansible-galaxy in its environment, never on the command line.
                    env |= {
                        "ANSIBLE_GALAXY_SERVER_LIST": "release",
                        "ANSIBLE_GALAXY_SERVER_RELEASE_URL": base + "/",
                        "ANSIBLE_GALAXY_SERVER_RELEASE_TOKEN": key,
                    }
                    publish = [*self.cfg.galaxy_command, "collection", "publish", "--server", "release", str(package)]
                    code = subprocess.run(publish, env=env, cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
                else:
                    code = code or 1
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        done.update(state="published" if code == 0 else "failed", time=utc_now())
        self.state.save()
        self.say(f"galaxy {tag}: " + ("published" if code == 0 else "the build or the publish FAILED; see the galaxy log. No new try without --forget-galaxy"))


# ----------------------------------------------------------------------
# Command line


def main(argv: list[str] | None = None, http: t.Any = None) -> int:
    """Run one poll under the lock."""
    parser = argparse.ArgumentParser(prog="poller", description="One poll of the pull-based runner of the full LXD suite.")
    parser.add_argument("--config", required=True, help="The config file. See README.md beside this script.")
    parser.add_argument("--dry-run", action="store_true", help="Read only: no write to GitHub, no run, no publish, no change of the state file.")
    parser.add_argument(
        "--forget", metavar="KIND:SHA", help="Drop the record of one run (main, tag or pr and the commit), so that the next poll tests it again."
    )
    parser.add_argument("--forget-galaxy", metavar="TAG_SHA", help="Drop the Galaxy result of the tag commit, so that the next poll checks it again.")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        cfg.work_dir.mkdir(parents=True, exist_ok=True)
        with open(cfg.state_dir / "lock", "a", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Another poll holds the lock (a run can take hours). This start does nothing.", flush=True)
                return EXIT_OK
            if args.forget or args.forget_galaxy:
                state = State(cfg.state_dir / "state.json", read_only=False)
                if args.forget:
                    print("dropped" if state.data["runs"].pop(args.forget, None) else "no such record", flush=True)
                else:
                    rec = state.data["runs"].get(f"tag:{args.forget_galaxy}") or {}
                    print("dropped" if rec.pop("galaxy", None) else "no such record", flush=True)
                state.save()
                return EXIT_OK
            token = ""
            if cfg.token_file:
                token = read_secret(cfg.token_file, "GitHub token")
            elif not args.dry_run:
                raise ConfigError("token_file is not set (only a dry run works without a token)")
            poller = Poller(cfg, http or Http(), dry_run=args.dry_run, token=token)
            try:
                poller.poll()
            except ApiError as exc:
                print(f"The poll stops, the next one goes on: {exc}", flush=True)
                return EXIT_TEMPFAIL
            return EXIT_OK
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr, flush=True)
        return EXIT_CONFIG


if __name__ == "__main__":
    sys.exit(main())
