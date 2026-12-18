"""Shared fixtures for the publish scripts' tests: git, a workspace to publish from, and a
finished template tree."""

import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[5]

# The scan is a hard gate with no fallback: both binaries are baked into the
# workspace image, so their absence means a dev box rather than a real failure.
_SCANNERS = ("betterleaks", "kingfisher")

needs_scanners = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in _SCANNERS),
    reason=f"needs the workspace image's secret scanners ({', '.join(_SCANNERS)})",
)

# A test that assembles for real runs both scanners and a boot smoke-check in one
# subprocess. A fixture's assembly is unclocked (`timeout_func_only`), but a test
# that assembles from its own body is clocked against the suite's 10s unit-test
# budget, which a loaded box does overrun. Only the tests that reach the scanners
# get this; the refusal tests keep the tight budget, where a hang is a real defect.
REAL_ASSEMBLY_TIMEOUT_SECONDS = 180

FINISHED_TEMPLATE_TOML = """format = "v2"

[template]
slug = "demo"
title = "Demo"
description = "A demo."
thumbnail = "template.svg"
version = "v1"

[recipe]
include = ["system/apps/demo"]
"""

FINISHED_TEMPLATE_MARKDOWN = """---
title: Demo
description: A demo.
thumbnail: template.svg
format: v2
---

# Demo
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def init_repo(root: Path) -> Path:
    """An empty repo on `main` at `root`, with a commit identity set."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main", ".")
    git(root, "config", "user.email", "t@t.t")
    git(root, "config", "user.name", "T")
    return root


def write_finished_template(root: Path, readme: str) -> None:
    """The manifest pair, a real thumbnail and a README: a tree the validator passes."""
    (root / "template.toml").write_text(FINISHED_TEMPLATE_TOML)
    (root / "template.md").write_text(FINISHED_TEMPLATE_MARKDOWN)
    (root / "template.svg").write_text("<svg></svg>")
    (root / "README.md").write_text(readme)


def git_at(*args: str, cwd: Path) -> str:
    return git(cwd, *args)


def make_source_repo(
    root: Path,
    *,
    has_base_ledger: bool = True,
    base_files: dict[str, str] | None = None,
) -> tuple[Path, str]:
    """A minimal bootable workspace with one app to publish; returns (repo, base).

    The template is its own commit with bootstrap's `Initial workspace commit`
    on top, as in a real workspace; that marker is the base. `base_files` are
    more files the template holds.
    """
    source = root / "source"
    source.mkdir()
    init_repo(source)
    for relative in ("system", "system/supervisord.conf.d", "docs"):
        (source / relative).mkdir(parents=True, exist_ok=True)
    (source / "pyproject.toml").write_text('[project]\nname="x"\n')
    # A base the assembly accepts as bootable: it must name the drop-in
    # directory, and the config it ships has to realize at least one program.
    # Programs live one per drop-in, so the main config only pulls them in.
    (source / "system/supervisord.conf").write_text(
        "[supervisord]\n\n[include]\nfiles = supervisord.conf.d/*.conf\n"
    )
    (source / "system/supervisord.conf.d/system_interface.conf").write_text(
        "[program:system_interface]\ncommand=bash -c 'system-interface'\n"
    )
    (source / "README.md").write_text("# base\n")
    if has_base_ledger:
        (source / "docs/VERSION_HISTORY.md").write_text("# Older template starter\n")
    ledger_package = Path(".agents/skills/update-self/python/update_self_skill")
    (source / ledger_package).mkdir(parents=True)
    for name in ("__init__.py", "update_ledger.py", "update_runtime.py"):
        shutil.copy(REPO_ROOT / ledger_package / name, source / ledger_package)
    (source / ".gitignore").write_text("data/*\n")
    for relative, text in (base_files or {}).items():
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text(text)
    git(source, "add", "-A")
    git(source, "commit", "-qm", "Template release one")
    git(source, "commit", "-q", "--allow-empty", "-m", "Initial workspace commit")
    base_ref = git(source, "rev-parse", "HEAD")

    (source / "docs/VERSION_HISTORY.md").write_text("Private workspace history\n")
    (source / "system/apps/demo").mkdir(parents=True)
    (source / "system/apps/demo/main.py").write_text("x = 1\n")
    # An MCP server the app relies on, included beside it.
    (source / "mcp-servers.json").write_text(
        '{"mcpServers": {"demo": {"command": "demo-mcp", "args": []}}}\n'
    )
    git(source, "add", "-A")
    git(source, "commit", "-qm", "the app being published")
    return source, base_ref


def linked_worktree(source: Path, root: Path) -> Path:
    """A throwaway linked worktree of the source's HEAD, where assembly may run."""
    worktree = root / "wt"
    git(source, "worktree", "add", "-q", str(worktree), "HEAD")
    return worktree


def run_assembly(
    module: str,
    cwd: Path,
    args: Sequence[str],
    *,
    live_workspace: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run an assembly module as the worker does: from the publishing workspace's
    environment, in the worktree. `live_workspace` is where it reads data paths from."""
    env = dict(os.environ)
    if live_workspace is not None:
        env["ENV_CONVERGE_WORKSPACE_DIR"] = str(live_workspace)
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )
