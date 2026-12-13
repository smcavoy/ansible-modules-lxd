# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compare the interface of each module with the last release, and ask for a Breaking Changes entry for each change.

The interface of a module is its options (from DOCUMENTATION, with the shared options of the doc fragments) and its
return values (from RETURN). The check reads the files as text, so it needs no ansible-core. It needs PyYAML and git.

A finding is a change that can break a task:

- a module that is gone;
- an option, a sub-option or an alias that is gone (an option that has a new name and keeps the old name as an alias
  is not a finding);
- another ``type`` or ``elements`` of an option; an option that is now required; a new option that is required;
  a choice that is gone; another default;
- a return key that is gone, or that has another ``type``.

A new module, a new option that is not required, a new choice and a new return key are not findings. Nor is an
option with choices that goes from ``type: str`` to ``type: list`` with ``elements: str``: Ansible makes one string a
list of one item, and no choice holds a comma, so each value that worked before gives the same result.

Each finding needs a ``breaking_changes`` entry in a fragment of ``changelogs/fragments``, or in a release of
``changelogs/changelog.yaml`` that is newer than the last release tag. The entry matches a finding when

1. the text before the first `` - `` lists the module (``lxd_a - ...`` or ``lxd_a, lxd_b - ...``), and
2. the entry holds the name of the option or of the return key in double backquotes, for example ``auth_group``.
   For a module that is gone, rule 1 is enough.

The check finds changes of the interface only. It does not find a change of behaviour, for example a value that a
module now refuses. A person must find those.

Run it from the root of the collection: ``python3 ci/check_interface.py``. The base is the release tag with the highest
version (``X.Y.Z``), or the tag of ``--base``. With no release tag the check does nothing and passes, or fails with
``--require-base`` (ci/run-fast.sh fetches the tags on GitHub Actions and uses it there, so a checkout without tags
cannot hide a change).
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import re
import subprocess
import sys
import typing as t
from pathlib import Path

import yaml  # type: ignore[import-untyped]

MODULES = "plugins/modules"
FRAGMENTS = "plugins/doc_fragments"
COLLECTION = "smcavoy.lxd"
TAG = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")

Files = t.Mapping[str, str]
Spec = dict[str, t.Any]


@dataclasses.dataclass(frozen=True)
class Finding:
    """One change of the interface of a module. ``name`` is the name that the changelog entry must hold."""

    module: str
    name: str
    text: str


def version_key(tag: str) -> tuple[int, int, int] | None:
    """Return the version of a release tag as numbers, or None for another tag."""
    match = TAG.match(tag)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


# --- Read the files ---------------------------------------------------------------------------------------------------


def git(root: Path, *args: str) -> str:
    """Run git in the collection and return its output."""
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


def last_release_tag(root: Path) -> str | None:
    """Return the release tag with the highest version, or None."""
    try:
        tags = git(root, "tag", "--list").split()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    releases = [tag for tag in tags if version_key(tag)]
    return max(releases, key=lambda tag: version_key(tag) or (0, 0, 0)) if releases else None


def files_of_ref(root: Path, ref: str) -> dict[str, str]:
    """Return the module files and the doc fragment files of a git ref."""
    names = git(root, "ls-tree", "-r", "--name-only", ref, "--", MODULES, FRAGMENTS).split("\n")
    return {name: git(root, "show", f"{ref}:{name}") for name in names if name.endswith(".py")}


