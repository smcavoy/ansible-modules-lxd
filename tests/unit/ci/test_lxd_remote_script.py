# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""The shell script that ci/lxd_remote.py runs in the runner: each test name and option stays one quoted argument."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import shlex
import subprocess
import sys
import typing as t
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "ci" / "lxd_remote.py"


def load() -> t.Any:
    """Return the script as a new module."""
    loader = importlib.machinery.SourceFileLoader("lxd_remote", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


ci = load()


def run_args(script: str) -> list[str]:
    """Return the words of the lxdtest run command in the script."""
    command = script.split("set +e; ", 1)[1].rsplit("; rc=$?", 1)[0]
    return shlex.split(command)


def test_names_with_shell_characters_stay_single_arguments(tmp_path: Path) -> None:
    names = ["lxd_network", "x; touch PWNED", "$(touch PWNED2)", "a b"]
    script = ci.suite_script("/srv/lxdtest/ci/abc", ["--slots", "4"], names)
    assert run_args(script)[-4:] == names
    # The script runs no injected command: bash parses it, and the lxdtest step is replaced by echo.
    probe = script.replace("python3 tests/lxd/lxdtest", "echo")
    probe = probe.replace("/srv/lxdtest/ci/abc", str(tmp_path))
    (tmp_path / "results").mkdir()
    subprocess.run(["tar", "czf", str(tmp_path / "collection.tgz"), "-C", str(tmp_path), "results"], check=True)
    subprocess.run(["bash", "-c", probe], cwd=tmp_path, check=True, capture_output=True)
    assert not list(tmp_path.rglob("PWNED*"))


def test_options_keep_their_order() -> None:
    script = ci.suite_script("/b", ["--slots", "4", "--image", "lxdtest/sandbox-x", "--targets-only"], [])
    assert run_args(script) == [
        "python3",
        "tests/lxd/lxdtest",
        "run",
        "--collection",
        "/b/src",
        "--slots",
        "4",
        "--image",
        "lxdtest/sandbox-x",
        "--targets-only",
    ]
