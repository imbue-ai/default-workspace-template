"""Assemble a clean, shareable template snapshot on the template base, then commit it.

Run by the background worker `publish-template` dispatches, from the worker's own git
worktree (cwd = that worktree's root), in the publishing workspace's environment:

    uv run --no-sync --project /home/user/workspace \\
        /home/user/workspace/.agents/skills/publish-template/python/publish_template_skill/build_template.py \\
        --base-ref <ref> --slug <slug> --title <title> \\
        --include <path> [--include <path> ...] [--data-include <path> ...] [--description <text>]

The live workspace at /home/user/workspace is never written to: the opted-in data paths
are read out of it, and that is all. The steps run against the worktree:

1. stage the selected paths, before the reset removes them;
2. reset the worktree to the clean base (`git read-tree -u --reset` plus
   `git clean -fdxq`, never `git checkout <ref> -- .`, which would leave the whole tree
   in place);
3. overlay the staged paths root to root (`rsync -a "$STAGE/" "$REPO/"`, never a copy of
   a directory into one of the same name, which nests it);
4. scan the staged content for secrets with `scripts/scan_secrets.sh`, a hard gate with no
   fallback scanner;
5. check every shared file a published skill follows is in the tree, and generate
   `template.md`, `template.toml` (recording the base and those files in `[base]`), a
   placeholder `template.svg` and the README, and give the snapshot its empty version
   history;
6. check the base boots, through the supervisor library and never `supervisord -t`
   (which launches the daemon);
7. validate the generated manifest, and commit the tree as one commit parented on the base.

It does not create the GitHub repo or push. It leaves the manifest's FILL-IN blocks and
the placeholder thumbnail for the worker to finish before it reports done.

The modules it uses are imported before the reset, and the scan script is copied out of
the tree, so nothing it needs is read from the worktree after the reset. Run it from the
publishing workspace's copy, as above: the copy in the worktree is replaced by the base's.

Exit codes: 0 = success; 1 = secret scan hit, or a required scanner or tool was missing
or failed; 2 = usage error, or refused to run outside a throwaway linked worktree;
3 = nothing to publish beyond the base; 4 = boot smoke-check failed; 5 = --base-ref does
not resolve to a bootable template tree, or carries the workspace's own history; 6 = the
generated manifest failed validation, the secrets check failed, or the workspace's own
`template.toml` (the manifest this publish overrides) does not parse; 7 = the snapshot's
empty version history could not be prepared or staged; 8 = a published skill follows a
shared file under .agents/shared/ that the snapshot would not carry.
"""

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from agents_shared.scratch import scratch_parent
from agents_shared.skill_checks import SkillTree, shared_references, skill_dirs
from agents_shared.supervisord_boot_check import realizes_programs

from publish_template_skill.snapshot_ledger import LEDGER_PATH, write_starter
from publish_template_skill.validate_template import (
    SchemaModuleNotFoundError,
    load_schema_module,
)
from publish_template_skill.validate_template import main as validate_template
from publish_template_skill.write_template_manifest import (
    main as write_template_manifest,
)

# The templates flow's version, which is also the manifest format written into the
# generated manifest's `format:`. v1 (slug-named inspiration-<slug>.md, a YAML recipe
# and no TOML) is still read by adopters, but nothing writes it.
TEMPLATE_FLOW_VERSION = "v2"

# The published version of THIS template. A first publish is always v1; an update
# publishes v2, v3, ..., and the source workspace's docs/VERSION_HISTORY.md counts them.
TEMPLATE_VERSION = "v1"

# One template per repo: the manifest files carry no slug, and a new publish overrides
# whatever was here. What survives an override is the [[lineage]] chain in the TOML.
MANIFEST = "template.md"
MANIFEST_TOML = "template.toml"
THUMBNAIL = "template.svg"

# Replaced by `github_repo.py create` once the repo exists; the pre-push gate
# (`validate_template.py --pre-push`) refuses a README that still carries it.
REPO_URL_PLACEHOLDER = "MINDS_TEMPLATE_REPO_URL"

LIVE_WORKSPACE_DEFAULT = "/home/user/workspace"

INITIAL_WORKSPACE_COMMIT = "Initial workspace commit"

# Any bootable template tree has these, the drop-in directory every program is declared in
# among them.
BOOTABLE_PATHS = (
    "pyproject.toml",
    "system/supervisord.conf",
    "system/supervisord.conf.d",
)

