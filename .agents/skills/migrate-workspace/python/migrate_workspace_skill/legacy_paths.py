"""Mapping a pre-declutter path onto the current layout, and rewriting references to one.

Holds the ``map-paths`` and ``rewrite-refs`` subcommands.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Mapping, NamedTuple, Sequence


class PathMapping(NamedTuple):
    """One legacy path resolved onto the current layout.

    ``new_path`` is the mapping's best answer and ``rule`` the prefix that
    produced it. ``alternatives`` is non-empty exactly when the mapping is
    **ambiguous** -- the old tree collapsed a distinction the new one makes, so
    the answer depends on what the file *is*, which only reading it can settle.
    An ambiguous mapping is a question for the agent, not a result to apply.
    """

    old_path: str
    new_path: str
    rule: str
    alternatives: tuple[str, ...]

    @property
    def is_ambiguous(self) -> bool:
        return bool(self.alternatives)


# Legacy repo-relative prefix -> current repo-relative prefix. Matched
# longest-prefix-first, so the per-package entries below win over the bare
# ``libs/`` and ``runtime/`` fallbacks. A trailing slash means "directory
# prefix"; an entry without one matches that exact path only.
LEGACY_PATH_MAP: Mapping[str, str] = {
    # The runtime/ + uploads/ state tree became the data/ scheme.
    "runtime/memory/": "data/memories/",
    "runtime/tickets/": "data/.tickets/",
    "runtime/harden/": "data/.tasks/",
    "runtime/secrets/": "data/.secrets/",
    "runtime/oom_priority/": "data/.state/oom_priority/",
    "runtime/applications.toml": "data/.state/apps.toml",
    "runtime/backup.toml": "data/system/backup.toml",
    "uploads/": "data/uploads/",
    "github_sync.toml": "data/system/github_sync.toml",
    # Root files that moved under system/ or docs/.
    "parent.toml": "system/config/parent.toml",
    "skills-lock.json": ".agents/skills-lock.json",
    "VERSION_HISTORY.md": "docs/VERSION_HISTORY.md",
    "supervisord.conf": "system/supervisord.conf",
    "Dockerfile": "system/Dockerfile",
    "style_guide.md": "docs/system/style_guide.md",
    "test_meta_ratchets.py": "system/test_meta_ratchets.py",
    "test_mngr_template_stacking.py": "system/test_mngr_template_stacking.py",
    "scripts/": "system/scripts/",
    "blueprint/": "docs/system/blueprint/",
    "specs/": "docs/system/specs/",
    "dev/changelog/": "system/changelog/",
    "changelog/": "system/changelog/",
    "vendor/": "system/vendor/",
    # The built-in packages, split three ways out of the old flat libs/.
    "apps/system_interface/": "system/apps/system_interface/",
    "libs/app_watcher/": "system/services/app_watcher/",
    "libs/bootstrap/": "system/libs/bootstrap/",
    "libs/browser/": "system/apps/screen/",
    "libs/cloudflare_tunnel/": "system/services/cloudflare_tunnel/",
    "libs/github_sync/": "system/libs/github_sync/",
    "libs/host_backup/": "system/services/host_backup/",
    "libs/mngr_cli_contract/": "system/libs/mngr_cli_contract/",
    "libs/oom_priority/": "system/services/oom_priority/",
    "libs/tk_command_parsing/": "system/libs/tk_command_parsing/",
}

# The two prefixes the old tree overloaded. ``libs/<pkg>`` held apps, background
# services, and support libraries alike; ``runtime/<name>`` held per-app data,
# per-skill state, machine state, and flow scratch. The new tree distinguishes
# all of those, so the mapping depends on what the thing *is* -- these produce a
# best guess plus the real alternatives, flagged ambiguous.
_AMBIGUOUS_PREFIXES: Mapping[str, tuple[str, ...]] = {
    "libs/": ("system/apps/", "system/services/", "system/libs/"),
    "runtime/": ("data/.apps/", "data/.skills/", "data/.state/"),
}


def _normalize_repo_relative(path: str) -> str:
    """Strip leading ``./`` segments and any leading ``/`` from a repo-relative path.

    Deliberately not ``lstrip("./")``, which strips *characters* and would turn
    ``.agents/skills/x`` into ``agents/skills/x``.
    """
    normalized = path
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def map_legacy_path(old_path: str) -> PathMapping:
    """Map one legacy repo-relative path onto the current layout.

    Longest matching prefix wins. A path already in the current layout (or with
    no legacy counterpart) maps to itself with an empty ``rule``. A path under an
    overloaded legacy prefix (see :data:`_AMBIGUOUS_PREFIXES`) comes back with
    ``alternatives`` populated: the first alternative is the best guess and the
    caller must decide, not apply.
    """
    normalized = _normalize_repo_relative(old_path)
    for prefix in sorted(LEGACY_PATH_MAP, key=len, reverse=True):
        if prefix.endswith("/"):
            if normalized.startswith(prefix):
                new = LEGACY_PATH_MAP[prefix] + normalized[len(prefix) :]
                return PathMapping(old_path, new, prefix, ())
        elif normalized == prefix:
            return PathMapping(old_path, LEGACY_PATH_MAP[prefix], prefix, ())
    for prefix, alternatives in _AMBIGUOUS_PREFIXES.items():
        if normalized.startswith(prefix):
            remainder = normalized[len(prefix) :]
            candidates = tuple(alt + remainder for alt in alternatives)
            return PathMapping(old_path, candidates[0], prefix, candidates)
    return PathMapping(old_path, normalized, "", ())


# Absolute roots that moved wholesale with the user-data layout, including the
# old image's ``/code`` and ``/worktree`` safety-net symlinks.
LEGACY_ABSOLUTE_MAP: tuple[tuple[str, str], ...] = (
    ("/mngr/code", "/home/user/workspace"),
    ("/mngr/worktree", "/home/user/worktrees"),
    ("/mngr", "/home/user/.mngr"),
    ("/code", "/home/user/workspace"),
    ("/worktree", "/home/user/worktrees"),
)

# The absolute repo roots a legacy reference can be qualified by, and the one it
# becomes. A repo-relative move has to be applied at both forms -- bare
# (``runtime/memory/x``) and root-qualified (``/mngr/code/runtime/memory/x``) --
# because the boundary rule that keeps ``runtime/`` from matching inside
# ``data/runtime/`` also keeps it from matching after a repo root.
_LEGACY_REPO_ROOTS: tuple[str, ...] = ("/mngr/code", "/code")
CURRENT_REPO_ROOT = "/home/user/workspace"


class Substitution(NamedTuple):
    """One rewrite the reference rewriter made, for its report."""

    line_number: int
    old_text: str
    new_text: str


def _boundaried(literal: str) -> re.Pattern[str]:
    """Match ``literal`` only where it starts a real path token.

    The lookbehind rejects an adjoining word character, ``/``, ``.``, or ``-``, so
    ``runtime/`` never matches inside ``myruntime/`` or ``data/runtime/`` (the
    latter already being a current-layout path). A literal that does *not* end in
    ``/`` additionally needs a trailing boundary, or ``/code`` would rewrite
    ``/coder``; a directory prefix needs none, since the ``/`` is the boundary and
    a lookahead would reject the very thing it prefixes.
    """
    trailing = "" if literal.endswith("/") else r"(?![\w-])"
    return re.compile(rf"(?<![\w./-]){re.escape(literal)}{trailing}")


def _rewrite_rules() -> list[tuple[str, str]]:
    """Build the ordered (legacy, current) literal pairs the rewriter applies.

    Three forms per repo-relative move -- root-qualified, bare-with-slash, and
    bare-without-slash -- plus the absolute-root moves, all sorted longest
    literal first so a specific rule always beats the generic one it sits inside
    (``/mngr/code/runtime/tickets/`` before ``/mngr/code`` before ``/mngr``).

    The no-slash form is generated only for a **multi-segment** legacy key. A
    single-segment one would produce a bare-word rule (``changelog``,
    ``scripts``, ``uploads``) that fires on ordinary English prose, whereas
    ``runtime/memory`` or ``dev/changelog`` is unambiguously a path.
    """
    rules: list[tuple[str, str]] = []
    for old, new in LEGACY_PATH_MAP.items():
        for root in _LEGACY_REPO_ROOTS:
            rules.append((f"{root}/{old}", f"{CURRENT_REPO_ROOT}/{new}"))
        rules.append((old, new))
        stem = old.rstrip("/")
        if old.endswith("/") and "/" in stem:
            for root in _LEGACY_REPO_ROOTS:
                rules.append(
                    (f"{root}/{stem}", f"{CURRENT_REPO_ROOT}/{new.rstrip('/')}")
                )
            rules.append((stem, new.rstrip("/")))
    rules.extend(LEGACY_ABSOLUTE_MAP)
    return sorted(rules, key=lambda rule: len(rule[0]), reverse=True)


def rewrite_legacy_references(text: str) -> tuple[str, list[Substitution]]:
    """Rewrite legacy absolute and repo-relative path references in ``text``.

    Applies the absolute-root moves and the unambiguous entries of
    :data:`LEGACY_PATH_MAP` (see :func:`_rewrite_rules` for the forms and their
    ordering). The ambiguous prefixes are deliberately left alone, since picking
    one silently is exactly the false confidence this script must not
    manufacture. Returns the rewritten text and one :class:`Substitution` per
    change, so every rewrite can be reported rather than applied invisibly.
    """
    rules = _rewrite_rules()
    substitutions: list[Substitution] = []
    rewritten_lines: list[str] = []
    for line_number, line in enumerate(text.splitlines(keepends=True), 1):
        updated = line
        for old, new in rules:
            # A function replacement, not a template string, so nothing in the
            # destination path is read as a backreference.
            replaced = _boundaried(old).sub(lambda _match, new=new: new, updated)
            if replaced != updated:
                substitutions.append(Substitution(line_number, old, new))
                updated = replaced
        rewritten_lines.append(updated)
    return "".join(rewritten_lines), substitutions


def read_path_list(paths_from: str | None, paths: Sequence[str]) -> list[str]:
    """Collect the file list from ``--paths-from`` (one per line; ``-`` for stdin) and positionals."""
    collected = list(paths)
    if paths_from == "-":
        collected.extend(line.strip() for line in sys.stdin if line.strip())
    elif paths_from:
        collected.extend(
            line.strip()
            for line in Path(paths_from).read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    return collected


def cmd_map_paths(args: argparse.Namespace) -> int:
    mappings = [
        map_legacy_path(path) for path in read_path_list(args.paths_from, args.paths)
    ]
    payload = {
        "mappings": [
            {
                "old_path": mapping.old_path,
                "new_path": mapping.new_path,
                "rule": mapping.rule,
                "is_ambiguous": mapping.is_ambiguous,
                "alternatives": list(mapping.alternatives),
            }
            for mapping in mappings
        ],
        "ambiguous_count": sum(1 for mapping in mappings if mapping.is_ambiguous),
    }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_rewrite_refs(args: argparse.Namespace) -> int:
    report: list[dict[str, object]] = []
    for path in read_path_list(args.paths_from, args.paths):
        file_path = Path(path)
        if not file_path.is_file():
            report.append({"path": path, "skipped": "not a regular file"})
            continue
        original = file_path.read_text(encoding="utf-8")
        rewritten, substitutions = rewrite_legacy_references(original)
        if substitutions and not args.dry_run:
            file_path.write_text(rewritten, encoding="utf-8")
        report.append(
            {
                "path": path,
                "changed": bool(substitutions) and not args.dry_run,
                "substitutions": [sub._asdict() for sub in substitutions],
            }
        )
    print(
        json.dumps(
            {
                "dry_run": args.dry_run,
                "files": report,
                "caveat": (
                    "Only mechanical path references are rewritten; the ambiguous legacy "
                    "prefixes are left alone on purpose. Read each rewritten file end to end to "
                    "confirm it still means what it meant."
                ),
            },
            indent=2,
        )
    )
    return 0
