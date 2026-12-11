"""``setup_system.sh`` is the single source of the toolchain pins, and this holds
other sites to it.

Nothing else supplies the versions it expands (the Dockerfile carries no pins),
and every provider runs it under ``set -u``, so each needs a default in the
script itself. CI installs uv and Node too, and must install the ones workspaces
run: a different uv writes ``uv.lock`` differently, so the lock CI checks would
not be the lock a workspace keeps.

Each harness binary the script bakes into the image is pinned a second time, as
its agent type's ``version`` in ``.mngr/settings.toml``, which mngr checks the
installed binary against on every create. grok's first pin is in
``install_grok.sh``, which the script runs.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO_ROOT = Path(__file__).parents[1]
_SETUP_SYSTEM_PATH = _REPO_ROOT / "system" / "scripts" / "setup_system.sh"
_INSTALL_GROK_PATH = _REPO_ROOT / "system" / "scripts" / "install_grok.sh"
_SETTINGS_PATH = _REPO_ROOT / ".mngr" / "settings.toml"
_WORKFLOWS_DIR = _REPO_ROOT / ".github" / "workflows"

_EXPANSION_PATTERN = re.compile(r"\$\{(\w+_VERSION)\}")
_DEFAULT_PATTERN = re.compile(r'^: "\$\{(\w+_VERSION):=([^}]*)\}"', re.MULTILINE)
_ASSIGNMENT_PATTERN = re.compile(r'^(\w+_VERSION)="([^"]*)"$', re.MULTILINE)
_COMMIT_SHA_PATTERN = re.compile(r"[0-9a-f]{40}")

_SETUP_UV = "astral-sh/setup-uv"
_SETUP_NODE = "actions/setup-node"

# Each harness agent type in .mngr/settings.toml, and the script and variable that pin
# its binary.
_HARNESS_PINS = {
    "claude": (_SETUP_SYSTEM_PATH, "CLAUDE_CODE_VERSION"),
    "codex": (_SETUP_SYSTEM_PATH, "CODEX_VERSION"),
    "pi-coding": (_SETUP_SYSTEM_PATH, "PI_VERSION"),
    "opencode": (_SETUP_SYSTEM_PATH, "OPENCODE_VERSION"),
    "grok": (_INSTALL_GROK_PATH, "GROK_VERSION"),
}


def _script_pin(script_path: Path, name: str) -> str:
    """The version ``script_path`` pins ``name`` at: ``: "${NAME:=1.2.3}"`` or ``NAME="1.2.3"``."""
    script = script_path.read_text()
    pins = dict(_DEFAULT_PATTERN.findall(script) + _ASSIGNMENT_PATTERN.findall(script))
    assert name in pins, f"no {name} pin in {script_path}"
    return pins[name]


def _setup_system_default(name: str) -> str:
    return _script_pin(_SETUP_SYSTEM_PATH, name)


def _action_steps(action: str) -> list[tuple[str, str, dict[str, Any]]]:
    """``(workflow file, ref, with)`` for every workflow step that uses ``action``."""
    found: list[tuple[str, str, dict[str, Any]]] = []
    for workflow_path in sorted(_WORKFLOWS_DIR.glob("*.yml")):
        workflow = yaml.safe_load(workflow_path.read_text())
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                uses = step.get("uses", "")
                name, _, ref = uses.partition("@")
                if name == action:
                    found.append((workflow_path.name, ref, step.get("with") or {}))
    assert found, f"no workflow under {_WORKFLOWS_DIR} uses {action}"
    return found


def test_every_expanded_version_has_a_setup_system_default() -> None:
    setup_system = _SETUP_SYSTEM_PATH.read_text()

    expanded = set(_EXPANSION_PATTERN.findall(setup_system))
    assert expanded, (
        f"parsed no ${{NAME_VERSION}} expansions out of {_SETUP_SYSTEM_PATH}"
    )

    defaulted = {name for name, _ in _DEFAULT_PATTERN.findall(setup_system)}
    undefaulted = sorted(expanded - defaulted)
    assert not undefaulted, (
        f"{undefaulted} are expanded by {_SETUP_SYSTEM_PATH.name} with no "
        f': "${{NAME:=...}}" default. Nothing else supplies them, so the script '
        'aborts with "unbound variable".'
    )


def test_ci_installs_the_uv_workspaces_run() -> None:
    uv_version = _setup_system_default("UV_VERSION")
    for workflow, _, inputs in _action_steps(_SETUP_UV):
        assert inputs.get("version") == uv_version, (
            f"{workflow} installs uv {inputs.get('version')!r}; workspaces run "
            f"UV_VERSION {uv_version} from {_SETUP_SYSTEM_PATH.name}"
        )


def test_ci_installs_the_node_workspaces_run() -> None:
    node_version = _setup_system_default("NODE_VERSION")
    for workflow, _, inputs in _action_steps(_SETUP_NODE):
        assert inputs.get("node-version") == node_version, (
            f"{workflow} installs Node {inputs.get('node-version')!r}; workspaces "
            f"run NODE_VERSION {node_version} from {_SETUP_SYSTEM_PATH.name}"
        )


def test_every_setup_uv_reference_is_one_commit() -> None:
    refs = {ref for _, ref, _ in _action_steps(_SETUP_UV)}
    assert len(refs) == 1, f"{_SETUP_UV} is referenced at several refs: {sorted(refs)}"
    (ref,) = refs
    assert _COMMIT_SHA_PATTERN.fullmatch(ref), (
        f"{_SETUP_UV}@{ref} is not pinned to a full commit SHA"
    )


@pytest.mark.parametrize("agent_type", sorted(_HARNESS_PINS))
def test_harness_version_pin_matches_the_baked_binary_and_only_warns(
    agent_type: str,
) -> None:
    """A pin that disagrees with the baked binary warns on every create of that harness.

    ``version_mismatch`` must be ``WARN`` because a workspace's binary can still drift from
    the pin, and a create that failed on it would block the update chat that repairs it.
    """
    pin_script, pin_variable = _HARNESS_PINS[agent_type]
    agent_config = tomllib.loads(_SETTINGS_PATH.read_text())["agent_types"][agent_type]

    assert agent_config.get("version") == _script_pin(pin_script, pin_variable), (
        f"agent_types.{agent_type}.version in {_SETTINGS_PATH.name} must equal "
        f"{pin_variable} in {pin_script.name}"
    )
    assert agent_config.get("version_mismatch") == "WARN"


_UV_BUILD_BOUNDS_PATTERN = re.compile(r"uv_build>=(\d+(?:\.\d+)*),<(\d+(?:\.\d+)*)")
_REQUIRED_UV_PATTERN = re.compile(r">=(\d+(?:\.\d+)*)")
_SKILL_SCAFFOLD_PATH = (
    _REPO_ROOT / ".agents" / "shared" / "scripts" / "agents_shared" / "scaffold_skill.py"
)


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _root_uv_settings() -> dict[str, Any]:
    return tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text())["tool"]["uv"]


def _oldest_uv_a_workspace_runs() -> str:
    """The floor of the root ``required-version``: a workspace keeps the uv its image was
    built with, so any uv from there up may be the one syncing this tree."""
    required = _REQUIRED_UV_PATTERN.fullmatch(_root_uv_settings()["required-version"])
    assert required is not None, "the root required-version is no longer a bare `>=<version>`"
    return required.group(1)


def _workspace_member_pyprojects() -> tuple[list[Path], list[Path]]:
    """The root workspace's ``pyproject.toml`` files: those of the members it names one by
    one (all built-in), and those a glob matches (the skills, the user's among them)."""
    named: list[Path] = []
    globbed: list[Path] = []
    for member in _root_uv_settings()["workspace"]["members"]:
        if "*" in member:
            globbed.extend(sorted(_REPO_ROOT.glob(f"{member}/pyproject.toml")))
        else:
            named.append(_REPO_ROOT / member / "pyproject.toml")
    return named, globbed


def _uv_build_problem(site: Path, requirements: list[str], oldest_uv: str, pinned_uv: str) -> str | None:
    """Why some uv a workspace may run would not build ``site``'s project itself, or ``None``
    when each would."""
    where = site.relative_to(_REPO_ROOT)
    uv_build = [requirement for requirement in requirements if requirement.startswith("uv_build")]
    if len(uv_build) != 1:
        return f"{where} names {uv_build!r} where exactly one uv_build requirement belongs"
    bounds = _UV_BUILD_BOUNDS_PATTERN.fullmatch(uv_build[0])
    if bounds is None:
        return f"{where} requires {uv_build[0]!r}, not the `uv_build>=<oldest>,<<upper>` shape"
    lowest, upper = bounds.groups()
    left_out = [
        version
        for version in (oldest_uv, pinned_uv)
        if not _version_key(lowest) <= _version_key(version) < _version_key(upper)
    ]
    if left_out:
        return f"{where} requires {uv_build[0]!r}, which leaves out uv {' and '.join(left_out)}"
    return None


def test_workspace_members_are_built_by_every_uv_a_workspace_runs() -> None:
    """uv builds a project itself, in milliseconds, only when the project's backend is uv's
    own and its ``uv_build`` requirement admits the running uv. Otherwise every new checkout
    (a worker's worktree, an update's fresh environment) starts a build process for that
    project, about a third of a second each under gVisor. The running uv is the pinned one
    in a new workspace and anything back to the root ``required-version`` in an older one."""
    oldest_uv = _oldest_uv_a_workspace_runs()
    pinned_uv = _setup_system_default("UV_VERSION")
    named, globbed = _workspace_member_pyprojects()
    problems: list[str] = []
    for pyproject in [*named, *globbed]:
        build_system = tomllib.loads(pyproject.read_text()).get("build-system")
        if build_system is None:
            continue
        if build_system.get("build-backend") == "uv_build":
            problem = _uv_build_problem(pyproject, build_system.get("requires", []), oldest_uv, pinned_uv)
            if problem is not None:
                problems.append(problem)
        elif pyproject in named:
            problems.append(
                f"{pyproject.relative_to(_REPO_ROOT)} builds with "
                f"{build_system.get('build-backend')!r}, not uv_build"
            )
    scaffolded = re.findall(r'requires = \["(uv_build[^"]*)"\]', _SKILL_SCAFFOLD_PATH.read_text())
    problem = _uv_build_problem(_SKILL_SCAFFOLD_PATH, scaffolded, oldest_uv, pinned_uv)
    if problem is not None:
        problems.append(problem)

    assert not problems, (
        "\n".join(problems)
        + f'\nGive each one `build-backend = "uv_build"` and `requires = ["uv_build>={oldest_uv},<1"]`: '
        f"bounds that take in both the root required-version ({oldest_uv}) and UV_VERSION {pinned_uv} "
        f"(from {_SETUP_SYSTEM_PATH.name}). `.agents/shared/references/spec-summary.md` (Packaging) "
        "shows a skill's whole file."
    )
