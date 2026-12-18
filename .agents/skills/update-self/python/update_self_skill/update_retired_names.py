"""The names an update retires that a script can list: commands and skills.

A workspace's own creations call the template by name: a command a ``pyproject.toml``
installs, a skill a routine runs. When a release drops or renames one, nothing in the
workspace fails until the creation next runs, so the worker's impact analysis searches the
user's creations for each retired name. This module reads the two kinds of name the tree
declares: ``[project.scripts]`` entry points and the directories under ``.agents/skills/``.
Template adoption (``agents_shared.review_template``) asks the same question of a template's
base and the merged tree.
"""

from __future__ import annotations

import subprocess
import tomllib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

SKILLS_DIR = ".agents/skills"
_PYPROJECT_NAME = "pyproject.toml"


@dataclass(frozen=True)
class EntryPoint:
    name: str
    target: str
    pyproject: str


class RemovedEntryPoint(TypedDict):
    name: str
    pyproject: str
    target: str
    same_target: list[str]


# The functional form, because ``from`` is a keyword.
RenamedSkill = TypedDict("RenamedSkill", {"from": str, "to": str})


class UnreadablePyprojectError(Exception):
    pass


def is_pyproject(path: str) -> bool:
    return path.rsplit("/", 1)[-1] == _PYPROJECT_NAME


def entry_points(pyproject: str, text: str) -> list[EntryPoint]:
    """The ``[project.scripts]`` entries of one ``pyproject.toml``."""
    try:
        scripts = tomllib.loads(text).get("project", {}).get("scripts", {})
    except tomllib.TOMLDecodeError as e:
        raise UnreadablePyprojectError(f"{pyproject}: {e}") from e
    return [
        EntryPoint(name=name, target=target, pyproject=pyproject)
        for name, target in scripts.items()
        if isinstance(target, str)
    ]


def removed_entry_points(
    base: Sequence[EntryPoint], target: Sequence[EntryPoint]
) -> list[RemovedEntryPoint]:
    """Every command the base installs that the target installs from no project.

    ``same_target`` lists the commands the target installs that run what the removed one
    ran: a rename that kept the code keeps its target.
    """
    target_names = {entry.name for entry in target}
    removed = sorted(
        (entry for entry in base if entry.name not in target_names),
        key=lambda entry: (entry.name, entry.pyproject),
    )
    return [
        {
            "name": entry.name,
            "pyproject": entry.pyproject,
            "target": entry.target,
            "same_target": sorted(
                {other.name for other in target if other.target == entry.target}
            ),
        }
        for entry in removed
    ]


def skill_of(path: str) -> str | None:
    """The skill whose directory holds ``path``, or ``None`` outside ``.agents/skills/``."""
    prefix = f"{SKILLS_DIR}/"
    if not path.startswith(prefix):
        return None
    name, separator, _ = path[len(prefix) :].partition("/")
    return name if separator else None


def retired_skills(
    base_skills: Sequence[str],
    target_skills: Sequence[str],
    renamed_files: Sequence[tuple[str, str]],
) -> tuple[list[str], list[RenamedSkill]]:
    """The skills the target dropped, and the ones it renamed with their new names.

    ``renamed_files`` holds each file git's own rename detection pairs up, as
    ``(old path, new path)`` (``git diff -M --diff-filter=R``, run by
    :func:`retired_names_between`). Git
    reports a rename per file and never for a directory, so this only goes from the files
    to the skill: a skill is renamed when its directory is gone and most of the files git
    traced went to one directory the base did not have.
    """
    gone = sorted(set(base_skills) - set(target_skills))
    arrived = set(target_skills) - set(base_skills)
    destinations: dict[str, Counter[str]] = {name: Counter() for name in gone}
    for old_path, new_path in renamed_files:
        old_skill, new_skill = skill_of(old_path), skill_of(new_path)
        if old_skill is None or new_skill is None:
            continue
        if old_skill in destinations and new_skill in arrived:
            destinations[old_skill][new_skill] += 1
    removed: list[str] = []
    renamed: list[RenamedSkill] = []
    for name in gone:
        if destinations[name]:
            [(successor, _)] = destinations[name].most_common(1)
            renamed.append({"from": name, "to": successor})
        else:
            removed.append(name)
    return removed, renamed


class RetiredNames(TypedDict):
    removed_entry_points: list[RemovedEntryPoint]
    removed_skills: list[str]
    renamed_skills: list[RenamedSkill]
    unreadable_pyprojects: list[str]


def _git_lines(repo_root: Path, *args: str) -> list[str]:
    completed = subprocess.run(
        ["git", *args], cwd=repo_root, check=True, capture_output=True, text=True
    )
    return [line for line in completed.stdout.splitlines() if line]


def _entry_points_at(repo_root: Path, ref: str) -> tuple[list[EntryPoint], list[str]]:
    """Every entry point the tree at ``ref`` declares, and the manifests that do not parse."""
    found: list[EntryPoint] = []
    unreadable: list[str] = []
    tracked = _git_lines(repo_root, "ls-tree", "-r", "--full-tree", "--name-only", ref)
    for path in filter(is_pyproject, tracked):
        text = subprocess.run(
            ["git", "show", f"{ref}:{path}"],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        try:
            found.extend(entry_points(path, text))
        except UnreadablePyprojectError:
            unreadable.append(path)
    return found, unreadable


def _skills_at(repo_root: Path, ref: str) -> list[str]:
    listed = _git_lines(
        repo_root, "ls-tree", "-d", "--full-tree", "--name-only", ref, f"{SKILLS_DIR}/"
    )
    return [Path(path).name for path in listed]


def retired_names_between(repo_root: Path, base: str, target: str) -> RetiredNames:
    """The commands and skills the tree at ``base`` has that the tree at ``target`` does
    not, with the skills it renamed. Raises ``subprocess.CalledProcessError`` when git
    fails."""
    base_entries, base_unreadable = _entry_points_at(repo_root, base)
    target_entries, target_unreadable = _entry_points_at(repo_root, target)
    # ``-l0`` lifts the rename limit, so a release that moves many skill files at once
    # is still traced; ``top`` anchors the pathspec at the repository root.
    renames = _git_lines(
        repo_root,
        "diff",
        "--name-status",
        "-M",
        "-l0",
        "--diff-filter=R",
        base,
        target,
        "--",
        f":(top){SKILLS_DIR}",
    )
    renamed_files = [
        (old_path, new_path)
        for _, old_path, new_path in (line.split("\t") for line in renames)
    ]
    removed_skills, renamed_skills = retired_skills(
        _skills_at(repo_root, base), _skills_at(repo_root, target), renamed_files
    )
    return {
        "removed_entry_points": removed_entry_points(base_entries, target_entries),
        "removed_skills": removed_skills,
        "renamed_skills": renamed_skills,
        "unreadable_pyprojects": sorted({*base_unreadable, *target_unreadable}),
    }
