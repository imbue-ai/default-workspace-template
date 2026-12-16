"""The served environment the apply rebuilds and protects: the mngr tool
environment, the root venv every Python app runs from, ``node_modules``, the
provisioner run, and the pre-apply snapshots a rollback restores from.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Collection, Mapping, NamedTuple, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from update_self_skill import tool_env, user_packages, venv_links
from update_self_skill.update_apply_contract import (
    SnapshotRecord,
    VenvSwap,
    snapshots_root,
)
from update_self_skill.update_banding import ExpendWrapper
from update_self_skill.update_classification import ApplyPlan
from update_self_skill.update_git import without_gateway_git_config
from update_self_skill.update_layout import (
    MNGR_ASSETS_SCRIPT,
    MNGR_EXECUTABLE,
    MNGR_PLUGIN_KEY,
    MNGR_TOOL_NAME,
    NPM_ROOT_DIR,
    PLUGIN_MANIFEST_PATH,
    PROVISIONER_HOME,
    PROVISIONER_PATH,
    PROVISIONER_SCRIPT,
    PYPROJECT_PATH,
    RECEIPT,
)
from update_self_skill.update_runtime import ApplyFailed, Runner, run_checked, tail

ENVIRONMENT_REFRESH_TIMEOUT_SECONDS = 1200.0

_PROVISIONER_TIMEOUT_SECONDS = 1800.0


def provisioner_env() -> dict:
    """The canonical environment for a live provisioner run (see
    :data:`PROVISIONER_HOME`).

    ``PROVISION_FORCE=1`` runs the script past its content-addressed skip guard
    (``system/scripts/_provision_guard.sh``). The apply only runs the
    provisioner when a file it reads changed, so the guard has nothing to
    save it; the one tree the guard can match is one a rollback re-provisioned
    away from, and skipping there leaves the retry's toolchain at the
    rolled-back versions.
    """
    # The script's version pins are `:=` defaults, so an inherited *_VERSION
    # (an image built when the Dockerfile still exported its pins as ENV) would
    # win over the merged tree's and reinstall the old version while the
    # script's own pin check passed. The pins are the tree's; drop them all.
    env = {
        key: value for key, value in os.environ.items() if not key.endswith("_VERSION")
    }
    env["HOME"] = PROVISIONER_HOME
    env["PATH"] = PROVISIONER_PATH
    env["PROVISION_FORCE"] = "1"
    return env


def run_provisioner(runner: Runner, repo_root: Path) -> str | None:
    """Re-run the pinned-toolchain provisioner live; return why it failed, or
    ``None`` on success.

    Never raises -- a hang and a spawn failure (no ``bash``, an exec error)
    both come back as the reason: the forward apply carries on past a failed
    provisioner (a failed tool install leaves the tree and services
    consistent; whether the update is good is what the probes decide) and
    records the failure instead, so the caller needs the reason, not an
    exception.
    """
    try:
        result = runner.run_process_group(
            ["bash", PROVISIONER_SCRIPT],
            cwd=str(repo_root),
            env=provisioner_env(),
            timeout=_PROVISIONER_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return (
            f"bash {PROVISIONER_SCRIPT} did not finish within "
            f"{_PROVISIONER_TIMEOUT_SECONDS:g}s (hung or stalled)"
        )
    except OSError as exc:
        return f"bash {PROVISIONER_SCRIPT} could not be run ({exc})"
    returncode = getattr(result, "returncode", 0)
    if returncode == 0:
        return None
    stderr = tail((getattr(result, "stderr", "") or "").strip(), 20)
    return f"bash {PROVISIONER_SCRIPT} failed (exit {returncode}): {stderr}"


def snapshot_targets(
    plan: ApplyPlan,
    repo_root: Path,
    destinations: Mapping[str, ToolDestination],
) -> list[tuple[str, Path]]:
    """The state the apply's destructive steps can destroy, by plan.

    Every entry is a directory restored by a plain copy: every bundle the merged
    tree builds (``plan.frontend_layout``) and the npm workspace's ``node_modules`` (the
    build and ``npm ci`` both delete before they produce) and the mngr tool
    environment (``uv tool install --reinstall`` rebuilds it from scratch). The
    venv every app runs from is never copied: the apply syncs the merged tree into
    a fresh target and swaps it in by link (:class:`VenvSwap`).

    The mngr tool environment is named by ``destinations``
    (:func:`resolve_tool_destinations`), the same value the reinstall is given,
    so what is copied aside is what the reinstall overwrites.
    """
    targets: list[tuple[str, Path]] = []
    if plan.frontend:
        for bundle in plan.frontend_layout.bundles:
            targets.append((bundle.snapshot_name, repo_root / bundle.static_dir))
    if plan.frontend_manifest:
        targets.append(("node_modules", repo_root / NPM_ROOT_DIR / "node_modules"))
    if plan.backend_manifest:
        targets.append(
            (
                tool_snapshot_name(MNGR_TOOL_NAME),
                destinations[MNGR_TOOL_NAME].tool_dir / MNGR_TOOL_NAME,
            )
        )
    return targets


def tool_snapshot_name(tool_name: str) -> str:
    return f"tool-{tool_name}"


# The snapshot of the mngr tool environment a backend manifest change rebuilds. A
# rollback that could not put it back re-resolves it, and the venv with it, from the
# restored tree: a restored venv over a tool environment still built from the
# rolled-back-away tree is the ModuleNotFoundError-on-``mngr`` state that reads as
# recovered while nothing works.
BACKEND_SNAPSHOT_NAMES = frozenset({tool_snapshot_name(MNGR_TOOL_NAME)})


def take_snapshots(
    plan: ApplyPlan,
    repo_root: Path,
    destinations: Mapping[str, ToolDestination],
    existing: Sequence[SnapshotRecord],
) -> list[SnapshotRecord]:
    """Copy aside everything the forward apply could destroy; return the manifest.

    ``existing`` is the marker's already-recorded manifest (a resumed apply):
    a copy that is still on disk is reused rather than re-taken, because by
    resume time the live state may already be part-destroyed -- re-copying it
    would overwrite the good copy with the wreckage.

    A target that does not exist contributes nothing (a workspace that never
    built a bundle has nothing to lose), and a copy that cannot be taken
    degrades to a warning rather than a refusal: this is a precaution, and
    recovery then falls back to rebuilding.
    """
    kept: list[SnapshotRecord] = [
        record for record in existing if Path(record.copy).exists()
    ]
    already = {record.name for record in kept}
    # By where each copy came from too: a marker an older apply wrote names its copies
    # its own way.
    already_sources = {Path(record.source).resolve() for record in kept}
    root = snapshots_root(repo_root)
    for name, source in snapshot_targets(plan, repo_root, destinations):
        if name in already or source.resolve() in already_sources:
            continue
        if not source.exists():
            sys.stderr.write(
                f"note: nothing to copy aside for '{name}' ({source} does not exist); "
                "a failed apply will have to rebuild it to recover.\n"
            )
            continue
        copy = root / name
        try:
            if copy.exists():
                shutil.rmtree(copy)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, copy, symlinks=True)
        except OSError as exc:
            shutil.rmtree(copy, ignore_errors=True)
            sys.stderr.write(
                f"warning: could not copy '{name}' aside ({type(exc).__name__}: {exc}); "
                "a failed apply will have to rebuild it to recover.\n"
            )
            continue
        kept.append(SnapshotRecord(name=name, source=str(source), copy=str(copy)))
    return kept


def restore_snapshots(snapshots: Sequence[SnapshotRecord]) -> list[str]:
    """Put every pre-apply copy back over its original path.

    A tool environment's entrypoints live outside it, in the bin directory, so
    putting the directory back is not the whole restore: the forward reinstall
    removed the entrypoints the old receipt listed and linked the ones the new
    tree declares. Those are put back to the restored receipt's set
    (:func:`_restore_tool_entrypoints`).

    Returns the names that could NOT be restored. Never raises: this is the
    last line of defense, and one failed restore must not stop the others.
    """
    failed: list[str] = []
    for record in snapshots:
        source = Path(record.source)
        copy = Path(record.copy)
        if not copy.exists():
            failed.append(record.name)
            sys.stderr.write(
                f"recovery: the copy of '{record.name}' at {copy} is gone; cannot restore it.\n"
            )
            continue
        try:
            forward_entrypoints = _receipt_entrypoints(source)
            if source.exists():
                shutil.rmtree(source)
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(copy, source, symlinks=True)
            _restore_tool_entrypoints(source, forward_entrypoints)
        except OSError as exc:
            failed.append(record.name)
            sys.stderr.write(
                f"recovery: could not restore '{record.name}' to {source} "
                f"({type(exc).__name__}: {exc}).\n"
            )
    return failed


def _receipt_entrypoints(environment: Path) -> frozenset[Path]:
    """The bin-directory paths the uv receipt in ``environment`` says the tool installed.

    Empty when there is no readable receipt: a directory that is not a tool
    environment, or one a failed install left without one.
    """
    try:
        parsed = tomllib.loads((environment / RECEIPT).read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return frozenset()
    entrypoints = parsed.get("tool", {}).get("entrypoints", [])
    if not isinstance(entrypoints, list):
        return frozenset()
    return frozenset(
        Path(entrypoint["install-path"])
        for entrypoint in entrypoints
        if isinstance(entrypoint, dict) and entrypoint.get("install-path")
    )


def _links_into(link: Path, environment: Path) -> bool:
    """Whether ``link`` is a symlink whose target lies inside ``environment``.

    Read off the link itself, not its target: an entrypoint whose environment
    no longer has that script dangles, and it is exactly those that matter. Only
    the directory is resolved; the script it names may itself be a link out.
    """
    if not link.is_symlink():
        return False
    target = Path(os.path.normpath(link.parent / os.readlink(link)))
    return target.parent.resolve().is_relative_to(environment.resolve())


def _remove_unowned_entrypoints(
    environment: Path, bin_dirs: Collection[Path], kept: Collection[Path]
) -> list[Path]:
    """Unlink every symlink in ``bin_dirs`` into ``environment`` that is not in ``kept``; return them."""
    removed: list[Path] = []
    for directory in bin_dirs:
        if not directory.is_dir():
            continue
        for entry in sorted(directory.iterdir()):
            if entry not in kept and _links_into(entry, environment):
                entry.unlink()
                removed.append(entry)
    return removed


def _restore_tool_entrypoints(
    environment: Path, forward_entrypoints: Collection[Path]
) -> None:
    """Put the bin directory's entrypoints into ``environment`` back to what its
    restored receipt lists.

    uv links each entrypoint to ``<environment>/bin/<name>``. The forward
    reinstall unlinked the ones the old receipt listed and linked the new
    tree's; left as they are, an entrypoint the apply added dangles into the
    restored environment until a later reinstall rebuilds its script, and uv
    then refuses to overwrite an executable no receipt owns -- every later
    apply fails. And an entrypoint the old receipt listed is gone, so the
    program resolving it does not start. A no-op for a copy with no receipt
    (not a tool environment).
    """
    restored = _receipt_entrypoints(environment)
    if not restored:
        return
    bin_dirs = {path.parent for path in (*restored, *forward_entrypoints)}
    for stale in _remove_unowned_entrypoints(environment, bin_dirs, restored):
        sys.stderr.write(
            f"recovery: removed {stale}, an entrypoint the rolled-back apply added.\n"
        )
    for entrypoint in sorted(restored):
        script = environment / "bin" / entrypoint.name
        if entrypoint.is_symlink():
            if Path(os.readlink(entrypoint)) == script:
                continue
            if not _links_into(entrypoint, environment):
                sys.stderr.write(
                    f"recovery: {entrypoint} does not link into {environment}; leaving it.\n"
                )
                continue
            entrypoint.unlink()
        elif entrypoint.exists():
            sys.stderr.write(
                f"recovery: {entrypoint} is not a link into {environment}; leaving it.\n"
            )
            continue
        entrypoint.parent.mkdir(parents=True, exist_ok=True)
        entrypoint.symlink_to(script)


def discard_snapshots(repo_root: Path) -> None:
    shutil.rmtree(snapshots_root(repo_root), ignore_errors=True)


# Shared with the build (see tool_env.py's module docstring on why it is vendored here
# rather than imported across trees). Kept as a name in this module because the tests and
# the rest of the file already speak it.
_tool_location = tool_env.tool_location


def _installed_tool_location(
    executable: str, tool_name: str, runner: Runner
) -> tuple[Path, Path] | None:
    """``(tool_dir, bin_dir)`` of the uv tool installation behind ``executable``
    as found on PATH, or ``None`` when there is none to confirm."""
    found = runner.which(executable)
    return _tool_location(Path(found), tool_name) if found is not None else None


# CLEANUP: remove once no supported workspace can still carry a tool install
# left by a pre-minds-v0.4.3 apply (those followed uv's $HOME default instead
# of targeting the installation on PATH) and tool_env.remove_app_tool_installs,
# which the apply also hands these homes, is gone.
def default_sweep_homes() -> list[Path]:
    """The homes a live apply sweeps for stale tool installs: the caller's
    ``$HOME`` (where a pre-minds-v0.4.3 apply left its copy) and the one the
    build installs tools under.

    The build's is ``tool_env``'s literal default, not :func:`tool_env.tool_home`:
    this list feeds a deletion, and ``TOOL_ENV_HOME`` is a test override that
    must not be able to redirect it. Which installation survives the sweep is
    a separate question, answered from ``PATH`` by
    :func:`remove_shadowing_mngr_installs`. The same homes are where an older
    build left the per-app tool installs the apply removes once it has landed.
    """
    homes = [Path(tool_env.DEFAULT_TOOL_HOME)]
    if os.environ.get("HOME"):
        homes.insert(0, Path(os.environ["HOME"]))
    return homes


def remove_shadowing_mngr_installs(runner: Runner, homes: Sequence[Path]) -> list[Path]:
    """Delete stale copies of the mngr tool under ``homes`` that shadow the one
    this apply refreshes.

    A pre-minds-v0.4.3 apply reinstalled the tool wherever uv's default pointed, which at
    runtime is ``$HOME/.local`` rather than the ``/root/.local`` the image was built
    under. That copy sits first on every login shell's PATH (the terminal app, the desktop
    app's ``mngr exec``) and is never refreshed again, so the first release adding a
    dependency breaks every command those shells run while the refreshed copy reports
    success.

    This resolves which installation to keep -- the one behind ``mngr`` on this apply's
    PATH, which is what ``Runner`` is for -- and hands the rest to the shared sweep the
    build also runs. The homes are the caller's, never read from here: the
    apply's tests drive this with a fake ``mngr`` on PATH, and a sweep that
    reached for the real ``/root`` on its own deleted the workspace's live
    install from under the suite that was validating a release.
    """
    canonical = _installed_tool_location(MNGR_EXECUTABLE, MNGR_TOOL_NAME, runner)
    if canonical is None:
        return []
    return tool_env.remove_shadowing_installs(canonical[0], homes, MNGR_TOOL_NAME)


def _pinned_tool_location() -> tuple[Path, Path]:
    """``(tool_dir, bin_dir)`` of the installation the build pins, resolved from
    nothing on this machine.

    This is the same pair ``install_mngr.py`` sets ``UV_TOOL_DIR`` /
    ``UV_TOOL_BIN_DIR`` to, taken from the one module both trees share, so the
    apply's floor cannot drift from the build's target.
    """
    home = tool_env.tool_home()
    return tool_env.tools_dir(home), tool_env.bin_dir(home)


def _uv_tool_env(tool_dir: Path, bin_dir: Path) -> dict[str, str]:
    """This process's environment with uv pointed at one installation: ``UV_TOOL_DIR``
    and ``UV_TOOL_BIN_DIR``, the pair every ``uv tool`` command the apply runs is
    addressed by."""
    env = dict(os.environ)
    env["UV_TOOL_DIR"] = str(tool_dir)
    env["UV_TOOL_BIN_DIR"] = str(bin_dir)
    return env


class ToolDestination(NamedTuple):
    """Where a refresh of one tool installs, and what it says about landing there.

    ``note`` is the line the reinstall writes when the destination is not the
    tool's own installation, and ``None`` when it is -- the ordinary case, which
    has nothing to explain.
    """

    tool_dir: Path
    bin_dir: Path
    note: str | None


def _mngr_refresh_destination(runner: Runner) -> ToolDestination:
    """Where a refresh of the mngr tool installs: the installation behind
    ``mngr`` on PATH when we can confirm which that is, else the one the build
    pins.

    When nothing resolves there is still a right answer, and it is never uv's
    default: the build installs under a pinned home regardless of the ``$HOME``
    it runs beneath, so that is where a reachable copy goes. Falling through to
    uv instead put the tool under ``/home/user/.local`` and exited 0, which the
    apply read as success -- a workspace whose ``mngr`` had been deleted, or an
    old lease that never had a uv-tool ``mngr`` to resolve, updated itself into
    having no ``mngr`` on any PATH at all.
    """
    own = _installed_tool_location(MNGR_EXECUTABLE, MNGR_TOOL_NAME, runner)
    if own is not None:
        return ToolDestination(own[0], own[1], None)
    pinned = _pinned_tool_location()
    return ToolDestination(
        pinned[0],
        pinned[1],
        f"refresh: could not identify the uv tool behind '{MNGR_EXECUTABLE}' "
        f"(not an installed uv tool on PATH); installing '{MNGR_TOOL_NAME}' into "
        f"the build's pinned tool home ({pinned[1]}).\n",
    )


def resolve_tool_destinations(
    plan: ApplyPlan, runner: Runner
) -> dict[str, ToolDestination]:
    """Where each tool ``plan`` reinstalls will land, keyed by tool name: the
    mngr tool, when a backend manifest changed.

    Resolved once and handed to both the snapshot and the reinstall, so the
    environment copied aside is the one the reinstall rebuilds.
    """
    if not plan.backend_manifest:
        return {}
    return {MNGR_TOOL_NAME: _mngr_refresh_destination(runner)}


_GIT_REF_QUERY_KEYS = frozenset({"rev", "tag", "branch"})
_GIT_SUBDIRECTORY_QUERY_KEY = "subdirectory"


def _format_git_url(url: str) -> str:
    """Rewrite a git URL from uv's receipt form into the form ``uv tool install`` accepts.

    Input, as uv writes it into uv-receipt.toml:
    ``https://github.com/imbue-ai/mngr?subdirectory=libs%2Fmngr&rev=v0.2.17``
    Output, as ``uv tool install`` reads it back:
    ``https://github.com/imbue-ai/mngr@v0.2.17#subdirectory=libs/mngr``
    """
    parsed = urlsplit(url)
    params = parse_qsl(parsed.query, keep_blank_values=True)
    ref = next((value for key, value in params if key in _GIT_REF_QUERY_KEYS), None)
    subdirectory = next(
        (value for key, value in params if key == _GIT_SUBDIRECTORY_QUERY_KEY), None
    )
    if ref is None and subdirectory is None:
        return url
    # uv only honors "@<ref>" directly after the path; anywhere else it is silently
    # ignored and the default branch is installed, e.g. "repo?foo=bar@v0.2.17" ignores @v0.2.17.
    path = parsed.path if ref is None else f"{parsed.path}@{ref}"
    rewritten = [
        (key, value)
        for key, value in params
        if key not in _GIT_REF_QUERY_KEYS and key != _GIT_SUBDIRECTORY_QUERY_KEY
    ]
    subdirectory_fragment = (
        "" if subdirectory is None else f"{_GIT_SUBDIRECTORY_QUERY_KEY}={subdirectory}"
    )
    fragment = "&".join(
        part for part in (parsed.fragment, subdirectory_fragment) if part
    )
    return urlunsplit(
        (parsed.scheme, parsed.netloc, path, urlencode(rewritten), fragment)
    )


_MNGR_SUBDIRECTORY = Path("libs/mngr")


@dataclass(frozen=True)
class _GitPin:
    """mngr comes from a git repo at a fixed commit."""

    git_url: str
    rev: str

    def requirement(self, package: str, subdirectory: str) -> str:
        return f"{package} @ git+{self.git_url}@{self.rev}#subdirectory={subdirectory}"


def _mngr_source(repo_root: Path) -> _GitPin | None:
    """Where the merged tree's pyproject.toml says ``imbue-mngr`` comes from.

    ``[tool.uv.sources]`` gives it as a git commit
    (``{ git = "...", rev = "<commit>", subdirectory = "libs/mngr" }``).

    ``None`` when the source cannot be read; callers degrade to a warning because this
    also runs on the rollback path, where a raised error would escape the apply's
    last line of defense.
    """
    pyproject = repo_root / PYPROJECT_PATH
    try:
        source = (
            tomllib.loads(pyproject.read_text())
            .get("tool", {})
            .get("uv", {})
            .get("sources", {})
            .get(MNGR_TOOL_NAME)
        )
    except (OSError, tomllib.TOMLDecodeError):
        return None
    if not isinstance(source, dict):
        return None
    if "git" in source and "rev" in source:
        return _GitPin(git_url=str(source["git"]), rev=str(source["rev"]))
    return None


def _mngr_base_arguments(repo_root: Path) -> list[str]:
    """The positional arguments that reinstall the mngr tool from the merged tree's source."""
    source = _mngr_source(repo_root)
    if source is None:
        raise ApplyFailed(
            f"{PYPROJECT_PATH} does not give {MNGR_TOOL_NAME} a source in [tool.uv.sources] "
            '(expected { git = "...", rev = "<commit>", subdirectory = "libs/mngr" }); '
            "the mngr tool cannot be re-resolved without it"
        )
    return [source.requirement(MNGR_TOOL_NAME, _MNGR_SUBDIRECTORY.as_posix())]


