# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""The interface check of ci/check_interface.py: what is a finding, and which changelog entry explains it.

The tests load the script as a module and give it file texts. No git and no ansible-core are needed.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import typing as t
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "ci" / "check_interface.py"


def load() -> t.Any:
    """Return the script as a new module."""
    loader = importlib.machinery.SourceFileLoader("check_interface", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses looks the module up by name.
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


ci = load()

FRAGMENT = '''
class ModuleDocFragment:
    DOCUMENTATION = r"""
options:
  url:
    type: str
"""
    EXTRA = r"""
options:
  project:
    type: str
    default: default
"""
'''


def module(options: str, returns: str = "{}", fragments: str = "") -> str:
    """Return the text of a module file with these options and return values."""
    extends = f"extends_documentation_fragment:\n{fragments}" if fragments else ""
    return f'DOCUMENTATION = r"""\nmodule: m\n{extends}\noptions:\n{options}\n"""\nRETURN = r"""\n{returns}\n"""\n'


def findings(old: str, new: str, extra_old: dict[str, str] | None = None, extra_new: dict[str, str] | None = None) -> list[str]:
    """Return the texts of the findings between two versions of the module lxd_m."""
    before = {"plugins/modules/lxd_m.py": old, **(extra_old or {})}
    after = {"plugins/modules/lxd_m.py": new, **(extra_new or {})}
    return [finding.text for finding in ci.compare(ci.interfaces(before), ci.interfaces(after))]


BASE = module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices: [a, b]\n    default: a\n")


def test_same_interface_has_no_finding() -> None:
    assert findings(BASE, BASE) == []


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        pytest.param(module("  name:\n    type: str\n    required: true\n"), ["option mode is gone"], id="option-gone"),
        pytest.param(
            module("  name:\n    type: int\n    required: true\n  mode:\n    type: str\n    choices: [a, b]\n    default: a\n"),
            ["option name: type was str, is int"],
            id="type",
        ),
        pytest.param(
            module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices: [a, b]\n    default: a\n    required: true\n"),
            ["option mode is now required"],
            id="now-required",
        ),
        pytest.param(
            module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices: [a]\n    default: a\n"),
            ["option mode: the choices b are gone"],
            id="choice-gone",
        ),
        pytest.param(
            module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices: [a, b]\n    default: b\n"),
            ["option mode: the default was 'a', is 'b'"],
            id="default",
        ),
        pytest.param(
            module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices: [a, b]\n    default: a\n  must:\n    required: true\n"),
            ["new option must is required"],
            id="new-required-option",
        ),
    ],
)
def test_option_change_is_a_finding(new: str, expected: list[str]) -> None:
    assert findings(BASE, new) == expected


@pytest.mark.parametrize(
    "new",
    [
        pytest.param(module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices: [a, b, c]\n    default: a\n"), id="new-choice"),
        pytest.param(
            module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices: [a, b]\n    default: a\n  more:\n    type: str\n"),
            id="new-option",
        ),
        pytest.param(
            module("  name:\n    type: str\n    required: true\n  mode:\n    type: str\n    choices:\n      a: One.\n      b: Two.\n    default: a\n"),
            id="choices-with-descriptions",
        ),
        pytest.param(module("  name:\n    required: true\n  mode:\n    type: str\n    choices: [a, b]\n    default: a\n"), id="type-str-is-the-default"),
        pytest.param(module("  name:\n    type: str\n  mode:\n    type: str\n    choices: [a, b]\n    default: a\n"), id="no-longer-required"),
    ],
)
def test_addition_is_no_finding(new: str) -> None:
    assert findings(BASE, new) == []


def test_a_string_with_choices_that_becomes_a_list_of_strings_is_no_finding() -> None:
    """Ansible makes one string a list of one item, so a task that gives one choice works as before."""
    new = module("  name:\n    type: str\n    required: true\n  mode:\n    type: list\n    elements: str\n    choices: [a, b]\n    default: a\n")
    assert findings(BASE, new) == []


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(
            "  mode:\n    type: str\n",
            "  mode:\n    type: list\n    elements: str\n",
            ["option mode: type was str, is list", "option mode: elements was None, is str"],
            id="free-text-splits-at-commas",
        ),
        pytest.param(
            "  mode:\n    type: str\n    choices: [a, b]\n",
            "  mode:\n    type: list\n    elements: int\n    choices: [a, b]\n",
            ["option mode: type was str, is list", "option mode: elements was None, is int"],
            id="list-of-another-type",
        ),
        pytest.param(
            "  mode:\n    type: str\n    choices: [a, b]\n",
            "  mode:\n    type: list\n    elements: str\n    choices: [a]\n",
            ["option mode: the choices b are gone"],
            id="list-still-checks-choices",
        ),
        pytest.param(
            "  mode:\n    type: list\n    elements: str\n    choices: [a, b]\n",
            "  mode:\n    type: str\n    choices: [a, b]\n",
            ["option mode: type was list, is str", "option mode: elements was str, is None"],
            id="list-to-string",
        ),
    ],
)
def test_string_to_list_is_a_finding_unless_each_old_value_works(old: str, new: str, expected: list[str]) -> None:
    assert findings(module(old), module(new)) == expected


def test_new_name_with_the_old_name_as_alias_is_no_finding() -> None:
    new = module("  name:\n    type: str\n    required: true\n  kind:\n    type: str\n    choices: [a, b]\n    default: a\n    aliases: [mode]\n")
    assert findings(BASE, new) == []


def test_new_name_with_alias_still_compares_the_type() -> None:
    new = module("  name:\n    type: str\n    required: true\n  kind:\n    type: int\n    default: a\n    aliases: [mode]\n")
    assert findings(BASE, new) == ["option mode: type was str, is int"]


def test_alias_that_is_gone_is_a_finding() -> None:
    old = module("  name:\n    type: str\n    aliases: [title]\n")
    assert findings(old, module("  name:\n    type: str\n")) == ["alias title of option name is gone"]
    assert findings(old, module("  title:\n    type: str\n    aliases: [name]\n")) == []


def test_suboptions_and_elements() -> None:
    old = module(
        "  items:\n    type: list\n    elements: dict\n    suboptions:\n      url:\n        type: str\n        required: true\n      kind:\n        type: str\n"
    )
    new = module("  items:\n    type: list\n    elements: str\n    suboptions:\n      url:\n        type: str\n")
    assert findings(old, new) == ["option items: elements was dict, is str", "option items.kind is gone"]


def test_option_of_a_doc_fragment() -> None:
    fragments = "  - smcavoy.lxd._conn\n  - smcavoy.lxd._conn.extra\n  - other.collection.thing\n"
    text = module("  name:\n    type: str\n", fragments=fragments)
    old = {"plugins/doc_fragments/_conn.py": FRAGMENT}
    new = {"plugins/doc_fragments/_conn.py": FRAGMENT.replace("default: default", "default: other").replace("  url:\n    type: str\n", "")}
    assert findings(text, text, old, old) == []
    assert findings(text, text, old, new) == ["option url is gone", "option project: the default was 'default', is 'other'"]


def test_return_keys() -> None:
    old = module("  name:\n    type: str\n", "group:\n  type: dict\n  contains:\n    name:\n      type: str\n    size:\n      type: int\ncount:\n  type: int\n")
    new = module("  name:\n    type: str\n", "group:\n  type: dict\n  contains:\n    name:\n      type: list\nextra:\n  type: str\n")
    assert findings(old, new) == ["return key group.name: type was str, is list", "return key group.size is gone", "return key count is gone"]


def test_module_that_is_gone_and_new_module() -> None:
    old = {"plugins/modules/lxd_a.py": BASE, "plugins/modules/lxd_b.py": BASE}
    new = {"plugins/modules/lxd_b.py": BASE, "plugins/modules/lxd_c.py": BASE, "plugins/modules/__init__.py": ""}
    result = ci.compare(ci.interfaces(old), ci.interfaces(new))
    assert [(finding.module, finding.name, finding.text) for finding in result] == [("lxd_a", "", "the module is gone")]


def test_entry_must_list_the_module_and_hold_the_name() -> None:
    finding = ci.Finding("lxd_m", "auth_group", "return key auth_group is gone")
    assert ci.explained(finding, ["lxd_m - return key ``auth_group`` -> ``group``."])
    assert ci.explained(finding, ["lxd_a, lxd_m - return key ``auth_group`` -> ``group``."])
    assert not ci.explained(finding, ["lxd_a - return key ``auth_group`` -> ``group``."])
    assert not ci.explained(finding, ["lxd_m - a return key has a new name."])
    assert not ci.explained(finding, ["lxd_m - return key auth_group has a new name."])
    assert not ci.explained(finding, ["The module lxd_m lost ``auth_group``."])
    assert not ci.explained(finding, [])
    assert ci.explained(ci.Finding("lxd_m", "", "the module is gone"), ["lxd_m - the module is gone. Use lxd_n."])


def test_entries_come_from_fragments_and_from_releases_after_the_base() -> None:
    files = {
        "changelogs/fragments/a.yml": "---\nbreaking_changes:\n  - lxd_m - from a fragment.\nbugfixes:\n  - lxd_m - a fix.\n",
        "changelogs/fragments/b.yml": "---\nbugfixes:\n  - lxd_m - another fix.\n",
        "changelogs/changelog.yaml": (
            "releases:\n"
            "  0.2.0:\n    changes:\n      breaking_changes:\n        - lxd_m - of the base release.\n"
            "  0.3.0:\n    changes:\n      breaking_changes:\n        - lxd_m - of the new release.\n"
            "  0.10.0:\n    changes:\n      bugfixes:\n        - lxd_m - a fix.\n"
        ),
        "plugins/modules/lxd_m.py": BASE,
    }
    assert ci.breaking_entries(files, "0.2.0") == ["lxd_m - from a fragment.", "lxd_m - of the new release."]
    assert ci.breaking_entries(files, None) == ["lxd_m - from a fragment.", "lxd_m - of the base release.", "lxd_m - of the new release."]


def test_release_tags() -> None:
    assert ci.version_key("0.10.1") == (0, 10, 1)
    assert ci.version_key("v1.0.0") is None
    assert ci.version_key("1.0.0-rc1") is None
    assert max(["0.9.0", "0.10.0", "0.2.0"], key=ci.version_key) == "0.10.0"


def test_no_release_tag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "plugins" / "modules").mkdir(parents=True)
    assert ci.main(["--root", str(tmp_path)]) == 0
    assert "skipped" in capsys.readouterr().out
    assert ci.main(["--root", str(tmp_path), "--require-base"]) == 1
    assert "FAILED" in capsys.readouterr().out
