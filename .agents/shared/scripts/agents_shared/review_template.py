"""Show an adopting agent what an incoming template relies on that this workspace holds differently.

Run by `use-template` and `update-installed-template` after `merge_template.py trial`, from
the repo root:

    uv run --no-sync .agents/shared/scripts/agents_shared/review_template.py \\
        --fetched <sha> [--worktree <trial worktree>]

A template was published on its publisher's template base, and its skills were written
against that base's shared references and commands. This workspace holds its own version
of both. The report has two parts:

- **Shared references.** For each file under `.agents/shared/` the template's skills
  follow, the diff between the template's base and the merged tree in the worktree: what
  the skills will read here that their author did not. Without `--worktree`, the merged
  tree is this checkout's HEAD: for a merge that conflicted and was resolved here.
- **Retired names.** The commands (`[project.scripts]` entry points) and skills the
  template's base has and this workspace does not, the renamed ones with their new names,
  and each line of the template's own files that names one.

The base and the list come from the `[base]` table of the template's `template.toml`. A
template published before that table existed, or in the older format with no
`template.toml`, still gets both: the base is the newest commit under the published
snapshot commits (`template: ...`) on the template's first-parent history, and the list
is found by crawling the template's own skills in the merged tree. The report says which
it used.

Exit codes: 0 = report printed (whatever it found); 1 = git failed; 2 = usage error.
"""

import argparse
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from update_self_skill.update_retired_names import RetiredNames, retired_names_between

from agents_shared.skill_checks import SkillTree, shared_references, skill_dirs
from agents_shared.template_snapshots import base_under_snapshots

MANIFEST_TOML = "template.toml"


class ReviewError(Exception):
    pass


@dataclass(frozen=True)
class TemplateBase:
    commit: str
    source: str


@dataclass(frozen=True)
class RetiredNameHit:
    name: str
    location: str
    text: str


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    if completed.returncode != 0:
        raise ReviewError(f"git {' '.join(args)} failed: {completed.stderr.strip()}")
    return completed.stdout


def _has_object(repo: Path, spec: str) -> bool:
    return (
        subprocess.run(
            ["git", "cat-file", "-e", spec], cwd=repo, capture_output=True
        ).returncode
        == 0
    )


def _has_commit(repo: Path, commit: str) -> bool:
    return _has_object(repo, f"{commit}^{{commit}}")


@dataclass(frozen=True)
class BaseRecord:
    """The `[base]` table of a template's manifest, as far as it holds one."""

    commit: str | None
    shared_references: tuple[str, ...] | None