def _plugin_extra(source: _GitPin, package: str, subdirectory: str) -> list[str]:
    """The ``--with`` pair that adds one manifest plugin from ``source``."""
    return ["--with", source.requirement(package, subdirectory)]


def _tool_extras(tool_name: str, tool_dir: Path) -> list[str]:
    """Return the ``--with``/``--with-editable`` args a tool was installed with.

    A ``uv tool install --reinstall`` rebuilds the environment from the base
    package alone, dropping every extra -- for the mngr tool those extras *are*
    its plugins. uv records them in the tool's receipt; read them back rather
    than keeping a second copy of the plugin list to drift.

    ``tool_dir`` is the directory this install is about to write to, so the
    receipt read is the one already there. Asking ``uv tool dir`` instead would
    answer for ``$HOME``, which is the directory being overridden.
    """
    receipt = tool_dir / tool_name / RECEIPT
    try:
        parsed = tomllib.loads(receipt.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        if receipt.is_file():
            _warn_extras_lost(tool_name, f"{receipt} is unreadable ({exc})")
        return []
    extras: list[str] = []
    for requirement in parsed.get("tool", {}).get("requirements", []):
        name = requirement.get("name", "")
        if _canonical(name) == _canonical(tool_name):
            continue  # the base package, which we re-pin to the commit pyproject.toml gives it
        editable = requirement.get("editable") or requirement.get("directory")
        if editable:
            # uv installs an editable from its ``pyproject.toml``; a receipt naming a path
            # the merged tree no longer has one at is dropped, and the manifest supplies
            # that package instead. A directory alone is not enough: a deleted project
            # leaves its gitignored ``__pycache__`` behind, so the path still resolves.
            if (Path(editable) / PYPROJECT_PATH).is_file():
                extras.extend(["--with-editable", editable])
        elif requirement.get("git"):
            extras.extend(
                ["--with", f"{name} @ git+{_format_git_url(requirement['git'])}"]
            )
        elif requirement.get("specifier"):
            extras.extend(["--with", f"{name}{requirement['specifier']}"])
        else:
            extras.extend(["--with", name])
    return extras


def _manifest_extras(plugin_key: str, repo_root: Path) -> list[str]:
    """The ``--with``/``--with-editable`` args ``PLUGIN_MANIFEST_PATH`` assigns to ``plugin_key``, from the merged tree's mngr source.

    ``plugin_key`` is how the plugin table names the tool: ``mngr`` for the mngr
    tool. Empty for a tree that
    predates the manifest (a rollback re-refreshes the restored tree, and the
    receipt alone was that tree's whole answer).

    A manifest that will not parse, or an entry that is not a table naming a
    ``path``, degrades to a warning rather than raising: this also runs on the
    rollback path, from ``_recover_running_state``, which catches only
    ``ApplyFailed`` and ``OSError`` -- so a ``TOMLDecodeError`` here would
    escape the apply's last line of defense and leave a live marker, an
    unrestored environment and no emergency record.
    """
    manifest_path = repo_root / PLUGIN_MANIFEST_PATH
    if not manifest_path.is_file():
        return []
    try:
        manifest = tomllib.loads(manifest_path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        _warn_manifest_unread(manifest_path, f"it could not be read ({exc})")
        return []
    entries = manifest.get("plugins", [])
    if not isinstance(entries, list):
        _warn_manifest_unread(
            manifest_path, "its 'plugins' key is not a list of tables"
        )
        return []
    source = _mngr_source(repo_root)
    if source is None:
        _warn_manifest_unread(
            manifest_path, f"{PYPROJECT_PATH} does not give {MNGR_TOOL_NAME} a source"
        )
        return []
    extras: list[str] = []
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not entry.get("package")
            or not entry.get("subdirectory")
        ):
            _warn_manifest_unread(
                manifest_path, "it lists a plugin with no package or subdirectory"
            )
            continue
        if plugin_key in entry.get("tools", []):
            extras.extend(
                _plugin_extra(source, str(entry["package"]), str(entry["subdirectory"]))
            )
    return extras


def _warn_manifest_unread(manifest_path: Path, why: str) -> None:
    """Say that the merged tree's plugin manifest was skipped, and what that costs.

    Deliberately not :func:`_warn_extras_lost`: the receipt is still readable
    here, so the reinstall keeps every plugin the tool already had. What is lost
    is narrower -- a plugin this release *adds* -- and saying "base package
    alone" would send an operator looking for a breakage that has not happened.
    """
    sys.stderr.write(
        f"refresh: skipping the plugin manifest at {manifest_path} ({why}); the mngr "
        "tool keeps the plugins its receipt already names, but any plugin this release "
        "adds will not be registered.\n"
    )


def _extra_key(flag: str, target: str) -> str:
    """What makes two extras the same package: its name, from a ``--with`` requirement or
    an editable path's ``pyproject.toml``; the path itself when that has no name."""
    if flag == "--with":
        for separator in (" @ ", "==", ">=", "<=", "~=", "!=", ">", "<", ";", "["):
            if separator in target:
                return _canonical(target.split(separator, 1)[0].strip())
        return _canonical(target.strip())
    try:
        name = (
            tomllib.loads((Path(target) / PYPROJECT_PATH).read_text())
            .get("project", {})
            .get("name")
        )
    except (OSError, tomllib.TOMLDecodeError):
        name = None
    return _canonical(name) if isinstance(name, str) and name else target


def _merge_extras(*extra_lists: list[str]) -> list[str]:
    """Concatenate ``--with``/``--with-editable`` pairs, keeping the first of each package.

    Order the lists so the one that should win comes first: the merged tree's manifest
    carries the new pin, the receipt the old one, and both name the same plugins.
    """
    merged: list[str] = []
    seen: set[str] = set()
    for extras in extra_lists:
        for flag, target in zip(extras[::2], extras[1::2]):
            key = _extra_key(flag, target)
            if key in seen:
                continue
            seen.add(key)
            merged.extend([flag, target])
    return merged


def _warn_extras_lost(tool_name: str, why: str) -> None:
    sys.stderr.write(
        f"refresh: cannot read what '{tool_name}' was installed with ({why}); "
        "reinstalling from the base package alone, which drops any plugins it "
        "had registered.\n"
    )


def _canonical(name: str) -> str:
    """Normalize a package name the way packaging does, for comparison."""
    return name.replace("_", "-").lower()


def _run_with_public_git_fallback(
    runner: Runner,
    argv: Sequence[str],
    repo_root: Path,
    label: str,
    *,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Run ``run_checked`` and, on failure while global git config rewrites ``https://github.com/``
    through a latchkey gateway, retry once with the gateway sections stripped so public pins
    (``imbue-ai/mngr``) succeed even when the user's GitHub credential is invalid."""
    try:
        return run_checked(
            runner,
            argv,
            repo_root,
            label,
            env=dict(env) if env is not None else None,
            timeout=timeout,
        )
    except ApplyFailed as first_error:
        with without_gateway_git_config(env) as direct_env:
            if direct_env is None:
                raise
            sys.stderr.write(
                f"note: `{label}` failed while a latchkey gateway git rewrite is active "
                f"({first_error.headline()}); retrying directly without the gateway rewrite.\n"
            )
            return run_checked(
                runner,
                argv,
                repo_root,
                label,
                env=direct_env,
                timeout=timeout,
            )


def _reinstall_tool(
    tool_name: str,
    base: list[str],
    plugin_key: str,
    repo_root: Path,
    runner: Runner,
    expend: ExpendWrapper,
    destination: ToolDestination,
    timeout: float | None = None,
) -> None:
    """Re-resolve ``tool_name`` into ``destination`` from ``base`` -- a single git
    requirement for the pinned mngr -- keeping the extras it was installed with and
    adding the merged tree's own plugin manifest (the plugins it assigns to
    ``plugin_key``).

    ``expend`` gates the expendable tag: a forward install may be shed (the
    rollback restores the tool-environment snapshot), a recovery install must
    keep the orchestrator's protection (``keep_protected``).
    """
    if destination.note is not None:
        sys.stderr.write(destination.note)
    # uv unlinks only the entrypoints the existing receipt lists before it relinks,
    # and refuses one that exists and no receipt owns. A link into this tool's own
    # environment that its receipt does not list is what a rollback made before
    # :func:`_restore_tool_entrypoints` left behind: it dangles until the reinstall
    # rebuilds its script, then fails the install. It can only be this tool's.
    environment = destination.tool_dir / tool_name
    for stale in _remove_unowned_entrypoints(
        environment, [destination.bin_dir], _receipt_entrypoints(environment)
    ):
        sys.stderr.write(
            f"refresh: removed {stale}, an entrypoint into '{tool_name}' its receipt "
            "does not list (left by an earlier rollback).\n"
        )
    env = _uv_tool_env(destination.tool_dir, destination.bin_dir)
    argv = [
        "uv",
        "tool",
        "install",
        *base,
        *_merge_extras(
            _manifest_extras(plugin_key, repo_root),
            _tool_extras(tool_name, destination.tool_dir),
        ),
        "--reinstall",
    ]
    _run_with_public_git_fallback(
        runner,
        expend(argv),
        repo_root,
        f"uv tool install {tool_name} --reinstall",
        env=env,
        timeout=timeout,
    )


def _fetch_mngr_assets(
    repo_root: Path,
    runner: Runner,
    expend: ExpendWrapper,
    timeout: float | None = None,
) -> None:
    """Fetch the files the pin carries that no package does, into ``system/vendor/mngr-assets``.

    The frontends' ``prebuild`` runs this too, but an apply that installs a worker's
    bundle builds no frontend, and ``docs/system/style_guide.md`` is a symlink into the
    fetched tree. A no-op when the marker already names this pin. Absent in a tree that
    predates the script, which a rollback can restore.
    """
    script = repo_root / MNGR_ASSETS_SCRIPT
    if not script.is_file():
        return
    _run_with_public_git_fallback(
        runner,
        expend(["bash", str(script)]),
        repo_root,
        f"bash {MNGR_ASSETS_SCRIPT}",
        timeout=timeout,
    )


def refresh_backend_dependencies(
    repo_root: Path,
    runner: Runner,
    expend: ExpendWrapper,
    destinations: Mapping[str, ToolDestination],
    timeout: float | None = None,
    is_mngr_source_required: bool = True,
    environment: Path | None = None,
) -> None:
    """Re-resolve the two shared backend environments from the current tree,
    mirroring ``build_workspace.sh``: the ``mngr`` tool from the source
    pyproject.toml gives it, the assets that pin carries, and the workspace venv
    (``uv sync``, into ``environment`` when the apply swaps in a fresh target; see
    :func:`sync_workspace_venv`). ``timeout`` bounds each (the forward apply's budget;
    recovery passes none).

    ``is_mngr_source_required`` is the recovery path's opt-out: a tree restored from
    before the pin gives ``imbue-mngr`` a source this cannot re-resolve, and the
    snapshot that tree was running is still installed, so warn and keep it rather than
    abandoning the recovery."""
    if is_mngr_source_required or _mngr_source(repo_root) is not None:
        _reinstall_tool(
            MNGR_TOOL_NAME,
            _mngr_base_arguments(repo_root),
            MNGR_PLUGIN_KEY,
            repo_root,
            runner,
            expend,
            destinations[MNGR_TOOL_NAME],
            timeout,
        )
    else:
        sys.stderr.write(
            f"refresh: {PYPROJECT_PATH} does not give {MNGR_TOOL_NAME} a source this can "
            "re-resolve; keeping the mngr tool the restored tree was running.\n"
        )
    sync_workspace_venv(repo_root, runner, expend, timeout, environment)
    _fetch_mngr_assets(repo_root, runner, expend, timeout)


def _link_runner(runner: Runner) -> venv_links.Run:
    def run(command: Sequence[str], /, *, cwd: Path) -> venv_links.Completed:
        return runner.run(
            list(command), cwd=str(cwd), capture_output=True, text=True, check=False
        )

    return run


def _venvs_root(repo_root: Path, runner: Runner) -> Path:
    return venv_links.venvs_root(
        venv_links.uv_cache_dir(_link_runner(runner), repo_root)
    )


def sync_changed_user_packages(
    repo_root: Path,
    paths: Sequence[str],
    runner: Runner,
    expend: ExpendWrapper,
    timeout: float | None = None,
) -> list[str]:
    """Sync, in place, every user package whose ``pyproject.toml`` or ``uv.lock`` the merge
    changed (a migration or a relock); returns the ones whose sync failed.

    A user package is a standalone project, so its venv is its own: a failure is reported
    and stops only that package, never the apply. Its program's own sync at start covers
    the rest, a rollback's restored tree included.
    """
    changed = sorted(
        {
            package
            for package in user_packages.user_packages(repo_root)
            for path in paths
            if path in (f"{package}/pyproject.toml", f"{package}/uv.lock")
        }
    )
    if not changed:
        return []
    failed: list[str] = []
    for package in changed:
        try:
            venv_links.ensure_link(
                repo_root / package,
                _venvs_root(repo_root, runner),
                venv_links.PROJECT_SYNC,
                _link_runner(runner),
            )
            _run_with_public_git_fallback(
                runner,
                expend(["uv", "sync", "--locked", "--project", package]),
                repo_root,
                f"uv sync --locked --project {package}",
                timeout=timeout,
            )
        except (ApplyFailed, OSError, RuntimeError) as exc:
            failed.append(package)
            sys.stderr.write(
                f"warning: {package}: {exc}; its program fails to start until it is "
                "fixed, and nothing else is affected.\n"
            )
    return failed


# Where a real ``.venv`` directory waits while the link that replaces it is proved.
VENV_ASIDE_NAME = ".venv-previous"


def begin_venv_swap(
    repo_root: Path, runner: Runner, existing: VenvSwap | None
) -> VenvSwap:
    """A fresh target for the merged tree's venv, held by this process with the one
    ``.venv`` names now, so no sweep removes either before the apply settles.

    ``existing`` is a resumed apply's swap, reused while its target is still there.
    """
    root = _venvs_root(repo_root, runner)
    pid = os.getpid()
    if existing is not None and Path(existing.new).is_dir():
        venv_links.hold(Path(existing.new), pid)
        if existing.previous is not None:
            venv_links.hold(Path(existing.previous), pid)
        return existing
    link = repo_root / venv_links.VENV_NAME
    previous: str | None = None
    aside: str | None = None
    if link.is_symlink():
        resolved = os.path.realpath(link)
        if os.path.isdir(resolved):
            previous = resolved
            venv_links.hold(Path(resolved), pid)
    elif link.is_dir():
        aside = str(repo_root / VENV_ASIDE_NAME)
    new = venv_links.fresh_target(root, repo_root, pid)
    venv_links.sweep(root)
    venv_links.check_same_filesystem(
        root, venv_links.uv_cache_dir(_link_runner(runner), repo_root)
    )
    return VenvSwap(previous=previous, new=str(new), aside=aside)


def switch_venv(repo_root: Path, swap: VenvSwap) -> None:
    """Point ``.venv`` at the swap's new target, moving a real ``.venv`` aside first."""
    link = repo_root / venv_links.VENV_NAME
    if swap.aside is not None and link.is_dir() and not link.is_symlink():
        aside = Path(swap.aside)
        if aside.exists():
            shutil.rmtree(aside)
        os.rename(link, aside)
    venv_links.switch_link(repo_root, Path(swap.new))


def undo_venv_swap(repo_root: Path, swap: VenvSwap) -> bool:
    """Put back the venv the apply began with and delete the new target. Returns whether
    that venv is in place; when it is not, the caller re-syncs one for the restored tree.
    """
    link = repo_root / venv_links.VENV_NAME
    restored = False
    try:
        if swap.aside is not None and Path(swap.aside).is_dir():
            if link.is_symlink():
                link.unlink()
            if not link.exists():
                os.rename(swap.aside, link)
            restored = True
        elif swap.previous is not None and Path(swap.previous).is_dir():
            venv_links.switch_link(repo_root, Path(swap.previous))
            venv_links.hold(Path(swap.previous), None)
            restored = True
    except OSError as exc:
        sys.stderr.write(f"recovery: could not put the previous venv back ({exc}).\n")
    if os.path.realpath(link) != os.path.realpath(swap.new):
        venv_links.remove_target(Path(swap.new))
    return restored


def finish_venv_swap(swap: VenvSwap) -> None:
    """Delete what the swap replaced, once the merged tree is live and healthy."""
    if swap.aside is not None:
        shutil.rmtree(swap.aside, ignore_errors=True)
    if (
        swap.previous is not None
        and venv_links.read_owner(Path(swap.previous)) is not None
    ):
        venv_links.remove_target(Path(swap.previous))
    venv_links.hold(Path(swap.new), None)


def sync_workspace_venv(
    repo_root: Path,
    runner: Runner,
    expend: ExpendWrapper,
    timeout: float | None = None,
    environment: Path | None = None,
) -> None:
    """Re-sync the workspace venv every app runs from to the current tree, as
    ``build_workspace.sh`` does.

    ``environment`` is a fresh target to sync into instead of the one ``.venv`` links
    to. It is named by its real path, so the console scripts' ``#!`` lines name it too
    and run from it before and after the link is switched to it. Without one the sync
    goes through ``.venv``, after making sure a link has a target to sync into; a real
    ``.venv`` directory is synced as it is.
    """
    env: dict[str, str] | None = None
    link = repo_root / venv_links.VENV_NAME
    if environment is not None:
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(environment)}
    elif link.is_symlink() or not link.exists():
        venv_links.ensure_link(
            repo_root,
            _venvs_root(repo_root, runner),
            venv_links.ROOT_SYNC,
            _link_runner(runner),
        )
    _run_with_public_git_fallback(
        runner,
        expend(["uv", "sync", "--all-packages", "--frozen"]),
        repo_root,
        "uv sync --all-packages --frozen",
        env=env,
        timeout=timeout,
    )