def files_of_tree(root: Path) -> dict[str, str]:
    """Return the module files, the doc fragment files and the changelog files of the working tree."""
    found: dict[str, str] = {}
    for folder, pattern in ((MODULES, "*.py"), (FRAGMENTS, "*.py"), ("changelogs/fragments", "*.y*ml"), ("changelogs", "changelog.yaml")):
        for path in sorted((root / folder).glob(pattern)):
            found[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return found


# --- Read the interface -----------------------------------------------------------------------------------------------


def string_constants(source: str) -> dict[str, str]:
    """Return each string that a file assigns to a name, at the top level or in a class (``DOCUMENTATION = '...'``)."""
    found: dict[str, str] = {}
    tree = ast.parse(source)
    bodies = [tree.body] + [node.body for node in tree.body if isinstance(node, ast.ClassDef)]
    for body in bodies:
        for node in body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        found[target.id] = node.value.value
    return found


def fragment_options(files: Files, name: str) -> Spec:
    """Return the options of a doc fragment of this collection, for example ``smcavoy.lxd._attributes.action_group``."""
    if not name.startswith(COLLECTION + "."):
        return {}
    parts = name[len(COLLECTION) + 1 :].split(".")
    source = files.get(f"{FRAGMENTS}/{parts[0]}.py")
    if source is None:
        return {}
    variable = parts[1].upper() if len(parts) > 1 else "DOCUMENTATION"
    doc = yaml.safe_load(string_constants(source).get(variable, "")) or {}
    return dict(doc.get("options") or {})


def module_interface(files: Files, path: str) -> dict[str, Spec]:
    """Return the options and the return values of one module file."""
    constants = string_constants(files[path])
    doc = yaml.safe_load(constants.get("DOCUMENTATION", "")) or {}
    options: Spec = {}
    fragments = doc.get("extends_documentation_fragment") or []
    for fragment in [fragments] if isinstance(fragments, str) else fragments:
        options.update(fragment_options(files, fragment))
    options.update(doc.get("options") or {})
    returns = yaml.safe_load(constants.get("RETURN", "")) or {}
    return {"options": options, "returns": dict(returns)}


def interfaces(files: Files) -> dict[str, dict[str, Spec]]:
    """Return the interface of each module of a set of files, by module name."""
    found = {}
    for path in sorted(files):
        name = Path(path).stem
        if path.startswith(MODULES + "/") and path.endswith(".py") and name != "__init__":
            found[name] = module_interface(files, path)
    return found


# --- Compare ----------------------------------------------------------------------------------------------------------


def as_list(value: t.Any) -> list[t.Any]:
    """Return a value of a doc field as a list. Choices can be a list, or a dictionary of value and description."""
    if value is None:
        return []
    if isinstance(value, dict):
        return list(value)
    return list(value) if isinstance(value, (list, tuple)) else [value]


def str_to_list(old_spec: Spec, new_spec: Spec) -> bool:
    """Return whether an option with choices went from a string to a list of strings, which accepts each old value."""
    choices = as_list(old_spec.get("choices"))
    return (
        old_spec.get("type", "str") == "str"
        and old_spec.get("elements") is None
        and new_spec.get("type") == "list"
        and new_spec.get("elements") == "str"
        and bool(choices)
        and not any("," in str(choice) for choice in choices)
    )


def compare_options(module: str, old: Spec, new: Spec, prefix: str = "") -> list[Finding]:
    """Return the findings for the options of one level, and of the levels below it."""
    findings = []
    by_alias = {alias: name for name, spec in new.items() for alias in as_list((spec or {}).get("aliases"))}
    for name, old_spec in old.items():
        old_spec = old_spec or {}
        label = f"option {prefix}{name}"
        now = name if name in new else by_alias.get(name)
        if now is None:
            findings.append(Finding(module, name, f"{label} is gone"))
            continue
        new_spec = new[now] or {}
        known = {now, *as_list(new_spec.get("aliases"))}
        for alias in as_list(old_spec.get("aliases")):
            if alias not in known:
                findings.append(Finding(module, alias, f"alias {alias} of {label} is gone"))
        for key in ("type", "elements"):
            before, after = old_spec.get(key, "str" if key == "type" else None), new_spec.get(key, "str" if key == "type" else None)
            if before != after and not str_to_list(old_spec, new_spec):
                findings.append(Finding(module, name, f"{label}: {key} was {before}, is {after}"))
        if new_spec.get("required") and not old_spec.get("required"):
            findings.append(Finding(module, name, f"{label} is now required"))
        if old_spec.get("choices") is not None and new_spec.get("choices") is not None:
            gone = [str(choice) for choice in as_list(old_spec["choices"]) if choice not in as_list(new_spec["choices"])]
            if gone:
                findings.append(Finding(module, name, f"{label}: the choices {', '.join(gone)} are gone"))
        elif old_spec.get("choices") is None and new_spec.get("choices") is not None:
            findings.append(Finding(module, name, f"{label} now has a fixed list of choices"))
        if old_spec.get("default") != new_spec.get("default"):
            findings.append(Finding(module, name, f"{label}: the default was {old_spec.get('default')!r}, is {new_spec.get('default')!r}"))
        if old_spec.get("suboptions"):
            findings += compare_options(module, old_spec["suboptions"], new_spec.get("suboptions") or {}, f"{prefix}{name}.")
    for name, new_spec in new.items():
        if name not in old and (new_spec or {}).get("required") and not any(alias in old for alias in as_list(new_spec.get("aliases"))):
            findings.append(Finding(module, name, f"new option {prefix}{name} is required"))
    return findings


def compare_returns(module: str, old: Spec, new: Spec, prefix: str = "") -> list[Finding]:
    """Return the findings for the return keys of one level, and of the levels below it."""
    findings = []
    for name, old_spec in old.items():
        old_spec = old_spec or {}
        label = f"return key {prefix}{name}"
        if name not in new:
            findings.append(Finding(module, name, f"{label} is gone"))
            continue
        new_spec = new[name] or {}
        if old_spec.get("type") != new_spec.get("type"):
            findings.append(Finding(module, name, f"{label}: type was {old_spec.get('type')}, is {new_spec.get('type')}"))
        if old_spec.get("contains"):
            findings += compare_returns(module, old_spec["contains"], new_spec.get("contains") or {}, f"{prefix}{name}.")
    return findings


def compare(old: t.Mapping[str, dict[str, Spec]], new: t.Mapping[str, dict[str, Spec]]) -> list[Finding]:
    """Return the findings between the interfaces of two versions of the collection."""
    findings = []
    for module, before in old.items():
        if module not in new:
            findings.append(Finding(module, "", "the module is gone"))
            continue
        findings += compare_options(module, before["options"], new[module]["options"])
        findings += compare_returns(module, before["returns"], new[module]["returns"])
    return findings


# --- The changelog ----------------------------------------------------------------------------------------------------


def breaking_entries(files: Files, base: str | None) -> list[str]:
    """Return the Breaking Changes entries of the fragments, and of the releases that are newer than the base tag."""
    entries: list[str] = []
    for path, text in files.items():
        if path.startswith("changelogs/fragments/"):
            data = yaml.safe_load(text) or {}
            entries += [str(entry) for entry in data.get("breaking_changes") or []]
        elif path == "changelogs/changelog.yaml":
            data = yaml.safe_load(text) or {}
            floor = version_key(base or "") or (-1, -1, -1)
            for version, release in (data.get("releases") or {}).items():
                if (version_key(str(version)) or (0, 0, 0)) > floor:
                    entries += [str(entry) for entry in ((release or {}).get("changes") or {}).get("breaking_changes") or []]
    return entries


def entry_modules(entry: str) -> list[str]:
    """Return the modules that an entry lists before its first `` - ``."""
    head, separator, _rest = entry.partition(" - ")
    return [name.strip() for name in head.split(",")] if separator else []


def explained(finding: Finding, entries: t.Iterable[str]) -> bool:
    """Tell whether a Breaking Changes entry lists the module of the finding and holds its name in double backquotes."""
    return any(finding.module in entry_modules(entry) and (not finding.name or f"``{finding.name}``" in entry) for entry in entries)


# --- Main -------------------------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Run the check. Return 0 when each finding has its entry."""
    parser = argparse.ArgumentParser(description="Compare the module interfaces with the last release.")
    parser.add_argument("--base", help="The tag or commit to compare with. Default: the release tag with the highest version.")
    parser.add_argument("--require-base", action="store_true", help="Fail when no release tag exists.")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent), help="The root of the collection.")
    args = parser.parse_args(argv)
    root = Path(args.root)

    base = args.base or last_release_tag(root)
    if base is None:
        print("Interface check: no release tag (X.Y.Z) in this checkout, so there is nothing to compare with.")
        if args.require_base:
            print("Interface check: FAILED. Fetch the tags (git fetch --tags).")
            return 1
        print("Interface check: skipped.")
        return 0

    tree = files_of_tree(root)
    findings = compare(interfaces(files_of_ref(root, base)), interfaces(tree))
    entries = breaking_entries(tree, base if version_key(base) else None)
    missing = [finding for finding in findings if not explained(finding, entries)]
    print(f"Interface check against {base}: {len(findings)} changes that can break a task, {len(missing)} with no Breaking Changes entry.")
    for finding in findings:
        state = "NO ENTRY" if finding in missing else "ok"
        print(f"  [{state}] {finding.module}: {finding.text}")
    if missing:
        print(
            "Each change needs a breaking_changes entry in a fragment of changelogs/fragments. The entry starts with the"
            " module name and ' - ', and holds the name of the option or of the return key in double backquotes."
            " The entry shows old name -> new name and says what a task must change (see AGENTS.md)."
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