def read_base_record(repo: Path, fetched: str) -> BaseRecord:
    shown = subprocess.run(
        ["git", "show", f"{fetched}:{MANIFEST_TOML}"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    try:
        record = (
            tomllib.loads(shown.stdout).get("base") if shown.returncode == 0 else None
        )
    except tomllib.TOMLDecodeError as e:
        print(
            f"review_template: warning: the template's {MANIFEST_TOML} does not parse "
            f"({e}); reviewing it as a template with no [base] record",
            file=sys.stderr,
        )
        record = None
    if not isinstance(record, dict):
        return BaseRecord(None, None)
    commit = record.get("commit")
    references = record.get("shared_references")
    return BaseRecord(
        commit if isinstance(commit, str) else None,
        tuple(str(path) for path in references)
        if isinstance(references, list)
        else None,
    )


def find_base(repo: Path, fetched: str, record: BaseRecord) -> TemplateBase | None:
    """The template's base: as its manifest records it, else from its published history."""
    if record.commit is not None and _has_commit(repo, record.commit):
        return TemplateBase(record.commit, "the template's manifest")
    base = base_under_snapshots(
        _git(repo, "log", "--first-parent", "--format=%H %s", fetched)
    )
    return (
        None if base is None else TemplateBase(base, "the template's published history")
    )


def template_skill_dirs(worktree: Path, base: str, fetched: str) -> list[Path]:
    """The skills the template itself brings or changes, as they stand in the merged tree."""
    changed = _git(worktree, "diff", "--name-only", base, fetched).splitlines()
    found = []
    for skill_dir in skill_dirs(worktree):
        paths = {
            skill_dir.relative_to(worktree).as_posix(),
            skill_dir.resolve().relative_to(worktree.resolve()).as_posix(),
        }
        if any(
            path == own or path.startswith(f"{own}/")
            for path in changed
            for own in paths
        ):
            found.append(skill_dir)
    return found


def listed_references(
    worktree: Path, base: str, fetched: str, record: BaseRecord
) -> tuple[list[str], str]:
    if record.shared_references is not None:
        return list(record.shared_references), "the template's manifest"
    tree = SkillTree(worktree)
    found: set[str] = set()
    for skill_dir in template_skill_dirs(worktree, base, fetched):
        references = shared_references(skill_dir, tree)
        found.update(path for path in references.reached if path.endswith(".md"))
        found.update(references.missing)
    return sorted(found), "a crawl of the template's skills"


def retired_names(repo: Path, base: str, here: str) -> RetiredNames:
    try:
        return retired_names_between(repo, base, here)
    except subprocess.CalledProcessError as e:
        raise ReviewError(f"{' '.join(e.cmd)} failed: {e.stderr.strip()}") from e


def search_template(
    repo: Path, base: str, fetched: str, names: Sequence[str]
) -> list[RetiredNameHit]:
    """Each line of the template's own files (what it adds or changes on its base) that
    names one of `names`."""
    own = [
        path
        for path in _git(
            repo,
            "diff",
            "--name-only",
            "--no-renames",
            "--diff-filter=AM",
            base,
            fetched,
        ).splitlines()
        if path
    ]
    if not names or not own:
        return []
    patterns = [arg for name in names for arg in ("-e", name)]
    grep = subprocess.run(
        ["git", "grep", "-n", "-I", "-F", *patterns, fetched, "--", *own],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if grep.returncode not in (0, 1):
        raise ReviewError(f"git grep failed: {grep.stderr.strip()}")
    hits = []
    for line in grep.stdout.splitlines():
        _, _, rest = line.partition(":")
        path, _, after = rest.partition(":")
        number, _, text = after.partition(":")
        location = f"{path}:{number}"
        hits.extend(
            RetiredNameHit(name, location, text.strip())
            for name in names
            if name in text
        )
    return hits


def _shared_references_section(
    worktree: Path, fetched: str, base: str, merged: str, record: BaseRecord
) -> list[str]:
    """Each shared reference the template's skills follow, as it stands here against the
    template's base, then the diff of the ones that differ."""
    references, listed_by = listed_references(worktree, base, fetched, record)
    lines = [
        f"## Shared references the template's skills follow (listed by {listed_by})",
        "",
    ]
    if not references:
        return [*lines, "None."]
    status = {
        path: kind
        for kind, path in (
            line.split("\t", 1)
            for line in _git(
                worktree,
                "diff",
                "--name-status",
                "--no-renames",
                base,
                merged,
                "--",
                *references,
            ).splitlines()
            if line
        )
    }
    for path in references:
        kind = status.get(path)
        if kind is None and not _has_object(worktree, f"{merged}:{path}"):
            lines.append(
                f"- {path}: in neither the template's base nor this workspace; the "
                "template's skills name a file that exists nowhere"
            )
            continue
        if kind is None:
            lines.append(f"- {path}: the same here")
        elif kind == "D":
            lines.append(f"- {path}: NOT in this workspace")
        elif kind == "A":
            lines.append(
                f"- {path}: not in the template's base; it arrives with the template"
            )
        else:
            lines.append(f"- {path}: differs here (diff below)")
    # Anything but an addition or a removal differs: a changed text (M), and a file that
    # is a link on one side and a regular file on the other (T).
    changed = [path for path in references if status.get(path) not in (None, "A", "D")]
    if changed:
        lines += [
            "",
            "```diff",
            _git(worktree, "diff", "--no-color", base, merged, "--", *changed).rstrip(),
            "```",
        ]
    return lines


def _retired_names_section(
    repo: Path, fetched: str, base: str, merged: str
) -> list[str]:
    """The commands and skills the template's base has that the merged tree does not,
    then the lines of the template's own files that name one."""
    retired = retired_names(repo, base, merged)
    lines = ["## Names the template's base has that this workspace does not", ""]
    for entry in retired["removed_entry_points"]:
        replacement = (
            f"; the same code runs as {', '.join(entry['same_target'])}"
            if entry["same_target"]
            else ""
        )
        lines.append(f"- command `{entry['name']}` ({entry['pyproject']}){replacement}")
    lines.extend(f"- skill `{skill}`" for skill in retired["removed_skills"])
    lines.extend(
        f"- skill `{renamed['from']}`, renamed `{renamed['to']}`"
        for renamed in retired["renamed_skills"]
    )
    lines.extend(
        f"- (could not read {pyproject}; read it by hand)"
        for pyproject in retired["unreadable_pyprojects"]
    )
    names = [
        *(entry["name"] for entry in retired["removed_entry_points"]),
        *retired["removed_skills"],
        *(renamed["from"] for renamed in retired["renamed_skills"]),
    ]
    if not names and not retired["unreadable_pyprojects"]:
        lines.append("None.")
    hits = search_template(repo, base, fetched, names)
    lines += ["", "## Where the template's own files name them", ""]
    lines.extend(f"- `{hit.name}` at {hit.location}: {hit.text}" for hit in hits)
    if not hits:
        lines.append("Nowhere.")
    return lines


def render_report(
    repo: Path,
    worktree: Path,
    fetched: str,
    base: TemplateBase | None,
    record: BaseRecord,
) -> str:
    if base is None:
        return (
            "Template base: none found (the template's history is published snapshots all "
            "the way down), so nothing could be compared. Read the template's own skills for "
            "the shared references and commands they rely on.\n"
        )
    merged = _git(worktree, "rev-parse", "HEAD").strip()
    lines = [
        f"Template base: {base.commit} (from {base.source})",
        "",
        *_shared_references_section(worktree, fetched, base.commit, merged, record),
        "",
        *_retired_names_section(repo, fetched, base.commit, merged),
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show what an incoming template relies on that this workspace holds differently."
    )
    parser.add_argument("--fetched", required=True, help="The fetched template commit")
    parser.add_argument(
        "--worktree",
        type=Path,
        help="The trial worktree merge_template.py made (default: this checkout, once a "
        "conflicted merge is resolved and committed here)",
    )
    args = parser.parse_args(argv)
    try:
        repo = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip()).resolve()
        fetched = _git(
            repo, "rev-parse", "--verify", f"{args.fetched}^{{commit}}"
        ).strip()
        record = read_base_record(repo, fetched)
        base = find_base(repo, fetched, record)
        worktree = args.worktree.resolve() if args.worktree else repo
        sys.stdout.write(render_report(repo, worktree, fetched, base, record))
    except ReviewError as e:
        print(f"review_template: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