_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
_SCAN_FILES = ("scan_secrets.sh", "betterleaks.toml")
_SLUG = re.compile(r"^[A-Za-z0-9._-]+$")


class AssemblyError(Exception):
    """A refusal or failure, with the exit code the caller reads it by."""

    def __init__(self, exit_code: int, *lines: str) -> None:
        self.exit_code = exit_code
        self.lines = lines
        super().__init__("\n".join(lines))


@dataclass(frozen=True)
class AssemblyRequest:
    base_ref: str
    slug: str
    title: str
    description: str
    include_paths: tuple[str, ...]
    data_include_paths: tuple[str, ...]


def _git(repo: Path, *args: str) -> str:
    """git's stdout; its stderr goes straight to ours, so a failing step says why."""
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()


def _git_succeeds(repo: Path, *args: str) -> bool:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True).returncode == 0


def _real(path: str | Path) -> Path:
    return Path(os.path.realpath(path))


def live_workspace() -> Path | None:
    """The live workspace, or None when its directory does not exist (a test, a dev box)."""
    candidate = Path(
        os.environ.get("ENV_CONVERGE_WORKSPACE_DIR") or LIVE_WORKSPACE_DEFAULT
    )
    return _real(candidate) if candidate.is_dir() else None


def require_throwaway_worktree(repo: Path, live: Path | None) -> None:
    """Refuse the live workspace and any main worktree.

    The reset runs `git clean -fdxq`, which deletes untracked AND gitignored files: in a
    live agent that is data/, .mngr/ and the secrets. An instruction to run in a
    throwaway worktree cannot stop that on the run where it is not followed; this can.
    """
    if live is not None and repo == live:
        raise AssemblyError(
            2,
            f"build_template: refusing to run in {repo} -- that is the live workspace.",
            "  Assembly resets the tree and deletes gitignored files (data/, .mngr/, secrets).",
            '  Run it in a throwaway worktree instead: git worktree add "$WT" HEAD',
        )
    # A linked worktree keeps its git dir at <common>/worktrees/<name>; in a main
    # worktree the two resolve to the same path.
    git_dir = _real(_git(repo, "rev-parse", "--absolute-git-dir"))
    common_dir = _real(repo / _git(repo, "rev-parse", "--git-common-dir"))
    if git_dir == common_dir:
        raise AssemblyError(
            2,
            f"build_template: refusing to run in {repo} -- this is a repo's MAIN worktree.",
            "  Assembly resets the tree to the base and deletes untracked and gitignored files,",
            "  so it must run somewhere disposable.",
            '  Create one and run there: git worktree add "$WT" HEAD',
        )


def require_bootable_base(repo: Path, base_ref: str) -> None:
    """Refuse a base that is not template state, before anything is touched.

    A wrong root commit from a subtree merge lacks the bootable files, and a commit
    descending from this workspace's own Initial workspace commit carries its work.
    Only the NEWEST marker is this workspace's own: an agent created from a published
    template also carries the source agent's marker, and its correct base descends
    from that one.
    """
    if not _git_succeeds(
        repo, "rev-parse", "--verify", "--quiet", f"{base_ref}^{{tree}}"
    ):
        raise AssemblyError(
            5,
            f"build_template: BASE REF INVALID: '{base_ref}' does not resolve to a tree in this repo",
        )
    missing = [
        required
        for required in BOOTABLE_PATHS
        if not _git(
            repo, "ls-tree", "--name-only", f"{base_ref}^{{tree}}", "--", required
        )
    ]
    if missing:
        raise AssemblyError(
            5,
            f"build_template: BASE REF INVALID: the tree of '{base_ref}' is missing: {' '.join(missing)}",
            f"build_template: '{base_ref}' does not look like a bootable default-workspace-template "
            "base (a wrong root commit from a subtree merge?) -- pass the real "
            "DEFAULT_WORKSPACE_TEMPLATE seed commit as --base-ref",
        )
    base_commit = _git(repo, "rev-parse", f"{base_ref}^{{commit}}")
    for line in _git(
        repo, "log", "--first-parent", "--format=%H %s", "HEAD"
    ).splitlines():
        marker, _, subject = line.partition(" ")
        if subject != INITIAL_WORKSPACE_COMMIT:
            continue
        if marker != base_commit and _git_succeeds(
            repo, "merge-base", "--is-ancestor", marker, base_commit
        ):
            raise AssemblyError(
                5,
                f"build_template: BASE REF INVALID: '{base_ref}' descends from this workspace's "
                f"Initial workspace commit ({marker}), so its tree and history carry the "
                "workspace's own work, not just the template",
                "build_template: resolve the base with "
                ".agents/shared/scripts/agents_shared/resolve_template_base.py (for an "
                "update-self: merge it is the merge's second parent)",
            )
        break


def snapshot_scan_tools(destination: Path) -> Path:
    """Copy the secret scan and its config out of the tree, before the reset can remove them.

    There is no fallback scanner, so both files are required.
    """
    for name in _SCAN_FILES:
        source = _SCRIPTS_DIR / name
        if not source.is_file():
            raise AssemblyError(
                1,
                f"build_template: {source} is missing (required for the secret scan; no "
                "fallback exists); aborting before touching the worktree",
            )
        shutil.copy2(source, destination / name)
    return destination / "scan_secrets.sh"


def stage_path(relative: str, root: Path, stage: Path) -> None:
    """Copy one repo-relative path from `root` into `stage` at the same relative path."""
    if os.path.lexists(root / relative):
        subprocess.run(["rsync", "-aR", relative, f"{stage}/"], cwd=root, check=True)
    else:
        # Name the root: there are two, so "not found" alone cannot tell a path the
        # workspace does not have from one looked for in the wrong place, and this is
        # the only sign the manifest will declare something the snapshot does not carry.
        print(
            f"build_template: warning: include path not found under {root}, skipping: {relative}",
            file=sys.stderr,
        )


def reset_to(repo: Path, ref: str) -> None:
    """Make the index and worktree match `ref`, dropping everything else, ignored files too."""
    _git(repo, "read-tree", "-u", "--reset", ref)
    _git(repo, "clean", "-fdxq")


def overlay(stage: Path, repo: Path) -> None:
    # The trailing slash merges the stage's CONTENTS into the repo, so apps/foo lands at
    # apps/foo even when apps/ already exists on the base. --ignore-times copies every
    # file: rsync's quick check would skip a staged file whose size and modification
    # time match the one the reset just wrote, and an update's base holds the same paths.
    subprocess.run(
        ["rsync", "-a", "--ignore-times", f"{stage}/", f"{repo}/"], check=True
    )


def scan_for_secrets(scan_script: Path, stage: Path) -> None:
    """The authoritative, hard-failing secret gate, over exactly the overlaid content.

    The base is the public template: its own fixtures hold placeholder tokens that would
    block every publish, and it cannot hold the user's secrets. rsync staged every file
    at its repo-relative path, so a finding's path is repo-root-relative.
    """
    scan = subprocess.run(["bash", str(scan_script), str(stage)], check=False)
    if scan.returncode != 0:
        raise AssemblyError(
            1,
            "build_template: aborting before commit -- the secret scan found credentials/tokens "
            "in the overlaid content, or a required scanner was missing or failed (see above)",
        )


def stage_snapshot(repo: Path, data_include_paths: Sequence[str]) -> None:
    """Everything on disk, plus each opted-in data path by force.

    `git add -A` honours .gitignore and the template ignores all of data/, so without
    the force a data path would be overlaid, named in the manifest, and left out of the
    commit. The secret scan already covered these paths.
    """
    _git(repo, "add", "-A")
    for relative in data_include_paths:
        if os.path.lexists(repo / relative):
            _git(repo, "add", "-f", "--", relative)


def has_changes_beyond(repo: Path, base_ref: str) -> bool:
    """Whether the staged tree adds anything to the base but the generated ledger."""
    return not _git_succeeds(
        repo,
        "diff",
        "--cached",
        "--quiet",
        base_ref,
        "--",
        ".",
        f":(exclude){LEDGER_PATH}",
    )


def _covers(include: str, path: str) -> bool:
    include = include.rstrip("/")
    return (
        path == include
        or path.startswith(f"{include}/")
        or include.startswith(f"{path}/")
    )


def published_skill_dirs(repo: Path, include_paths: Sequence[str]) -> list[Path]:
    """The skills the include set publishes: by their entry in the skills directory, or
    by where an app's link to one leads."""
    published = []
    for skill_dir in skill_dirs(repo):
        entry = skill_dir.relative_to(repo).as_posix()
        real = skill_dir.resolve().relative_to(repo).as_posix()
        if any(
            _covers(include, path)
            for include in include_paths
            for path in (entry, real)
        ):
            published.append(skill_dir)
    return published


def crawl_shared_references(
    repo: Path, skill_dirs_published: Sequence[Path]
) -> list[str]:
    """The shared references the published skills follow, which the snapshot must carry.

    A skill reaches into `.agents/shared/`, and a workspace created from the template
    holds only what the snapshot holds there: the base's built-ins and what the publish
    includes. A shared file the skills name that the assembled tree lacks would work for
    the publisher and break for everyone else, so the build refuses it. The markdown the
    skills follow is listed for the adopting agent, which diffs each file against its own.
    """
    tree = SkillTree(repo)
    reached: set[str] = set()
    missing: dict[str, set[str]] = {}
    for skill_dir in skill_dirs_published:
        found = shared_references(skill_dir, tree)
        reached.update(path for path in found.reached if path.endswith(".md"))
        for path in found.missing:
            missing.setdefault(path, set()).add(skill_dir.name)
    if missing:
        raise AssemblyError(
            8,
            "build_template: a published skill follows a shared file the template does not "
            "carry (it is neither in the base nor in the include set):",
            *(
                f"  {path} (named by {', '.join(sorted(skills))})"
                for path, skills in sorted(missing.items())
            ),
            "build_template: include the file, or change the skill so it does not need it",
        )
    return sorted(reached)


def _yaml_scalar(value: str) -> str:
    # JSON string syntax is a valid subset of YAML's double-quoted style. Non-ASCII
    # characters are written as they are: the front-matter reader undoes no \u escape.
    return json.dumps(value, ensure_ascii=False)


def render_manifest_markdown(
    request: AssemblyRequest, description: str, requires_secret_lines: str
) -> str:
    included_paths_block = "".join(
        f"- `{relative}`\n" for relative in request.include_paths
    ) + "".join(
        f"- `{relative}` (data, explicitly opted in)\n"
        for relative in request.data_include_paths
    )
    title = request.title
    return f"""---
title: {_yaml_scalar(title)}
description: {_yaml_scalar(description)}
thumbnail: {_yaml_scalar(THUMBNAIL)}
version: {TEMPLATE_VERSION}
format: {TEMPLATE_FLOW_VERSION}
---

# {title}

This file is the manifest for the **{title}** template (slug:
`{request.slug}`). It is the one document a future agent reads to understand,
present, and adapt this template. If you are an agent in a workspace that was
created from this template, this file is your script: read all of it, then
follow "How to adapt it" below.

## What it is

{description}

<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment
with a one-paragraph overview of what this template does for its user: the
problem it solves, the main things it produces (pages, reports, automations),
and what the user sees when it is running. Write for a reader who has never
seen the original agent. -->

## How it works

The snapshot includes these paths (each is a repo-root-relative path copied
from the original agent onto a clean default-workspace-template base):

{included_paths_block}
<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment
with prose that makes the list above self-explanatory: for each included path,
say what it is (an app or lib with code, a skill, data) and what role it plays.
Then describe how the pieces wire together at runtime: which supervisord
programs (each in its own system/supervisord.conf.d/<name>.conf) run them,
which ports they listen on and how
those are registered in forward_port.py (if applicable), and any scripts or
services that connect them. -->

## Recipe

This template is version `{TEMPLATE_VERSION}`. It is not a fork of the
workspace it came from -- it is DERIVED from it by a recipe: include these
paths, leave these out, apply these published-version rules. An update re-runs
the recipe against the current workspace and publishes the result as the next
version, so anything excluded stays excluded even though it still exists in the
source workspace.

The recipe is machine-read, so it lives in the sibling
[`{MANIFEST_TOML}`]({MANIFEST_TOML}) -- its `[recipe]` table -- along with
the structured requirements and the environment this template needs
installed. That file is authoritative for all of it; this one holds the prose.

## Requirements

Everything the adopting agent must deal with before this template is really
theirs. Two kinds of entry, handled at different times:

- **Activation** -- what must be SET UP before anything runs, in the
  machine-readable `requires_` forms below. The adopting agent acts on these
  ITSELF, first, before asking anything.
- **Adaptation** -- what must be DECIDED or REWIRED, in prose. Worked through
  interactively with the user, after activation.

{requires_secret_lines}
<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment
with both kinds of entry. Any `requires_secret:` lines already above this
comment were generated from the included apps' and skills' declarations (and
match the `[[requirements.secret]]` entries in {MANIFEST_TOML}); leave them
as they are and do not repeat them.

ACTIVATION -- one line each, using exactly these forms (greppable by `requires_`):

- requires_permission: <latchkey scope> / <permission schema> (user-approved;
  the adopting agent initiates this via a latchkey permission request during
  setup -- it must not merely mention it)
- requires_secret: data/.secrets/<file>.env with <VAR_A, VAR_B> (what it is for
  and where to get it) -- normally generated, see above; declare a new one in
  the app's app.toml [[secrets]] or the skill's SKILL.md secrets: rather than
  writing it here by hand
- requires_llm: <which account type the code was built for, and what an adopter
  needs> (include this line whenever the app calls an LLM: name the account type
  -- Anthropic, OpenAI, Google or a pi key; keyed if billed per token, keyless
  on a plan sign-in -- and any account id or model the code names, since an
  account id exists only in this workspace; see the use-ai-integration skill)

Derive the real values from the included code (e.g. every service the app
calls through `latchkey curl`, and whether any code calls an LLM). Example:
- requires_permission: slack-api / slack-read-all (user-approved; adopting
  agent initiates during setup)
- requires_llm: keyed; complete() on an Anthropic API-key account named by
  account=; an adopter names one of their own accounts there per
  use-ai-integration

These lines are what the ADOPTING agent acts on during setup, so a vague or
missing one silently breaks adoption -- a real incident: an adopter was never
prompted for a Slack permission the app needed. They are also what the lead
surfaces back to the publishing user for confirmation, so the list must be
complete and accurate. EVERY line must have its counterpart in
`{MANIFEST_TOML}`'s `[requirements]` (`[[requirements.permission]]`,
`[[requirements.secret]]`, `[requirements.llm]`); the validator compares
them and fails the publish if they disagree.

ADAPTATION -- one bullet each, in plain prose: every gap the adapter must
decide or rewire (stubbed integrations, hardcoded accounts/channels/ids, data
that was not included, anything that will not work out of the box). For each,
say what is missing and what a working replacement looks like. Mirror them as
`[[requirements.adaptation]]` entries in the TOML.

Do not repeat the README's "Ideas for making it yours" here -- those are
optional invitations, these are things that must be resolved.

If there is genuinely nothing of either kind, write exactly: "No requirements --
runs as published, with no external permissions or secrets." -->

## Environment

What this template needs INSTALLED, beyond what the template already has.
Declared in `{MANIFEST_TOML}`'s `[environment]` table; an adopting agent
converges it at ITS OWN pinned apt snapshot timestamp, so package versions come
out consistent with the rest of that agent's environment rather than frozen to
whatever this publisher happened to have.

<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment
with a plain-language summary of what gets installed and why -- one line per
thing, naming what needs it (e.g. "poppler-utils: the digest renders PDF
attachments to text"). Fill in the matching entries in {MANIFEST_TOML}'s
[environment] table at the same time; that table is what actually installs
anything, and this prose is what a human reads.

Derive it from the included code, not from what happens to be installed on this
machine: every binary the code shells out to, every global npm/uv/cargo tool it
invokes. If it needs nothing beyond the template's own environment, write
exactly: "Nothing extra -- runs on the stock workspace environment." -->

## How to adapt it

Instructions for the NEXT agent -- the one adapting this template into a
new agent. This is the `use-template` skill's template path; in short:

1. Read this entire file first, especially "Requirements" below. It holds two
   kinds of entry and they are handled at different times: the machine-readable
   `requires_` lines are ACTIVATION (set them up before anything runs), and
   the prose bullets are ADAPTATION (decide or rewire them afterwards).
2. Present the template to the user in plain, non-technical language: what
   it is, what it does, and what it needs from them (name the activation
   requirements).
3. Ask whether they want to use the same connectors (e.g. their own Slack).
   If YES: ACTIVATE FIRST -- initiate every `requires_permission` line NOW
   via a latchkey permission request (see the `connect-external-service` skill; the request
   opens the approval/login flow in the Imbue Studio app), wire up any
   `requires_secret` values, start the services, and get the app showing
   THE USER'S OWN DATA. Done for a data-backed app means the user can open it
   and see their own data -- NOT that a service starts or an endpoint returns
   200. Then tell them it is live and to take a look.
4. Only AFTER that (or immediately, if they chose different connectors -- the
   swap is then the first adaptation) ask: "How do you want to adapt it?"
5. Work through each requirement interactively, one at a time. Translate each
   into plain language, ask for a decision only when you genuinely need one,
   and resolve the obvious ones yourself.
6. When done, append a dated entry to "Adaptation history" below (never
   rewrite earlier entries) and commit.

## Publication history

This template's changelog: what each published version changed. The PUBLISHER
appends one entry per version (newest last); earlier entries are never rewritten.
This is distinct from "Adaptation history" below, which is the ADOPTERS' log.

<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment with
the first entry, in the form:
### v1 (YYYY-MM-DD) -- <one line: what this first version publishes>
using today's date. A later update of this template (the update-published-template
flow) appends "### v2 (date) -- what changed since v1", and so on. -->

## Adaptation history

Each agent that adapts this template appends one dated entry below. Earlier
entries are never rewritten.
"""


def render_placeholder_thumbnail(title: str) -> str:
    """A neutral placeholder with MOCK data only. Its marker comment is what the
    pre-push gate looks for: the worker replaces the whole file before reporting done."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 160" role="img" aria-label="{html.escape(title)}">
  <!-- minds-placeholder-thumbnail: replace with a bespoke SVG before publishing -->
  <rect width="240" height="160" rx="12" fill="#1f2933"/>
  <rect x="20" y="24" width="200" height="20" rx="6" fill="#3e4c59"/>
  <rect x="20" y="60" width="140" height="12" rx="6" fill="#52606d"/>
  <rect x="20" y="84" width="180" height="12" rx="6" fill="#52606d"/>
  <rect x="20" y="108" width="100" height="12" rx="6" fill="#52606d"/>
  <text x="20" y="150" font-family="sans-serif" font-size="11" fill="#9aa5b1">template</text>
</svg>
"""


def render_readme(title: str, description: str) -> str:
    """The repo's landing page: hero graphic, the Open in Imbue Studio call-to-action,
    then the sections the worker fills in.

    The call-to-action points at the Studio trampoline page, never a bare
    imbue-studio:// URL, which GitHub renders dead. It and the copyable fallback carry
    the repo-URL placeholder until the repo exists.
    """
    return f"""<p align="center">
  <img alt="{html.escape(title)}" src="{THUMBNAIL}" width="480">
</p>

# {title}

<p align="center">
  <a href="https://studio.imbue.com/open?git_url=https://github.com/{REPO_URL_PLACEHOLDER}"><img alt="Open in Imbue Studio" height="64" src="https://img.shields.io/badge/Open%20in%20Imbue%20Studio-D8D1C0?style=for-the-badge"></a>
</p>

Didn't work? Create a Studio workspace and paste this to your agent:
` /use-template https://github.com/{REPO_URL_PLACEHOLDER}`

## Why you care

{description}

<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment
with one or two plain sentences on the PROBLEM this solves -- why someone
would want it, not how it is built. Write for a human browsing GitHub who has
never seen the original agent. -->

## How to use it

<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment
with how someone actually USES this once it is running: the commands,
endpoints, screens, or workflow it exposes. This is the heart of the page, so
give it the room it needs -- but default to concise and readable; a short list
or a couple of worked examples beats a wall of prose. -->

## Ideas for making it yours

<!-- FILL-IN (publishing agent): BEFORE reporting done, replace this comment
with three to five CONCRETE changes someone could make after adopting this
(e.g. "point it at a different channel", "swap the daily digest for a weekly
one", "add a second source alongside Slack"). These are optional invitations
that show the thing is a starting point -- NOT the manifest's "Requirements",
which are the things that must be resolved. Do not repeat items across the
two. -->

## What this is

This repository is a published **Imbue Studio template**: a clean, bootable
snapshot of what an agent built, ready to adapt into your own. It is NOT the
generic workspace template -- it is this specific project.

[`{MANIFEST}`]({MANIFEST}) is the full manifest -- what it is, how it
works, what it needs to run, and what to adapt -- with the
machine-readable half (recipe, requirements, and the environment it needs
installed) in [`{MANIFEST_TOML}`]({MANIFEST_TOML}).
"""


def write_empty_ledger(repo: Path) -> None:
    """Give the adopting workspace its own empty version history, staged by force."""
    try:
        write_starter(repo, _git(repo, "write-tree"))
        _git(repo, "add", "-f", "--", str(LEDGER_PATH))
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as e:
        print(f"build_template: {e}", file=sys.stderr)
        raise AssemblyError(
            7,
            "build_template: could not prepare and stage the empty version history (see above)",
        ) from e


def boot_check(repo: Path) -> None:
    """Check the tree's supervisord config realizes at least one program, without
    starting the daemon."""
    if not realizes_programs(repo):
        raise AssemblyError(
            4,
            "build_template: boot smoke-check FAILED -- system/supervisord.conf did not "
            "realize a bootable set of programs (see the reason above)",
        )


def commit_snapshot(repo: Path, parent: str, message: str) -> str:
    """Write the staged tree as one commit on `parent` and move the branch onto it.

    Parented on the base, never on the branch's HEAD: the published history must be
    the template's own plus snapshot commits, never the agent's, which can hold a
    secret a published-version modification removed.
    """
    snapshot = _git(
        repo, "commit-tree", _git(repo, "write-tree"), "-p", parent, "-m", message
    )
    _git(repo, "reset", "--soft", snapshot)
    return snapshot


def write_manifest_files(
    request: AssemblyRequest,
    repo: Path,
    tools: Path,
    previous_manifest: Path | None,
    data_source: Path,
    shared: Sequence[str],
) -> None:
    """Generate the manifest's two halves, the placeholder thumbnail and the README."""
    description = request.description or f"A shareable snapshot of {request.title}."
    requires_secret_lines = tools / "requires-secret-lines.md"
    manifest_args = [
        "--slug",
        request.slug,
        "--title",
        request.title,
        "--version",
        TEMPLATE_VERSION,
        "--format",
        TEMPLATE_FLOW_VERSION,
        "--thumbnail",
        THUMBNAIL,
        "--output",
        str(repo / MANIFEST_TOML),
        *(arg for relative in request.include_paths for arg in ("--include", relative)),
        *(
            arg
            for relative in request.data_include_paths
            for arg in ("--data-include", relative)
        ),
        *(["--previous-manifest", str(previous_manifest)] if previous_manifest else []),
        "--description",
        description,
        "--repo-root",
        str(repo),
        "--workspace-dir",
        str(data_source),
        "--secret-lines-output",
        str(requires_secret_lines),
        "--base-commit",
        _git(repo, "rev-parse", f"{request.base_ref}^{{commit}}"),
        *(arg for path in shared for arg in ("--shared-reference", path)),
    ]
    if write_template_manifest(manifest_args) != 0:
        raise AssemblyError(6, f"build_template: could not generate {MANIFEST_TOML}")

    (repo / MANIFEST).write_text(
        render_manifest_markdown(
            request,
            description,
            requires_secret_lines.read_text(encoding="utf-8").rstrip("\n"),
        ),
        encoding="utf-8",
    )
    (repo / THUMBNAIL).write_text(
        render_placeholder_thumbnail(request.title), encoding="utf-8"
    )
    (repo / "README.md").write_text(
        render_readme(request.title, description), encoding="utf-8"
    )


def assemble(request: AssemblyRequest, repo: Path, live: Path | None) -> None:
    require_throwaway_worktree(repo, live)
    require_bootable_base(repo, request.base_ref)
    try:
        load_schema_module(Path(__file__).resolve())
    except SchemaModuleNotFoundError as e:
        raise AssemblyError(
            1, f"build_template: {e}; aborting before touching the worktree"
        ) from e

    with scratch_directories() as (stage, tools):
        scan_script = snapshot_scan_tools(tools)
        # The manifest this publish overrides: its identity plus [origin] become the
        # newest lineage entry, and its own lineage carries through ahead of that.
        previous_manifest: Path | None = None
        if (repo / MANIFEST_TOML).is_file():
            previous_manifest = tools / "previous-template.toml"
            shutil.copy2(repo / MANIFEST_TOML, previous_manifest)

        for relative in request.include_paths:
            stage_path(relative, repo, stage)
        # Data paths come from the LIVE workspace: they are gitignored, and the worker's
        # worktree is a git-worktree checkout, which carries no gitignored file.
        data_source = live if live is not None else repo
        for relative in request.data_include_paths:
            stage_path(relative, data_source, stage)

        reset_to(repo, request.base_ref)
        overlay(stage, repo)
        scan_for_secrets(scan_script, stage)

        stage_snapshot(repo, request.data_include_paths)
        if not has_changes_beyond(repo, request.base_ref):
            raise AssemblyError(
                3,
                "build_template: nothing to publish -- the selected apps/features add nothing "
                "beyond the base",
            )

        shared = crawl_shared_references(
            repo, published_skill_dirs(repo, request.include_paths)
        )
        write_manifest_files(
            request, repo, tools, previous_manifest, data_source, shared
        )
        write_empty_ledger(repo)
        boot_check(repo)
        # The apt half is skipped here and only here: the skeleton's [environment] is
        # still empty. The worker re-runs the validator without these flags once it has
        # filled the declarations in, and the lead runs it again before the push.
        if (
            validate_template([str(repo), "--skip-apt-check", "--allow-unfinished"])
            != 0
        ):
            raise AssemblyError(
                6,
                f"build_template: the generated {MANIFEST_TOML} did not validate (see above)",
            )

        stage_snapshot(repo, request.data_include_paths)
        commit_snapshot(
            repo,
            request.base_ref,
            f"template: {request.slug}\n\n"
            f"Assembled on clean DEFAULT_WORKSPACE_TEMPLATE base {request.base_ref} "
            "(provenance link only; no upstream fetch).",
        )


@contextmanager
def scratch_directories() -> Generator[tuple[Path, Path]]:
    """The stage, which holds a copy of every included path, and a directory for tools."""
    parent = scratch_parent()
    with (
        tempfile.TemporaryDirectory(dir=parent) as stage,
        tempfile.TemporaryDirectory(dir=parent) as tools,
    ):
        yield Path(stage), Path(tools)


def print_summary(request: AssemblyRequest) -> None:
    lines = [
        f"build_template: assembled template '{request.slug}' on clean base {request.base_ref}",
        "  included paths:",
        *(f"    - {relative}" for relative in request.include_paths),
    ]
    if request.data_include_paths:
        lines.append("  data paths (opted in):")
        lines.extend(f"    - {relative}" for relative in request.data_include_paths)
    lines.extend(
        [
            f"  manifest:  {MANIFEST} (prose) + {MANIFEST_TOML} (machine-readable)",
            f"  thumbnail: {THUMBNAIL}",
            "  readme:    README.md (regenerated to describe this template)",
            "  boot smoke-check: passed",
            "  manifest validation: passed (skeleton)",
            "  NEXT, before reporting done:",
            f"    1. {MANIFEST} has <!-- FILL-IN (publishing agent): ... --> blocks in 'What it is',",
            "       'How it works', 'Requirements', 'Environment', and",
            "       'Publication history' (the v1 entry). Replace ALL of them with real content, or",
            "       explicit 'none' prose.",
            f"    2. {MANIFEST_TOML} has FILL-IN comments for the recipe's exclude and",
            "       modification_rules, the [requirements] tables, and the [environment] table.",
            f"       Every requires_ line you write in {MANIFEST} MUST have its counterpart here --",
            "       validation compares them and fails the publish if they disagree.",
            "    3. README.md has FILL-IN blocks for 'Why you care', 'How to use it', and 'Ideas for",
            "       making it yours'.",
            f"    4. {THUMBNAIL} is a generic placeholder (marker comment inside). Replace the whole",
            "       file with a bespoke SVG for this app; it is also the README's hero graphic.",
            "    5. Commit, then run the publishing workspace's copy of the validator ($PT in",
            "       references/assembly-worker.md) with NO --skip-apt-check and NO --allow-unfinished:",
            "         uv run --no-project --with 'pydantic>=2' python \"$PT/validate_template.py\" .",
            "       That run is the one that rejects an apt package which does not resolve in the",
            "       pinned mirror, and any placeholder you left behind.",
        ]
    )
    print("\n".join(lines))


def parse_request(argv: Sequence[str] | None) -> AssemblyRequest:
    parser = argparse.ArgumentParser(
        prog="build_template",
        description="Assemble a clean, shareable template snapshot on the template base.",
    )
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--description", default="")
    parser.add_argument("--include", action="append", default=[], required=True)
    parser.add_argument("--data-include", action="append", default=[])
    args = parser.parse_args(argv)
    if not args.base_ref or not args.slug or not args.title:
        parser.error("--base-ref, --slug, and --title must not be empty")
    # The backend's rule: ^[A-Za-z0-9._-]+$ and no leading '-'.
    if not _SLUG.fullmatch(args.slug) or args.slug.startswith("-"):
        parser.error(
            f"slug must match ^[A-Za-z0-9._-]+$ and not start with '-': {args.slug}"
        )
    return AssemblyRequest(
        base_ref=args.base_ref,
        slug=args.slug,
        title=args.title,
        description=args.description,
        include_paths=tuple(args.include),
        data_include_paths=tuple(args.data_include),
    )


def main(argv: Sequence[str] | None = None) -> int:
    request = parse_request(argv)
    repo = _real(_git(Path.cwd(), "rev-parse", "--show-toplevel"))
    try:
        assemble(request, repo, live_workspace())
    except AssemblyError as e:
        print(str(e), file=sys.stderr)
        return e.exit_code
    print_summary(request)
    return 0


if __name__ == "__main__":
    sys.exit(main())
