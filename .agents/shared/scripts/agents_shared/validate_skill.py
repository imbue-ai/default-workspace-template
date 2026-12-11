"""Validate a skill directory against the agentskills.io spec.

Static structural checks (in order, short-circuit on first failure per check):

- Directory exists.
- `SKILL.md` exists.
- SKILL.md has valid YAML frontmatter (delimited by `---` lines).
- Frontmatter has `name` matching the directory basename.
- Frontmatter has `description`, 1-1024 characters.
- If the skill has Python (entry files in `scripts/`, or a `python/` dir --
  optional even for crystallized skills: a skill may be pure SKILL.md prose, and
  a `scripts/` dir of shell scripts needs nothing), it is either:
  - a bare skill: one standard-library-only script, `scripts/<name_with_underscores>.py`
    (plus, optionally, its test `scripts/<name_with_underscores>_test.py`), with no
    PEP 723 header and no `python/` dir; or
  - a packaged skill: `python/pyproject.toml` exists and names the project
    `<name>-skill` and its one package `<name_with_underscores>_skill` (a directory
    beside it with an `__init__.py`).
- The frontmatter's exemption, if it carries one, names known checks and a known reason.
- The six checks of ``skill_checks`` (size, reachability, depth, paths, contents, boundary)
  pass, apart from the ones the exemption names. An exemption naming a check the skill passes
  is stale, and fails. ``--no-exemptions`` refuses any exemption: the mode for a new skill. ``--edited``
  refuses a ``predates-checks`` exemption and honours an ``awaiting-restructure`` one: the mode
  for a skill that was edited, whose own exemption goes with the edit while a built-in's waits
  for the release that restructures it.

Runnability checks (only when the static checks pass and the skill has Python):

- A bare skill's script: `python3 -S -s <script> --help` exits 0, run with no
  site-packages, the way the system `python3` runs it.
- A packaged skill: `uv lock --check` passes (the workspace lock includes the
  skill's dependencies, so `uv sync --all-packages` installs them), and
  `uv run --no-sync <entry> --help` exits 0 for every entry file -- each module of
  the package with a top-level `if __name__ == "__main__":` block, and any stub at
  the top of `scripts/` -- so a broken import or a missing dependency is caught here rather
  than only at scenario time. A package with a module run by its path holds no
  module named like a standard-library one, which that run would import instead.

`--help` is a shallow import check: it exercises the top-level imports and argparse
wiring, not imports done lazily inside subcommand bodies -- those are left to
scenario testing.

Exits 0 and prints `ok` when valid; exits 1 with a human-readable error to
stderr otherwise.

``--stamp`` takes no skill: it recomputes the exemption of every skill in the repository that
``.agents/third-party-skills.toml`` does not list, adding one where a skill fails a check and
removing one that has gone stale, and prints a line per skill it changed. A skill it newly
exempts gets the reason ``predates-checks``; an exemption a skill already carries keeps its
reason. It is for the flows
that bring existing skills under the checks (an update, a migration, adopting a template).
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from agents_shared.skill_checks import (
    Check,
    SkillTree,
    check_failures,
    describe_failures,
    is_test_file,
    skill_dirs,
)
from agents_shared.skill_exemptions import (
    EXEMPT_CHECKS_KEY,
    EXEMPT_REASON_KEY,
    Exemption,
    ExemptionAllowance,
    ExemptionReason,
    read_exemption,
    with_exemption,
)

_MIN_DESC_LEN = 1
_MAX_DESC_LEN = 1024
_MIN_NAME_LEN = 1
_MAX_NAME_LEN = 64
NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# Generous enough to cover a cold `uv lock --check` (resolving git sources);
# warm-cache runs are near-instant.
_UV_TIMEOUT_SECONDS = 180

# A callable that runs one command in a directory and reports the completed
# process. Injectable so tests can exercise the result-handling without a real
# `uv` run.
CommandRunner = Callable[[Sequence[str], Path], "subprocess.CompletedProcess[str]"]


def _split_frontmatter(text: str) -> tuple[dict[str, Any], list[str]]:
    """Parse leading ``---`` YAML frontmatter; return (fm_dict, body_lines).

    Raises ``ValueError`` if the frontmatter is missing, malformed, or not a
    mapping.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md must start with `---` frontmatter delimiter")
    try:
        end_idx = lines.index("---", 1)
    except ValueError as exc:
        raise ValueError("SKILL.md frontmatter is not terminated with `---`") from exc
    fm_text = "\n".join(lines[1:end_idx])
    try:
        parsed = yaml.safe_load(fm_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"SKILL.md frontmatter is not valid YAML: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("SKILL.md frontmatter must be a YAML mapping")
    body_lines = lines[end_idx + 1 :]
    return parsed, body_lines


# Beside ``skills/`` in ``.agents``: the skills installed or copied in from elsewhere, by name,
# each with where it came from. The workspace keeps them as they came, so its checks leave
# them out.
THIRD_PARTY_SKILLS_FILE_NAME = "third-party-skills.toml"


# An app installed from someone else's repository carries its own skills, linked into ``skills/``; its record,
# under the repo root, says where it came from. Read here with the standard library alone, like everything else in
# this file.
_APP_RECORDS_DIRECTORY = Path("system/config/apps")
_APPS_DIRECTORY = Path("system/apps")
_APP_SKILLS_DIRNAME = "skills"
_INSTALLED_ORIGIN = "installed"


def _installed_app_skills(repo_root: Path) -> dict[str, str]:
    """The skills carried by the apps this workspace installed from elsewhere, mapped to where each app came from."""
    skills: dict[str, str] = {}
    for record_path in sorted((repo_root / _APP_RECORDS_DIRECTORY).glob("*.toml")):
        record = tomllib.loads(record_path.read_text(encoding="utf-8"))
        if record.get("origin") != _INSTALLED_ORIGIN:
            continue
        source = record.get("upstream_url") or f"the installed app {record.get('name')}"
        skills_dir = (
            repo_root
            / _APPS_DIRECTORY
            / str(record.get("package"))
            / _APP_SKILLS_DIRNAME
        )
        if skills_dir.is_dir():
            skills.update(
                {
                    path.name: str(source)
                    for path in sorted(skills_dir.iterdir())
                    if (path / "SKILL.md").is_file()
                }
            )
    return skills


def third_party_skills(agents_dir: Path) -> dict[str, str]:
    """The skills the workspace keeps as they came, mapped to where each came from: the ones
    ``.agents/third-party-skills.toml`` lists, and the ones an installed app carries."""
    installed = _installed_app_skills(agents_dir.parent)
    listing = agents_dir / THIRD_PARTY_SKILLS_FILE_NAME
    if not listing.is_file():
        return installed
    skills = tomllib.loads(listing.read_text(encoding="utf-8")).get("skills", {})
    if not isinstance(skills, dict) or not all(
        isinstance(source, str) and source for source in skills.values()
    ):
        raise ValueError(
            f"{listing}: [skills] must map each skill's name to where it came from, a "
            'non-empty string (pdf = "https://github.com/anthropics/skills")'
        )
    return {**installed, **skills}


def _agents_dir_of(skill_dir: Path) -> Path:
    """The ``.agents`` directory a skill belongs to, whether it is named by its entry under ``skills/`` or by the
    directory inside an app that the entry links to."""
    apps_parts = _APPS_DIRECTORY.parts
    if (
        skill_dir.parent.name == _APP_SKILLS_DIRNAME
        and len(skill_dir.parents) > 2
        and skill_dir.parents[2].parts[-len(apps_parts) :] == apps_parts
    ):
        return skill_dir.parents[4] / ".agents"
    return skill_dir.parent.parent


def is_third_party_skill(skill_dir: Path) -> bool:
    """Whether the workspace keeps the skill as it came, so the checks leave it out."""
    return skill_dir.name in third_party_skills(_agents_dir_of(skill_dir))


def package_name(skill_name: str) -> str:
    return skill_name.replace("-", "_") + "_skill"


def _is_main_guard(test: ast.expr) -> bool:
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def is_entry_module(path: Path) -> bool:
    """Whether ``path`` is run as a script: it has a top-level ``if __name__ == "__main__":``."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return any(
        isinstance(node, ast.If) and _is_main_guard(node.test) for node in tree.body
    )


def package_entry_modules(project_dir: Path) -> list[Path]:
    """The modules of a uv project's packages that run as scripts, tests excluded."""
    return sorted(
        module
        for init in project_dir.glob("*/__init__.py")
        for module in init.parent.glob("*.py")
        if not is_test_file(module) and is_entry_module(module)
    )


def _script_stubs(skill_dir: Path) -> list[Path]:
    """Every ``.py`` at the top of ``scripts/`` except tests: stubs for a path called from outside."""
    scripts_dir = skill_dir / "scripts"
    if not scripts_dir.is_dir():
        return []
    return sorted(path for path in scripts_dir.glob("*.py") if not is_test_file(path))


def stdlib_shadowing_modules(package_dir: Path) -> list[str]:
    """The package's modules named like a standard-library module.

    A module run by its own path has its package's directory first on ``sys.path``,
    so such a sibling would be imported in place of the standard-library module.
    """
    return sorted(
        module.stem
        for module in package_dir.glob("*.py")
        if module.stem in sys.stdlib_module_names
    )


def _entry_files(skill_dir: Path) -> list[Path]:
    """The entry points: the package's modules that run as scripts, then the stubs."""
    project_dir = skill_dir / "python"
    modules = package_entry_modules(project_dir) if project_dir.is_dir() else []
    return [*modules, *_script_stubs(skill_dir)]


def bare_skill_module(skill_dir: Path) -> Path | None:
    """The script of a bare skill: one ``scripts/<name_with_underscores>.py``, no ``python/``.

    Its own test, ``scripts/<name_with_underscores>_test.py``, may sit beside it; any other
    ``.py`` there makes the skill a packaged one.
    """
    scripts_dir = skill_dir / "scripts"
    if (skill_dir / "python").exists() or not scripts_dir.is_dir():
        return None
    module_name = skill_dir.name.replace("-", "_")
    python_files = {path.name for path in scripts_dir.glob("*.py")}
    if f"{module_name}.py" not in python_files or not python_files <= {
        f"{module_name}.py",
        f"{module_name}_test.py",
    }:
        return None
    return scripts_dir / f"{module_name}.py"


def _imported_top_level_names(source: str, filename: str) -> set[str]:
    """Every module a source imports, at any depth, by its top-level name.

    A relative import has no package to resolve against in a bare script, so it is
    reported as ``.``.
    """
    names: set[str] = set()
    for node in ast.walk(ast.parse(source, filename=filename)):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add("." if node.level else (node.module or "").split(".")[0])
    return names


def _validate_bare_skill(module: Path) -> str | None:
    """A bare script imports only the standard library and carries no PEP 723 header."""
    if module.stem in sys.stdlib_module_names:
        return (
            f"{module} would shadow the standard-library module {module.stem!r} when it "
            "runs by its own path; rename the skill"
        )
    source = module.read_text(encoding="utf-8")
    if re.search(r"^# /// script\s*$", source, re.MULTILINE):
        return (
            f"{module} has a PEP 723 header: a bare skill's script runs under the system "
            "python3 with no environment of its own, so drop the header (a script that "
            "needs dependencies belongs in a python/ project instead)"
        )
    try:
        imported = _imported_top_level_names(source, str(module))
    except SyntaxError as exc:
        return f"{module} cannot be parsed: {exc}"
    outside = sorted(
        name
        for name in imported
        if name not in sys.stdlib_module_names and name != "__future__"
    )
    if outside:
        return (
            f"{module} imports outside the standard library ({', '.join(outside)}): a "
            "bare skill's script runs under the system python3 with no venv. Move the "
            "skill's Python into a python/ project (see "
            ".agents/shared/references/spec-summary.md, Packaging)"
        )
    return None


def _built_packages(config: dict[str, Any]) -> list[str]:
    """The packages uv's build backend builds for a project, each relative to the project
    directory."""
    settings = config.get("tool", {}).get("uv", {}).get("build-backend", {})
    # The backend looks under src/ for a module named for the project unless told otherwise.
    module_root = settings.get("module-root", "src")
    module_names = settings.get(
        "module-name", str(config.get("project", {}).get("name", "")).replace("-", "_")
    )
    if isinstance(module_names, str):
        module_names = [module_names]
    return [
        str(PurePosixPath(module_root, module_name)) for module_name in module_names
    ]


def _validate_python_project(skill_dir: Path, skill_name: str) -> str | None:
    """If the skill has Python, require it to be a bare skill or a ``python/`` uv project
    named for the skill.

    A skill with no entry files in ``scripts/`` and no ``python/`` dir is OK.
    """
    project_dir = skill_dir / "python"
    if not _script_stubs(skill_dir) and not project_dir.is_dir():
        return None
    bare_module = bare_skill_module(skill_dir)
    if bare_module is not None:
        return _validate_bare_skill(bare_module)
    pyproject = project_dir / "pyproject.toml"
    if not pyproject.is_file():
        module_name = skill_name.replace("-", "_")
        return (
            f"{pyproject} is missing: a skill's Python lives in its python/ uv project, "
            "a workspace member that needs one, unless it is a single standard-library "
            f"script, scripts/{module_name}.py (see "
            ".agents/shared/references/spec-summary.md, Packaging)"
        )
    try:
        config = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        return f"{pyproject} is not valid TOML: {exc}"
    project_name = config.get("project", {}).get("name")
    expected_project = f"{skill_name}-skill"
    if project_name != expected_project:
        return f"{pyproject} names the project {project_name!r}; it must be {expected_project!r}"
    expected_package = package_name(skill_name)
    build_backend = config.get("build-system", {}).get("build-backend")
    if build_backend != "uv_build":
        return (
            f"{pyproject} builds with {build_backend!r}; a skill's project builds with "
            'uv\'s own backend (`build-backend = "uv_build"`), which uv runs itself instead of '
            "starting a build process in every new checkout (see "
            ".agents/shared/references/spec-summary.md, Packaging)"
        )
    packages = _built_packages(config)
    if packages != [expected_package]:
        return (
            f"{pyproject} builds the packages {packages!r}; it must build exactly "
            f'[{expected_package!r}] (`[tool.uv.build-backend] module-root = ""`)'
        )
    if not (project_dir / expected_package / "__init__.py").is_file():
        return f"{project_dir / expected_package / '__init__.py'} is missing"
    return None


def _run_via_uv(argv: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=_UV_TIMEOUT_SECONDS,
        check=False,
    )


def _run_checked(
    argv: Sequence[str], cwd: Path, runner: CommandRunner, what: str
) -> str | None:
    """Run ``argv`` and return an error naming ``what`` when it fails, else None."""
    try:
        result = runner(argv, cwd)
    except subprocess.TimeoutExpired:
        return f"{what} did not finish within {_UV_TIMEOUT_SECONDS}s"
    except FileNotFoundError:
        return f"`{argv[0]}` was not found on PATH; cannot run {what}"
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        return f"{what} failed (exit {result.returncode}):\n{detail}"
    return None


def check_runnable(skill_dir: Path, runner: CommandRunner = _run_via_uv) -> str | None:
    """Confirm the skill's dependencies are locked and every entry imports and builds its CLI.

    A bare skill's script runs as ``python3 -S -s <script> --help``. A packaged skill
    runs ``uv lock --check`` and then ``uv run --no-sync <entry> --help`` for each
    entry file. Commands go through ``runner`` (injectable for testing). Returns an
    error message on the first failure, otherwise ``None``. A skill with neither is
    trivially runnable.
    """
    bare_module = bare_skill_module(skill_dir)
    if bare_module is not None:
        module = bare_module.resolve()
        return _run_checked(
            ["python3", "-S", "-s", str(module), "--help"],
            module.parent,
            runner,
            f"`python3 {module} --help` with no site-packages (it may import something "
            "outside the standard library, or be broken)",
        )
    project_dir = (skill_dir / "python").resolve()
    if not project_dir.is_dir():
        return None
    error = _run_checked(
        ["uv", "lock", "--check"],
        project_dir,
        runner,
        "`uv lock --check` (the workspace lock must include the skill's "
        "dependencies; run `uv lock`, then `uv sync --all-packages`)",
    )
    if error is not None:
        return error
    try:
        entries = _entry_files(skill_dir.resolve())
    except SyntaxError as exc:
        return f"{exc.filename} cannot be parsed: {exc}"
    for entry in entries:
        is_module = (entry.parent / "__init__.py").is_file()
        shadowing = stdlib_shadowing_modules(entry.parent) if is_module else []
        if shadowing:
            return (
                f"{entry} runs by its own path, so its package's {', '.join(shadowing)} "
                "would shadow the standard-library module of that name; rename it"
            )
        error = _run_checked(
            ["uv", "run", "--no-sync", str(entry), "--help"],
            entry.parent,
            runner,
            f"`uv run --no-sync {entry} --help` (its imports or dependencies may be broken; "
            "a ModuleNotFoundError for the skill's own package means it is not installed yet: "
            "run `uv sync --all-packages`)",
        )
        if error is not None:
            return error
    return None


def _exemption_error(
    exemption: Exemption | None, failed: set[Check], allowance: ExemptionAllowance
) -> str | None:
    if exemption is None:
        return None
    if not allowance.honours(exemption.reason):
        why = (
            "a new skill passes every check"
            if allowance is ExemptionAllowance.NEW_SKILL
            else f"an edit clears a `{exemption.reason.value}` exemption"
        )
        return (
            f"frontmatter.metadata carries an exemption ({EXEMPT_CHECKS_KEY}: "
            f"{exemption.checks_text()}), and {why}. Fix what those checks report, then "
            f"remove `{EXEMPT_CHECKS_KEY}` and `{EXEMPT_REASON_KEY}`"
        )
    stale = [check.value for check in Check if check in exemption.checks - failed]
    if stale:
        return (
            f"frontmatter.metadata.{EXEMPT_CHECKS_KEY} names {', '.join(stale)}, which the skill "
            f"now passes. Remove {'it' if len(stale) == 1 else 'them'} from "
            f"`{EXEMPT_CHECKS_KEY}`, and remove `{EXEMPT_CHECKS_KEY}` and `{EXEMPT_REASON_KEY}` "
            "once nothing is left"
        )
    return None


def validate(
    skill_dir: Path,
    *,
    allowance: ExemptionAllowance = ExemptionAllowance.STANDING_SKILL,
    tree: SkillTree | None = None,
) -> str | None:
    """Return an error message if the skill is invalid; otherwise ``None``.

    ``allowance`` says which exemption the skill may keep. One it may not keep excuses
    nothing. ``tree`` shares one reading of the repository between calls.
    """
    if not skill_dir.is_dir():
        return f"skill directory not found: {skill_dir}"
    if tree is None:
        # A skill an app carries is a link under ``skills/`` to a directory inside the app,
        # which is not three levels below the repository's root as every other skill is.
        tree = SkillTree(_agents_dir_of(skill_dir.resolve()).parent)
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return f"SKILL.md not found at {skill_md}"

    try:
        frontmatter, _ = _split_frontmatter(skill_md.read_text(encoding="utf-8"))
    except ValueError as exc:
        return str(exc)

    name = frontmatter.get("name")
    if not isinstance(name, str) or not name:
        return "frontmatter.name is missing or empty"
    if not (_MIN_NAME_LEN <= len(name) <= _MAX_NAME_LEN):
        return (
            f"frontmatter.name length must be {_MIN_NAME_LEN}-{_MAX_NAME_LEN} "
            f"characters, got {len(name)}"
        )
    if not NAME_PATTERN.fullmatch(name):
        return (
            f"frontmatter.name ({name!r}) must match "
            f"^[a-z0-9]+(?:-[a-z0-9]+)*$ -- lowercase letters/digits "
            "separated by single hyphens, no leading/trailing or consecutive hyphens"
        )
    if name != skill_dir.name:
        return (
            f"frontmatter.name ({name!r}) does not match parent directory "
            f"({skill_dir.name!r})"
        )

    description = frontmatter.get("description")
    if not isinstance(description, str):
        return "frontmatter.description is missing or not a string"
    if not (_MIN_DESC_LEN <= len(description) <= _MAX_DESC_LEN):
        return (
            f"frontmatter.description length must be "
            f"{_MIN_DESC_LEN}-{_MAX_DESC_LEN}, got {len(description)}"
        )

    error = _validate_python_project(skill_dir, name)
    if error is not None:
        return error

    try:
        exemption = read_exemption(frontmatter)
    except ValueError as exc:
        return str(exc)
    failures = check_failures(skill_dir, tree)
    exempted = (
        exemption.checks
        if exemption is not None and allowance.honours(exemption.reason)
        else frozenset()
    )
    unexcused = [failure for failure in failures if failure.check not in exempted]
    if unexcused:
        return "the skill fails these checks:\n" + describe_failures(unexcused)
    return _exemption_error(
        exemption, {failure.check for failure in failures}, allowance
    )


def _stamp_skill(skill_dir: Path, tree: SkillTree) -> str | None:
    """Set one skill's exemption to exactly the checks it fails; describe the change, if any."""
    skill_md = skill_dir / "SKILL.md"
    original = skill_md.read_text(encoding="utf-8")
    try:
        frontmatter, _ = _split_frontmatter(original)
    except ValueError as exc:
        return f"{skill_dir.name}: left alone, its frontmatter cannot be read ({exc})"
    # An exemption that cannot be read is not the same as none: it has to be replaced even
    # when the skill passes every check.
    is_before_readable = True
    try:
        before = read_exemption(frontmatter)
    except ValueError:
        before, is_before_readable = None, False

    # An exemption's own lines count toward SKILL.md's size, so judge the skill without one,
    # then settle: adding one can itself tip the size check. Each candidate is judged from
    # memory, so a check that raises leaves the file as it was.
    text = with_exemption(original, None)
    exemption: Exemption | None = None
    reason = before.reason if before else ExemptionReason.PREDATES_CHECKS
    try:
        for _ in range(len(Check)):
            tree.read_as(skill_md, text)
            failed = frozenset(
                failure.check for failure in check_failures(skill_dir, tree)
            )
            wanted = Exemption(checks=failed, reason=reason) if failed else None
            if wanted == exemption:
                break
            text = with_exemption(text, wanted)
            exemption = wanted
    finally:
        tree.forget(skill_md)
    if is_before_readable and exemption == before:
        return None
    skill_md.write_text(text, encoding="utf-8")
    if before is not None:
        was = before.checks_text()
    else:
        was = "none" if is_before_readable else "unreadable"
    now = (
        f"{exemption.checks_text()} ({exemption.reason.value})" if exemption else "none"
    )
    return f"{skill_dir.name}: {EXEMPT_CHECKS_KEY} {was} -> {now}"


def stamp_exemptions(repo_root: Path) -> list[str]:
    """Recompute the exemption of every skill the workspace holds to its checks.

    A skill that fails checks gets an exemption naming exactly those. One that already carried
    an exemption keeps its reason and a newly exempted one gets ``predates-checks``: stamping
    never hands out ``awaiting-restructure``, which only the skill's maintainers write. A skill
    that passes loses its exemption. Third-party skills are left alone. Returns a line per
    skill changed.
    """
    tree = SkillTree(repo_root)
    listed = third_party_skills(tree.root / ".agents")
    changes: list[str] = []
    for skill_dir in skill_dirs(tree.root):
        if skill_dir.name in listed:
            continue
        change = _stamp_skill(skill_dir, tree)
        if change is not None:
            changes.append(change)
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "skill_dir",
        type=Path,
        nargs="?",
        help="Path to the skill directory to validate (e.g. .agents/skills/my-skill)",
    )
    allowance = parser.add_mutually_exclusive_group()
    allowance.add_argument(
        "--no-exemptions",
        action="store_true",
        help="Refuse any exemption and hold the skill to every check (a new skill)",
    )
    allowance.add_argument(
        "--edited",
        action="store_true",
        help="Refuse a predates-checks exemption, which an edit clears, and honour an "
        "awaiting-restructure one, which an update clears (a skill that was edited)",
    )
    parser.add_argument(
        "--stamp",
        action="store_true",
        help="Recompute every skill's exemption instead of validating one skill",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="With --stamp: the repository whose skills to stamp (default: the current directory)",
    )
    args = parser.parse_args()

    if args.stamp:
        if args.skill_dir is not None:
            parser.error("--stamp covers every skill; do not name one")
        for change in stamp_exemptions(args.repo_root):
            print(change)
        return 0
    if args.skill_dir is None:
        parser.error("name the skill directory to validate, or pass --stamp")

    if args.no_exemptions:
        allowance_for_skill = ExemptionAllowance.NEW_SKILL
    elif args.edited:
        allowance_for_skill = ExemptionAllowance.EDITED_SKILL
    else:
        allowance_for_skill = ExemptionAllowance.STANDING_SKILL
    error = validate(args.skill_dir, allowance=allowance_for_skill)
    if error is None:
        error = check_runnable(args.skill_dir)
    if error is None:
        print("ok")
        return 0
    print(f"invalid skill: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
