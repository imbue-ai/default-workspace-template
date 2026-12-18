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

from update_self_skill.update_retired_names import (
    SKILLS_DIR,
    EntryPoint,
    RemovedEntryPoint,
    RenamedSkill,
    UnreadablePyprojectError,
    entry_points,
    is_pyproject,
    removed_entry_points,
    retired_skills,
)

from agents_shared.skill_checks import SkillTree, shared_references, skill_dirs

MANIFEST_TOML = "template.toml"
_SNAPSHOT_SUBJECT_PREFIX = "template:"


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
    for line in _git(
        repo, "log", "--first-parent", "--format=%H %s", fetched
    ).splitlines():
        sha, _, subject = line.partition(" ")
        if not subject.startswith(_SNAPSHOT_SUBJECT_PREFIX):
            return TemplateBase(sha, "the template's published history")
    return None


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


def _entry_points_at(repo: Path, ref: str) -> tuple[list[EntryPoint], list[str]]:
    found: list[EntryPoint] = []
    unreadable: list[str] = []
    for path in _git(
        repo, "ls-tree", "-r", "--full-tree", "--name-only", ref
    ).splitlines():
        if not is_pyproject(path):
            continue
        try:
            found.extend(entry_points(path, _git(repo, "show", f"{ref}:{path}")))
        except UnreadablePyprojectError:
            unreadable.append(path)
    return found, unreadable


def _skills_at(repo: Path, ref: str) -> list[str]:
    listed = _git(
        repo, "ls-tree", "-d", "--full-tree", "--name-only", ref, f"{SKILLS_DIR}/"
    )
    return [Path(path).name for path in listed.splitlines() if path]


def retired_names(
    repo: Path, base: str, here: str
) -> tuple[list[RemovedEntryPoint], list[str], list[RenamedSkill], list[str]]:
    base_entries, base_unreadable = _entry_points_at(repo, base)
    here_entries, here_unreadable = _entry_points_at(repo, here)
    renames = _git(
        repo, "diff", "--name-status", "-M", "-l0", "--diff-filter=R", base, here,
        "--", f":(top){SKILLS_DIR}",
    ).splitlines()  # fmt: skip
    renamed_files = [
        (old, new) for _, old, new in (line.split("\t") for line in renames if line)
    ]
    removed_skills, renamed_skills = retired_skills(
        _skills_at(repo, base), _skills_at(repo, here), renamed_files
    )
    return (
        removed_entry_points(base_entries, here_entries),
        removed_skills,
        renamed_skills,
        sorted({*base_unreadable, *here_unreadable}),
    )


def search_template(
    repo: Path, base: str, fetched: str, names: Sequence[str]
) -> list[RetiredNameHit]:
    """Each line of the template's own files (what it adds or changes on its base) that
    names one of `names`."""
    own = [
        path
        for path in _git(
            repo, "diff", "--name-only", "--diff-filter=AM", base, fetched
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
    references, listed_by = listed_references(worktree, base.commit, fetched, record)
    lines = [
        f"Template base: {base.commit} (from {base.source})",
        "",
        f"## Shared references the template's skills follow (listed by {listed_by})",
        "",
    ]
    if not references:
        lines.append("None.")
    else:
        status = {
            path: kind
            for kind, path in (
                line.split("\t", 1)
                for line in _git(
                    worktree,
                    "diff",
                    "--name-status",
                    base.commit,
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
            lines.append(
                {
                    "M": f"- {path}: differs here (diff below)",
                    "D": f"- {path}: NOT in this workspace",
                    "A": f"- {path}: not in the template's base; it arrives with the template",
                }.get(kind or "", f"- {path}: the same here")
            )
        changed = [path for path in references if status.get(path) == "M"]
        if changed:
            lines += [
                "",
                "```diff",
                _git(
                    worktree, "diff", "--no-color", base.commit, merged, "--", *changed
                ).rstrip(),
                "```",
            ]
    removed, removed_skills, renamed_skills, unreadable = retired_names(
        repo, base.commit, merged
    )
    lines += ["", "## Names the template's base has that this workspace does not", ""]
    for entry in removed:
        replacement = (
            f"; the same code runs as {', '.join(entry['same_target'])}"
            if entry["same_target"]
            else ""
        )
        lines.append(f"- command `{entry['name']}` ({entry['pyproject']}){replacement}")
    for skill in removed_skills:
        lines.append(f"- skill `{skill}`")
    for renamed in renamed_skills:
        lines.append(f"- skill `{renamed['from']}`, renamed `{renamed['to']}`")
    for pyproject in unreadable:
        lines.append(f"- (could not read {pyproject}; read it by hand)")
    names = [
        *(entry["name"] for entry in removed),
        *removed_skills,
        *(renamed["from"] for renamed in renamed_skills),
    ]
    if not names and not unreadable:
        lines.append("None.")
    hits = search_template(repo, base.commit, fetched, names)
    lines += ["", "## Where the template's own files name them", ""]
    lines.extend(f"- `{hit.name}` at {hit.location}: {hit.text}" for hit in hits)
    if not hits:
        lines.append("Nowhere.")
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
