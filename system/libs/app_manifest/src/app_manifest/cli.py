import json
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import assert_never

import click
from pydantic import Field

from app_manifest.critical_reach import find_critical_reach
from app_manifest.critical_reach import find_critical_reach_for_diff
from app_manifest.critical_reach import render_critical_reach
from app_manifest.errors import AppManifestError
from app_manifest.frontends import InstallAction
from app_manifest.frontends import ensure_frontends
from app_manifest.hardening import HardenOperation
from app_manifest.hardening import PASS_OPERATIONS
from app_manifest.hardening import compute_hardening_status
from app_manifest.hardening import describe_hardening_status
from app_manifest.hardening import mark_hardened
from app_manifest.hardening import render_hardening_status
from app_manifest.manifest import ManifestReadMode
from app_manifest.manifest import load_manifest
from app_manifest.primitives import ReferenceNote
from app_manifest.primitives import ReferencePath
from app_manifest.primitives import RepoRelativePath
from app_manifest.scope import CreationScope
from app_manifest.scope import ManifestReferenceMatch
from app_manifest.scope import compute_app_scope
from app_manifest.scope import compute_pass_scope
from app_manifest.scope import compute_skill_scope
from app_manifest.scope import find_referencing_manifests
from app_manifest.scope import parse_creation_spec
from app_manifest.scope import read_pass_scope_file
from app_manifest.scope import render_pass_scope_file
from app_manifest.scope import render_scope_file
from app_manifest.scope import with_diff_against_base
from app_manifest.selection import render_selection
from app_manifest.selection import render_selection_json
from app_manifest.selection import select_tests_for_diff
from app_manifest.selection import select_tests_for_pass_scope
from app_manifest.selection import select_tests_for_paths
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr


class ReferenceLookupRow(FrozenModel):
    """One line of ``app-manifest references --for-path``: an app that claims the target."""

    app: NonEmptyStr = Field(description="The claiming app's registered name")
    manifest: RepoRelativePath = Field(description="That app's manifest")
    path: ReferencePath = Field(
        description="The entry that covers the target: a reference of the app's, the link to a skill it "
        "carries, or that skill's directory inside the app"
    )
    note: ReferenceNote | None = Field(description="The note written on that entry")


# Every command reads the same tree, so they share one option. The footprint commands
# default an absent root to the current directory; validate-manifest leaves it unresolved,
# because there "no root" is a meaningful third state.
_repo_root_option = click.option(
    "--repo-root",
    "repo_root",
    type=click.Path(path_type=Path),
    default=None,
    help="The repo root every path is relative to (default: the current directory, "
    "except for validate-manifest, which derives it from the manifest's own location).",
)


def _resolved_repo_root(repo_root: Path | None) -> Path:
    return (repo_root if repo_root is not None else Path.cwd()).resolve()


@click.group()
def app_manifest_cli() -> None:
    """Inspect and validate workspace app manifests."""


@app_manifest_cli.command("validate-manifest")
@click.argument("manifest_path", type=click.Path(path_type=Path))
@_repo_root_option
def validate_manifest(manifest_path: Path, repo_root: Path | None) -> None:
    """Validate an app.toml (and that the icon it names exists); exit non-zero with the reason otherwise.

    Without --repo-root the reference location checks run against the root a manifest at
    ``system/apps/<package>/app.toml`` implies, and are skipped for a manifest anywhere else.
    A key the manifest schema does not declare fails the check.
    """
    try:
        manifest = load_manifest(manifest_path, repo_root=repo_root, mode=ManifestReadMode.STRICT)
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    click.echo(f"ok: {manifest.name} ({manifest.display_name})")


@app_manifest_cli.command("footprint")
@click.argument("manifest_path", type=click.Path(path_type=Path), required=False)
@click.option(
    "--for-path",
    "for_path",
    default=None,
    help="Compute a skill footprint for this repo-root-relative path instead of an app's manifest. "
    "A skill an app carries is part of that app, so the link to it in the skills directory is refused.",
)
@_repo_root_option
@click.option(
    "--diff-base",
    "diff_base",
    default=None,
    help="A git ref to diff against; the scope file then splits the changes into those inside "
    "and outside the footprint.",
)
@click.option(
    "--diff-ref",
    "diff_ref",
    default=None,
    help="The ref the diff runs to (default HEAD); only meaningful with --diff-base.",
)
@click.option(
    "--out",
    "out_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Write the scope file here (parent directories are created); default: stdout.",
)
def footprint(
    manifest_path: Path | None,
    for_path: str | None,
    repo_root: Path | None,
    diff_base: str | None,
    diff_ref: str | None,
    out_path: Path | None,
) -> None:
    """Write the scope file for one creation: its own paths, its wiring, and what it references.

    An app with a record under system/config/apps is read from that record: its references are the
    record's, its manifest's [[references]] and [wiring] are not read, and its [scope] exclude
    globs are relative to the app's own directory.
    """
    if manifest_path is not None and for_path is not None:
        raise click.UsageError("pass either a manifest path or --for-path, not both")
    if diff_ref is not None and diff_base is None:
        raise click.UsageError("--diff-ref only says where a --diff-base diff runs to; pass both")
    resolved_repo_root = _resolved_repo_root(repo_root)
    try:
        if manifest_path is not None:
            scope = _app_scope(resolved_repo_root, manifest_path)
        elif for_path is not None:
            scope = compute_skill_scope(resolved_repo_root, RepoRelativePath(for_path))
        else:
            raise click.UsageError("pass either a manifest path or --for-path")
        if diff_base is not None:
            scope = with_diff_against_base(
                scope, resolved_repo_root, diff_base, diff_ref if diff_ref is not None else "HEAD"
            )
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    _emit_scope_file(scope, out_path)


def _app_scope(repo_root: Path, manifest_path: Path) -> CreationScope:
    resolved_manifest_path = manifest_path if manifest_path.is_absolute() else repo_root / manifest_path
    manifest = load_manifest(resolved_manifest_path, repo_root=repo_root)
    return compute_app_scope(repo_root, resolved_manifest_path, manifest)


@app_manifest_cli.command("pass-scope")
@click.option(
    "--creation",
    "creation_specs",
    multiple=True,
    required=True,
    help="A creation the pass covers, as <type>:<name> (repeatable): app:<registered name or package>, "
    "skill:<directory>, service:<package>, or shared:<path under .agents/shared>. A skill an app "
    "carries in its own directory names that app.",
)
@_repo_root_option
@click.option(
    "--diff-base",
    "diff_base",
    default=None,
    help="A git ref to diff against; the file then splits the changes into those some creation's "
    "footprint accounts for and those none does.",
)
@click.option(
    "--diff-ref",
    "diff_ref",
    default=None,
    help="The ref the diff runs to (default HEAD); only meaningful with --diff-base.",
)
@click.option(
    "--lead-ref",
    "lead_ref",
    default=None,
    help="The lead's branch or commit; the pass's own changes are then what the ref changes since "
    "the newest commit of the lead's first-parent history it holds, every file of the branch's own "
    "commits, and every file of a commit on the lead's line between the diff base and that one "
    "that touched a footprint, and a changed file that is neither in a footprint nor the pass's "
    "own is other work. Only meaningful with --diff-base.",
)
@click.option(
    "--out",
    "out_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Write the pass scope file here (parent directories are created); default: stdout.",
)
def pass_scope(
    creation_specs: tuple[str, ...],
    repo_root: Path | None,
    diff_base: str | None,
    diff_ref: str | None,
    lead_ref: str | None,
    out_path: Path | None,
) -> None:
    """Write the scope file for a harden pass: every creation's footprint, and the diff against all of them."""
    if diff_ref is not None and diff_base is None:
        raise click.UsageError("--diff-ref only says where a --diff-base diff runs to; pass both")
    if lead_ref is not None and diff_base is None:
        raise click.UsageError("--lead-ref only says whose work a --diff-base diff holds; pass both")
    try:
        scope = compute_pass_scope(
            _resolved_repo_root(repo_root),
            [parse_creation_spec(spec) for spec in creation_specs],
            diff_base,
            diff_ref if diff_ref is not None else "HEAD",
            lead_ref,
        )
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    _emit_rendered(render_pass_scope_file(scope), out_path)


def _emit_scope_file(scope: CreationScope, out_path: Path | None) -> None:
    _emit_rendered(render_scope_file(scope), out_path)


def _emit_rendered(rendered: str, out_path: Path | None) -> None:
    if out_path is None:
        click.echo(rendered, nl=False)
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8")
    click.echo(f"wrote {out_path}")


@app_manifest_cli.command("references")
@click.option(
    "--for-path",
    "for_path",
    required=True,
    help="The repo-root-relative path to look up; one JSON object per referencing app is printed.",
)
@_repo_root_option
def references(for_path: str, repo_root: Path | None) -> None:
    """Print every app that claims this path; nothing at all when none does.

    An app claims a path its references list (a built-in app's manifest, a user app's record), and
    a user app claims each skill it carries, by its link under .agents/skills or by its real
    directory inside the app.
    """
    resolved_repo_root = _resolved_repo_root(repo_root)
    try:
        matches = find_referencing_manifests(resolved_repo_root, RepoRelativePath(for_path))
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    for match in matches:
        row = _lookup_row(resolved_repo_root, match)
        click.echo(json.dumps(row.model_dump(mode="json")))


def _lookup_row(repo_root: Path, match: ManifestReferenceMatch) -> ReferenceLookupRow:
    return ReferenceLookupRow(
        app=NonEmptyStr(match.manifest.name),
        manifest=RepoRelativePath(match.manifest_path.resolve().relative_to(repo_root).as_posix()),
        path=match.reference.path,
        note=match.reference.note,
    )


@app_manifest_cli.command("select-tests")
@_repo_root_option
@click.option(
    "--diff-base",
    "diff_base",
    default=None,
    help="A git ref; the changed paths are what the ref changed since it forked from this one. "
    "With --path, only the revision a changed uv.lock is compared against.",
)
@click.option(
    "--diff-ref",
    "diff_ref",
    default=None,
    help="The ref the diff runs to (default HEAD); only meaningful with --diff-base.",
)
@click.option(
    "--path",
    "paths",
    multiple=True,
    help="A changed repo-root-relative path (repeatable), instead of a diff.",
)
@click.option(
    "--scope-file",
    "scope_file",
    type=click.Path(path_type=Path),
    default=None,
    help="A harden pass's scope file, written by pass-scope with --diff-base and --lead-ref: the "
    "change is what its footprints account for and what the pass itself changed, not the other "
    "work in its diff, though the lead's work the branch merged in runs the suites of the pass's "
    "creations it reaches. Instead of a diff or paths.",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"]),
    default="text",
    help="Shell lines with a comment on each (default), or the selection as JSON.",
)
def select_tests(
    repo_root: Path | None,
    diff_base: str | None,
    diff_ref: str | None,
    paths: tuple[str, ...],
    scope_file: Path | None,
    output_format: str,
) -> None:
    """Print the test commands a change calls for, in the order to run them."""
    if scope_file is not None and (diff_base is not None or diff_ref is not None or paths):
        raise click.UsageError("--scope-file names the change on its own; drop --diff-base, --diff-ref and --path")
    if diff_ref is not None and (diff_base is None or paths):
        raise click.UsageError("--diff-ref only says where a --diff-base diff runs to")
    if scope_file is None and not paths and diff_base is None:
        raise click.UsageError("pass --diff-base, the changed paths with --path, or a pass's --scope-file")
    resolved_repo_root = _resolved_repo_root(repo_root)
    try:
        if scope_file is not None:
            selection = select_tests_for_pass_scope(resolved_repo_root, read_pass_scope_file(scope_file))
        elif paths:
            selection = select_tests_for_paths(resolved_repo_root, paths, diff_base)
        else:
            assert diff_base is not None
            selection = select_tests_for_diff(
                resolved_repo_root, diff_base, diff_ref if diff_ref is not None else "HEAD"
            )
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    rendered = render_selection_json(selection) if output_format == "json" else render_selection(selection)
    click.echo(rendered, nl=False)


