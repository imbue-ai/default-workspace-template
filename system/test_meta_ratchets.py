import ast
import io
import re
import subprocess
import tokenize
from pathlib import Path

import pytest
import tomlkit
from agents_shared.validate_skill import third_party_skills
from app_manifest.records import AppOrigin, load_all_records
from inline_snapshot import snapshot
from vendor_testing import resolves_into_vendor

_REPO_ROOT = Path(__file__).parents[1]

# Directory names pruned during filesystem walks: non-source trees (venvs,
# node_modules, git internals) that can hold tens of thousands of files.
_PRUNED_DIR_NAMES = frozenset({".git", ".venv", "node_modules", ".test_output"})

_SELF_EXCLUSION: tuple[str, ...] = ("test_meta_ratchets.py",)

pytestmark = pytest.mark.xdist_group(name="meta_ratchets")


# system_interface and chat run their own pytest config (the root config ignores
# them) and carry the mngr-monorepo-style test_ratchets.py rather than the
# dwt-standard test_<name>_ratchets.py set, so they are exempt from the meta
# checks here.
_META_EXEMPT_PROJECTS = frozenset({"system_interface", "chat"})


def _installed_app_directories(repo_root: Path) -> set[Path]:
    """The directory of every app installed from someone else's repository. Such an app is kept
    as it came: its publisher's template may hold a different set of ratchets than this one."""
    return {
        repo_root / "system" / "apps" / record.package
        for record in load_all_records(repo_root)
        if record.origin is AppOrigin.INSTALLED
    }


def _get_all_project_dirs(repo_root: Path = _REPO_ROOT) -> list[Path]:
    """Return all project directories (system/{libs,services,apps}/*) excluding vendored code
    and installed apps."""
    project_dirs: list[Path] = []
    installed_app_directories = _installed_app_directories(repo_root)
    for parent in (
        repo_root / "system" / "libs",
        repo_root / "system" / "services",
        repo_root / "system" / "apps",
    ):
        if not parent.is_dir():
            continue
        for child in sorted(parent.iterdir()):
            if (
                child.name in _META_EXEMPT_PROJECTS
                or child in installed_app_directories
            ):
                continue
            if child.is_dir() and (child / "pyproject.toml").exists():
                project_dirs.append(child)
    return project_dirs


def _find_test_ratchets_file(project_dir: Path) -> Path | None:
    """Find a test_*_ratchets.py file within a project directory."""
    matches = [p for p in project_dir.rglob("test_*_ratchets.py")]
    if len(matches) == 1:
        return matches[0]
    elif len(matches) == 0:
        return None
    else:
        raise AssertionError(
            f"Found multiple test_*_ratchets.py files in {project_dir.name}: "
            + ", ".join(str(m.relative_to(project_dir)) for m in matches)
        )


def _extract_test_function_names(file_path: Path) -> frozenset[str]:
    """Extract all test function names (starting with 'test_') from a Python file using AST."""
    tree = ast.parse(file_path.read_text())
    return frozenset(
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    )


# Every project has ratchets.


def test_an_installed_app_is_left_out_of_the_projects_and_an_owned_app_is_not(
    tmp_path: Path,
) -> None:
    records = tmp_path / "system" / "config" / "apps"
    records.mkdir(parents=True)
    for name, origin in (("notes", "installed"), ("digest", "local")):
        (records / f"{name}.toml").write_text(
            f'name = "{name}"\npackage = "{name}"\nport = 8084\norigin = "{origin}"\n'
        )
        project = tmp_path / "system" / "apps" / name
        project.mkdir(parents=True)
        (project / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n')

    assert _get_all_project_dirs(tmp_path) == [tmp_path / "system" / "apps" / "digest"]


def test_every_project_has_test_ratchets_file() -> None:
    """Ensure each project (except excluded ones) has a test_*_ratchets.py file."""
    missing: list[str] = []
    for project_dir in _get_all_project_dirs():
        if _find_test_ratchets_file(project_dir) is None:
            missing.append(project_dir.name)
    assert len(missing) == 0, (
        "The following projects are missing a test_*_ratchets.py file:\n"
        + "\n".join(f"  - {m}" for m in missing)
    )


def test_all_test_ratchets_files_have_same_tests() -> None:
    """Ensure all test_*_ratchets.py files define precisely the same set of test functions."""
    test_names_by_project: dict[str, frozenset[str]] = {}
    for project_dir in _get_all_project_dirs():
        ratchet_file = _find_test_ratchets_file(project_dir)
        if ratchet_file is None:
            continue
        test_names_by_project[project_dir.name] = _extract_test_function_names(
            ratchet_file
        )

    if not test_names_by_project:
        raise AssertionError("No test_*_ratchets.py files found")

    project_names = sorted(test_names_by_project.keys())
    reference_project = project_names[0]
    reference_tests = test_names_by_project[reference_project]

    mismatches: list[str] = []
    for project_name in project_names[1:]:
        project_tests = test_names_by_project[project_name]
        missing_tests = reference_tests - project_tests
        extra_tests = project_tests - reference_tests
        if missing_tests or extra_tests:
            parts = [f"  {project_name} (vs {reference_project}):"]
            if missing_tests:
                parts.append(f"    missing: {sorted(missing_tests)}")
            if extra_tests:
                parts.append(f"    extra:   {sorted(extra_tests)}")
            mismatches.append("\n".join(parts))

    assert len(mismatches) == 0, (
        "test_*_ratchets.py files have different test functions:\n"
        + "\n".join(mismatches)
    )


# Repo-wide ratchets.


def _find_bash_scripts_without_strict_mode(repo_root: Path = _REPO_ROOT) -> list[str]:
    """Find bash scripts missing 'set -euo pipefail', excluding vendored code and installed apps.

    Only scripts git would consider count (tracked, or untracked but not
    ignored), for the same reason :func:`_live_prose_files` asks git: in a live
    workspace ``data/`` accumulates generated machine state, and the terminal
    app writes shell scripts into it. Those are gitignored, not the template's
    code, and their style is not this ratchet's business. Asking git also drops
    the non-source trees that hold no template code (virtualenvs, node_modules,
    git internals), all of which are gitignored.
    """
    candidates = subprocess.run(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "*.sh",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    kept_as_they_came = {repo_root / "system" / "vendor", *_installed_app_directories(repo_root)}
    violations: list[str] = []
    for rel in filter(None, candidates.stdout.split("\0")):
        script = repo_root / rel
        if kept_as_they_came.intersection(script.parents) or not script.is_file():
            continue
        content = script.read_text(errors="replace")
        if re.search(r"^#!/.*bash", content) and "set -euo pipefail" not in content:
            violations.append(rel)
    return sorted(violations)


def _skill_python_dirs_without_a_pyproject(skills_root: Path) -> list[str]:
    """Every ``<skill>/python`` dir with no ``pyproject.toml``.

    The root workspace's ``.agents/skills/*/python`` member glob makes each one a uv
    project, and uv refuses a glob-matched directory without a ``pyproject.toml``: one
    such directory breaks every ``uv lock``, ``uv sync`` and ``uv run`` in the workspace.
    """
    return sorted(
        str(project.relative_to(skills_root))
        for project in skills_root.glob("*/python")
        if project.is_dir() and not (project / "pyproject.toml").is_file()
    )


def test_every_skill_python_dir_has_a_pyproject() -> None:
    missing = _skill_python_dirs_without_a_pyproject(_REPO_ROOT / ".agents" / "skills")
    assert not missing, (
        "These skill python/ dirs have no pyproject.toml, which breaks uv for the whole workspace. "
        "Give each one (see .agents/shared/references/spec-summary.md, Packaging):\n"
        + "\n".join(f"  - {m}" for m in missing)
    )


def test_every_listed_third_party_skill_is_in_the_tree() -> None:
    skills_root = _REPO_ROOT / ".agents" / "skills"
    gone = sorted(
        name
        for name in third_party_skills(_REPO_ROOT / ".agents")
        if not (skills_root / name).is_dir()
    )
    assert not gone, (
        ".agents/third-party-skills.toml lists skills that are not in .agents/skills/. Remove their "
        "entries: a skill of the workspace's own given the same name later would be left out of "
        "its checks:\n" + "\n".join(f"  - {name}" for name in gone)
    )


def test_a_python_dir_without_a_pyproject_is_caught_and_a_plain_scripts_dir_is_not(
    tmp_path: Path,
) -> None:
    (tmp_path / "half-built-skill" / "python" / "half_built_skill_skill").mkdir(
        parents=True
    )
    (tmp_path / "packaged-skill" / "python").mkdir(parents=True)
    (tmp_path / "packaged-skill" / "python" / "pyproject.toml").write_text(
        "[project]\n"
    )
    (tmp_path / "third-party-skill" / "scripts").mkdir(parents=True)
    (tmp_path / "third-party-skill" / "scripts" / "run.py").write_text("print('hi')\n")

    assert _skill_python_dirs_without_a_pyproject(tmp_path) == [
        "half-built-skill/python"
    ]


def test_an_installed_apps_bash_scripts_are_left_out_and_an_owned_apps_are_not(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    records = tmp_path / "system" / "config" / "apps"
    records.mkdir(parents=True)
    for name, origin in (("notes", "installed"), ("digest", "local")):
        (records / f"{name}.toml").write_text(
            f'name = "{name}"\npackage = "{name}"\nport = 8084\norigin = "{origin}"\n'
        )
        unit = tmp_path / "system" / "apps" / name / "env.d" / f"2100-{name}.sh"
        unit.parent.mkdir(parents=True)
        unit.write_text("#!/usr/bin/env bash\napt-get install -y poppler-utils\n")

    assert _find_bash_scripts_without_strict_mode(tmp_path) == [
        "system/apps/digest/env.d/2100-digest.sh"
    ]


def test_prevent_bash_without_strict_mode() -> None:
    """Ensure all bash scripts use 'set -euo pipefail' for strict error handling."""
    violations = _find_bash_scripts_without_strict_mode()
    assert len(violations) <= snapshot(0), (
        "Bash scripts missing 'set -euo pipefail':\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


def test_every_project_has_pypi_readme() -> None:
    """Ensure each project's pyproject.toml has a readme field pointing to an existing file."""
    missing_field: list[str] = []
    missing_file: list[str] = []

    for project_dir in _get_all_project_dirs():
        pyproject_path = project_dir / "pyproject.toml"
        pyproject = tomlkit.parse(pyproject_path.read_text())
        project_section = pyproject.get("project", {})

        readme_value = project_section.get("readme")
        if not isinstance(readme_value, str):
            missing_field.append(project_dir.name)
            continue

        if not (project_dir / readme_value).exists():
            missing_file.append(f"{project_dir.name} (references {readme_value})")

    errors: list[str] = []
    if missing_field:
        errors.append("Missing readme field in [project]: " + ", ".join(missing_field))
    if missing_file:
        errors.append("readme file does not exist: " + ", ".join(missing_file))

    assert len(errors) == 0, "Projects with PyPI readme issues:\n" + "\n".join(
        f"  - {e}" for e in errors
    )


def _find_tracked_gitignored_files() -> list[str]:
    """Return tracked files that match .gitignore patterns."""
    tracked = subprocess.run(
        ["git", "ls-files"],
        capture_output=True,
        text=True,
        check=True,
        cwd=_REPO_ROOT,
    )
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin"],
        input=tracked.stdout,
        capture_output=True,
        text=True,
        cwd=_REPO_ROOT,
    )
    return [line for line in ignored.stdout.splitlines() if line.strip()]


def test_no_gitignored_files_are_tracked() -> None:
    """Ensure no tracked files match .gitignore patterns."""
    offending = _find_tracked_gitignored_files()
    assert len(offending) == 0, (
        "The following tracked files match .gitignore patterns (remove with `git rm --cached`):\n"
        + "\n".join(f"  - {f}" for f in offending)
    )


def test_gitignore_patterns_use_double_star() -> None:
    """Ensure every active .gitignore pattern starts with **/ or contains a path separator.

    .dockerignore is a symlink to .gitignore so Docker reads the same file
    git does. Bare patterns like `runtime/` are gitignore-recursive (match
    at any depth) but match only at the build context root under
    dockerignore syntax, so the two formats disagree on what they exclude.
    Requiring **/ (or an interior path separator like `apps/.../static/`)
    forces both formats to interpret each pattern the same way.

    See also test_dockerignore_is_symlink_to_gitignore below for the other
    half of this contract.
    """
    gitignore = (_REPO_ROOT / ".gitignore").read_text()
    violations: list[str] = []
    for lineno, line in enumerate(gitignore.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        pattern = stripped.lstrip("!")
        if pattern.startswith("**/"):
            continue
        # Contains a / before the last char (e.g. */*/_tasks/)
        core = pattern.rstrip("/")
        if "/" in core:
            continue
        violations.append(f"  line {lineno}: {stripped}")
    assert len(violations) == 0, (
        "The following .gitignore patterns need a **/ prefix.\n"
        "This keeps .gitignore directly compatible with .dockerignore "
        "(which is a symlink to .gitignore):\n" + "\n".join(violations)
    )


def test_dockerignore_is_symlink_to_gitignore() -> None:
    """Ensure .dockerignore is a symlink resolving to .gitignore.

    Pair-test for test_gitignore_patterns_use_double_star: keeping
    .dockerignore as a symlink means there is exactly one ignore file to
    maintain. Docker reads the symlink target, so as long as the patterns
    are valid in both formats (enforced by the **/-prefix rule), the
    Docker build context excludes the same files git does.
    """
    dockerignore = _REPO_ROOT / ".dockerignore"
    assert dockerignore.is_symlink(), (
        f"{dockerignore} must be a symlink to .gitignore "
        "(see test_gitignore_patterns_use_double_star)"
    )
    target = dockerignore.readlink()
    assert str(target) == ".gitignore", (
        f"{dockerignore} symlink target is {target!r}, expected '.gitignore'"
    )


# Retired-terminology ratchets (the creation rename).
#
# The workspace vocabulary is: users make "creations" -- apps (opened as
# tabs), skills (an automation is a skill run on a schedule), data, and
# customizations of any of them; "service" means a background supervisord
# program only. The terms below were retired by the rename and must not
# creep back into live agent-facing prose. Historical records (changelog
# entries, blueprint plans, spec archives) are exempt, as is the vendored
# code and the launch-task file-staging key ``source_artifacts_dir``.
#
# The four counts below are NOT zero, and the whole remainder is one deliberate
# exception: ``.agents/skills/migrate-workspace/references/pre-declutter-layout.md``
# is the old->new map for a workspace created before the rename. A migration map
# has to name what the old tree actually called things -- ``creations/``,
# "artifact", "build-web-service", ``applications.toml`` -- in its left-hand
# column, or it cannot map them, and its own callout has to name all four to warn
# the reader off them. The counts stay ratcheted (not path-exempted) so a term
# creeping into any *other* live prose still fails.

_LIVE_PROSE_EXEMPT_PARTS = frozenset({"changelog", "blueprint", "specs", "vendor"})


def _live_prose_files() -> list[Path]:
    """The agent-facing markdown whose vocabulary the rename governs.

    Only git-tracked files count: in a live workspace, ``data/`` (and to a
    lesser degree ``.agents/``) accumulates gitignored user content -- memories,
    documents, notes -- whose wording is the user's own business, not template
    prose. Enumerating via ``git ls-files`` keeps the ratchet pinned to the
    committed tree, which is identical to a filesystem walk in CI checkouts.
    """
    tracked = subprocess.run(
        [
            "git",
            "ls-files",
            "--",
            "README.md",
            "AGENTS.md",
            "CLAUDE.md",
            ".agents",
            "docs",
            "data",
        ],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    files: list[Path] = []
    for rel in sorted(tracked.stdout.splitlines()):
        if not rel.endswith(".md"):
            continue
        path = _REPO_ROOT / rel
        if _LIVE_PROSE_EXEMPT_PARTS.intersection(Path(rel).parts):
            continue
        if not path.is_file():
            continue
        # Skip symlinks whose targets live outside the live tree (e.g. the
        # docs/system/style_guide.md link into system/vendor/). Vendored prose
        # is already exempt by path via _LIVE_PROSE_EXEMPT_PARTS; reaching the
        # same bytes through a link does not make them this template's prose to
        # govern. Resolved rather than inferred from is_file(), which only
        # excluded this link back when its target path was stale and it
        # resolved to nothing.
        if resolves_into_vendor(path, _REPO_ROOT):
            continue
        files.append(path)
    return files


def _count_pattern_in_live_prose(pattern: re.Pattern[str]) -> list[str]:
    violations: list[str] = []
    for path in _live_prose_files():
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if pattern.search(line):
                violations.append(
                    f"{path.relative_to(_REPO_ROOT)}:{lineno}: {line.strip()}"
                )
    return violations


def test_prevent_old_creations_folder_references() -> None:
    """The creations/ folder is gone: apps live in system/apps/, per-app data in data/.apps/."""
    pattern = re.compile(r"\bcreations/")
    violations = _count_pattern_in_live_prose(pattern)
    assert len(violations) <= snapshot(3), (
        "References to the removed creations/ folder:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


def test_prevent_artifact_terminology() -> None:
    """'artifact' was retired: the lifecycle hardens 'creations', parameterized by 'type'."""
    pattern = re.compile(r"(?i)\bartifacts?\b")
    violations = [
        v
        for v in _count_pattern_in_live_prose(pattern)
        if "source_artifacts_dir" not in v and "ARTIFACTS_DIR" not in v
    ]
    assert len(violations) <= snapshot(8), (
        "Retired 'artifact' terminology in live prose:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


def test_prevent_web_service_terminology() -> None:
    """'web service' was retired: a tab-openable thing is an 'app'."""
    pattern = re.compile(r"(?i)\bweb[ -]services?\b")
    violations = _count_pattern_in_live_prose(pattern)
    assert len(violations) <= snapshot(2), (
        "Retired 'web service' terminology in live prose:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


def test_prevent_application_terminology() -> None:
    """'application(s)' was retired in prose: always 'app(s)' (MIME types and the macOS
    ``Application Support`` directory are paths, not prose, and a job application is no app)."""
    pattern = re.compile(r"(?i)(?<!\bjob )\bapplications?\b")
    violations = [
        v
        for v in _count_pattern_in_live_prose(pattern)
        if "application/" not in v and "Application Support" not in v
    ]
    assert len(violations) <= snapshot(3), (
        "Retired 'application' terminology in live prose:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


# Apps are apps, not services.
#
# The shell is a window manager over apps; "service" is a background program
# with no tab. The shell's own code, its frontend, and the frontend library the
# shell and the chat page share call an app an app, and this counts the
# identifiers that still say "service" so the count never grows.
# Identifiers only, never prose: Python names come from the tokenizer (so
# docstrings and comments do not count), TypeScript names from the source with
# its comments and string literals blanked. Names the shell speaks but does not
# own -- the Imbue Studio embed contract's payload keys (its vendored
# declaration file is skipped whole) and one HTTP status name -- are exempt by
# token.

_SHELL_IDENTIFIER_SCAN_ROOTS = (
    Path("system/apps/system_interface/imbue/system_interface"),
    Path("system/apps/system_interface/frontend/src"),
    Path("system/libs/workspace_ui/src"),
)

_SERVICE_IDENTIFIER_EXEMPT_TOKENS = frozenset(
    {
        "HTTP_SERVICE_UNAVAILABLE",
        # The update notice names the system-services agent, which a rollback
        # cannot restart itself; that agent is not an app.
        "needs_system_services_restart",
        "needsSystemServicesRestart",
        "SYSTEM_SERVICES_RESTART_DETAILS",
        # The embed contract's payload keys, which mngr defines and the shell
        # can only spell as the contract does.
        "serviceName",
        "serviceNames",
    }
)

_SERVICE_IDENTIFIER_EXEMPT_FILENAMES = frozenset({"embed-contract.d.ts"})

_TYPESCRIPT_COMMENT_OR_STRING = re.compile(
    r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`",
    re.DOTALL,
)

_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


def _is_test_source(path: Path) -> bool:
    return (
        path.name.endswith("_test.py")
        or path.name.startswith("test_")
        or path.name.endswith(".test.ts")
    )


def _python_identifiers(path: Path) -> list[tuple[int, str]]:
    """Every NAME token in a Python file with its line: identifiers, keywords,
    attribute names, and nothing from strings or comments."""
    names: list[tuple[int, str]] = []
    with io.StringIO(path.read_text()) as source:
        for token in tokenize.generate_tokens(source.readline):
            if token.type == tokenize.NAME:
                names.append((token.start[0], token.string))
    return names


def _typescript_identifiers(path: Path) -> list[tuple[int, str]]:
    """Every identifier-shaped token in a TypeScript file with its line, after
    comments and string literals are blanked (their newlines kept, so lines
    still count)."""
    blanked = _TYPESCRIPT_COMMENT_OR_STRING.sub(
        lambda match: "\n" * match.group(0).count("\n"), path.read_text()
    )
    return [
        (blanked.count("\n", 0, match.start()) + 1, match.group(0))
        for match in _IDENTIFIER.finditer(blanked)
    ]


def _find_service_identifiers_in_the_shell() -> list[str]:
    violations: list[str] = []
    for root in _SHELL_IDENTIFIER_SCAN_ROOTS:
        for path in sorted((_REPO_ROOT / root).rglob("*")):
            if path.suffix not in {".py", ".ts"} or not path.is_file():
                continue
            if _PRUNED_DIR_NAMES.intersection(path.relative_to(_REPO_ROOT).parts):
                continue
            if (
                _is_test_source(path)
                or path.name in _SERVICE_IDENTIFIER_EXEMPT_FILENAMES
            ):
                continue
            identifiers = (
                _python_identifiers(path)
                if path.suffix == ".py"
                else _typescript_identifiers(path)
            )
            for lineno, name in identifiers:
                if (
                    "service" in name.lower()
                    and name not in _SERVICE_IDENTIFIER_EXEMPT_TOKENS
                ):
                    violations.append(
                        f"{path.relative_to(_REPO_ROOT)}:{lineno}: {name}"
                    )
    return violations


def test_prevent_service_identifiers_in_the_shell() -> None:
    """The shell, its frontend, and the shared frontend library call an app an app: no new identifier may say 'service'."""
    violations = _find_service_identifiers_in_the_shell()
    assert len(violations) <= snapshot(0), (
        "Identifiers naming an app a 'service' in the shell's code:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )
