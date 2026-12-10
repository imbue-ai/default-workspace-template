"""Re-merge the conflicted files of an update across the design system's token rename (theme contract 1 to 2).

A release that renames the design tokens rewrites every built-in frontend file. Where this workspace also edited one
of those files, a plain merge conflicts on every line both touched, although on most of them the only difference is
the rename. This renames the common ancestor and this workspace's side with the TARGET's rename table, then merges the
file again (``git merge-file``): what is left to resolve is this workspace's real edits against the release's real
changes. A file that merges clean is staged; one that still conflicts keeps fewer, real conflict markers for the
worker's triage.

Run from the repo root in the middle of ``git merge --no-commit``, after the trial merge, with the target ref:

    uv run --no-sync python \
        data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/rename_merge.py --target "$TARGET_REF"

Prints one line per file it looked at. Does nothing when the target carries no rename table, or when this workspace
already holds one: the rename is not safe to apply twice, so it runs only on the update that crosses it.
"""

import argparse
import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

RENAME_TABLE_PATH = "system/libs/workspace_themes/src/workspace_themes/token_renames.py"
RENAMED_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".mjs", ".css", ".html", ".py"})


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def _load_rename_table(target: str, scratch: Path) -> ModuleType | None:
    """The TARGET release's rename table, loaded from the file the target holds. It cannot be imported: mid-update
    the workspace's venv still holds the release being left, which has no table (or an older one)."""
    shown = _git("show", f"{target}:{RENAME_TABLE_PATH}")
    if shown.returncode != 0:
        return None
    module_path = scratch / "token_renames.py"
    module_path.write_text(shown.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("target_token_renames", module_path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stage(stage: int, path: str) -> str | None:
    shown = _git("show", f":{stage}:{path}")
    return shown.stdout if shown.returncode == 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--target", required=True, help="The ref being merged")
    args = parser.parse_args()
    conflicted = _git("diff", "--name-only", "--diff-filter=U").stdout.split()
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        renames = _load_rename_table(args.target, scratch)
        if renames is None:
            print("the target carries no design-token rename table; nothing to do")
            return 0
        if _git("cat-file", "-e", f"HEAD:{RENAME_TABLE_PATH}").returncode == 0:
            print("this workspace is already on the renamed design tokens; nothing to do")
            return 0
        for path in conflicted:
            if Path(path).suffix not in RENAMED_SUFFIXES:
                continue
            base, ours, theirs = _stage(1, path), _stage(2, path), _stage(3, path)
            if base is None or ours is None or theirs is None:
                print(f"{path}: not a three-way conflict, left for triage")
                continue
            suffix = Path(path).suffix
            files = {}
            for name, text in (
                ("base", renames.rename_source(base, suffix)),
                ("ours", renames.rename_source(ours, suffix)),
                ("theirs", theirs),
            ):
                files[name] = scratch / f"{name}{suffix}"
                files[name].write_text(text, encoding="utf-8")
            merged = subprocess.run(
                ["git", "merge-file", "-p", "-L", "this workspace", "-L", "base", "-L", args.target,
                 str(files["ours"]), str(files["base"]), str(files["theirs"])],
                capture_output=True, text=True, check=False,
            )
            Path(path).write_text(merged.stdout, encoding="utf-8")
            if merged.returncode == 0:
                _git("add", "--", path)
                print(f"{path}: merged clean once the rename was applied to both sides")
            else:
                print(f"{path}: {merged.returncode} conflicts left after the rename, for triage")
    return 0


if __name__ == "__main__":
    sys.exit(main())