@app_manifest_cli.command("critical-reach")
@click.argument("paths", nargs=-1)
@_repo_root_option
@click.option(
    "--diff-base",
    "diff_base",
    default=None,
    help="A git ref; the changed paths are what the ref changed since it forked from this one, instead of PATHS.",
)
@click.option(
    "--diff-ref",
    "diff_ref",
    default=None,
    help="The ref the diff runs to (default HEAD); only meaningful with --diff-base.",
)
def critical_reach(
    paths: tuple[str, ...], repo_root: Path | None, diff_base: str | None, diff_ref: str | None
) -> None:
    """Print each critical app that a change to PATHS (repo-root-relative files or directories) reaches.

    One line per app and what of it the change touched, `<app> <- <path> (<how>)`, judged by the
    tree at the repo root; nothing at all when the change reaches no critical app. `<app>` is
    the app's registered name, which its editing lease is named after. A path that is not
    repo-root-relative fails the command.
    """
    if paths and diff_base is not None:
        raise click.UsageError("pass either PATHS or --diff-base, not both")
    if diff_ref is not None and diff_base is None:
        raise click.UsageError("--diff-ref only says where a --diff-base diff runs to; pass both")
    if not paths and diff_base is None:
        raise click.UsageError("pass the changed PATHS, or --diff-base")
    resolved_repo_root = _resolved_repo_root(repo_root)
    try:
        if diff_base is not None:
            reaches = find_critical_reach_for_diff(
                resolved_repo_root, diff_base, diff_ref if diff_ref is not None else "HEAD"
            )
        else:
            reaches = find_critical_reach(resolved_repo_root, paths)
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    click.echo(render_critical_reach(reaches), nl=False)


@app_manifest_cli.command("ensure-frontends")
@_repo_root_option
def ensure_frontends_command(repo_root: Path | None) -> None:
    """Install the npm workspace and build its bundles, doing only what is out of date.

    An install that matches the lockfile is kept; in a worktree whose own does not, the install of the
    checkout it was made from is linked in when that one matches, and otherwise ``npm ci`` runs. The build
    runs when any bundle was built from other sources than the tree holds.
    """
    resolved_repo_root = _resolved_repo_root(repo_root)
    try:
        preparation = ensure_frontends(resolved_repo_root)
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    match preparation.install:
        case InstallAction.ALREADY_CURRENT:
            click.echo("install: already matches the lockfile")
        case InstallAction.LINKED:
            click.echo(f"install: linked from {preparation.linked_from}, whose install matches the lockfile")
        case InstallAction.INSTALLED:
            click.echo("install: ran npm ci")
        case _ as unreachable:
            assert_never(unreachable)
    if preparation.rebuilt_packages:
        click.echo(f"build: ran npm run build, for {', '.join(preparation.rebuilt_packages)}")
    else:
        click.echo("build: every bundle is built from the tree's sources")


@app_manifest_cli.command("harden-status")
@_repo_root_option
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"]),
    default="text",
    help="A line per pass and creation (default), or the status as JSON.",
)
def harden_status(repo_root: Path | None, output_format: str) -> None:
    """Print the harden passes this workspace still owes, oldest unhardened change first.

    A pass covers the creations whose footprints share a path. A creation is owed one when it
    has no marker, or when its footprint has unsaved work or a commit after its marker's that an
    update did not make. Covered: the apps the workspace built, the installed apps it modified,
    the services and skills it created, and what the template came with that it has changed.
    """
    try:
        status = compute_hardening_status(_resolved_repo_root(repo_root))
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    rendered = render_hardening_status(status) if output_format == "json" else describe_hardening_status(status)
    click.echo(rendered, nl=False)


@app_manifest_cli.command("mark-hardened")
@click.argument("creation_specs", nargs=-1, required=True)
@_repo_root_option
@click.option(
    "--commit",
    "commit",
    default="HEAD",
    help="The commit the creations were hardened at (default HEAD: the merge of the pass that just landed).",
)
@click.option(
    "--operation",
    "operation",
    type=click.Choice([operation.value for operation in PASS_OPERATIONS]),
    required=True,
    help="The operation of the harden pass that covered them.",
)
def mark_hardened_command(
    creation_specs: tuple[str, ...], repo_root: Path | None, commit: str, operation: str
) -> None:
    """Record that each CREATION (<type>:<name>) is hardened at a commit, in a marker under data/.state/hardening/.

    A shared script or reference keeps no marker and is skipped.
    """
    resolved_repo_root = _resolved_repo_root(repo_root)
    try:
        written = mark_hardened(
            resolved_repo_root,
            [parse_creation_spec(spec) for spec in creation_specs],
            commit,
            HardenOperation(operation),
            datetime.now(tz=timezone.utc),
        )
    except AppManifestError as e:
        raise click.ClickException(str(e)) from e
    for path in written:
        click.echo(f"wrote {path.relative_to(resolved_repo_root)}")


def main() -> None:
    app_manifest_cli()
