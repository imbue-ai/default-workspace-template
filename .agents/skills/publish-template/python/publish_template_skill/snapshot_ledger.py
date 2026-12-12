"""Write the canonical empty ledger into a template assembly directory."""

import argparse
import ast
import subprocess
from pathlib import Path

from update_self_skill.update_ledger import VERSION_HISTORY_STARTER

LEDGER_PATH = Path("docs/VERSION_HISTORY.md")


def _starter_from_skill(root: Path, tree: str) -> bytes:
    """Older update-self releases specify the docs ledger with a literal heredoc."""
    skill = ".agents/skills/update-self/SKILL.md"
    if subprocess.check_output(["git", "ls-tree", tree, "--", skill], cwd=root):
        source = subprocess.check_output(["git", "show", f"{tree}:{skill}"], cwd=root)
        header = b"[ -f docs/VERSION_HISTORY.md ] || cat > docs/VERSION_HISTORY.md <<'VERSION_HISTORY_EOF'\n"
        _, found, after = source.partition(header)
        if found:
            starter, end, _ = after.partition(b"\nVERSION_HISTORY_EOF\n")
            if not end:
                raise ValueError(f"Unterminated version history starter in {skill}")
            return starter + b"\n"
    return VERSION_HISTORY_STARTER.encode("utf-8")


def starter_bytes(root: Path, tree: str) -> bytes:
    """Read the snapshot's update-self starter without executing its code."""
    found = subprocess.run(
        [
            "git",
            "grep",
            "-l",
            "-E",
            "^_?VERSION_HISTORY_STARTER[[:space:]]*=",
            tree,
            "--",
            ":(glob).agents/skills/update-self/**/update_ledger.py",
            ":(glob).agents/skills/update-self/**/update_self.py",
        ],
        cwd=root,
        stdout=subprocess.PIPE,
        text=True,
    )
    if found.returncode == 1:
        return _starter_from_skill(root, tree)
    found.check_returncode()
    (blob,) = found.stdout.splitlines()
    source = subprocess.check_output(["git", "show", blob], cwd=root)
    for node in ast.parse(source).body:
        match node:
            case ast.Assign(
                targets=[
                    ast.Name(id="_VERSION_HISTORY_STARTER" | "VERSION_HISTORY_STARTER")
                ],
                value=ast.Constant(value=str() as starter),
            ):
                return starter.encode("utf-8")
    raise ValueError(f"Expected a literal version history starter in {blob}")


def write_starter(root: Path, tree: str) -> None:
    contents = starter_bytes(root, tree)
    ledger = root / LEDGER_PATH
    if ledger.parent.is_symlink():
        raise OSError(f"{ledger.parent} must be a directory in the snapshot")
    ledger.parent.mkdir(exist_ok=True)
    ledger.unlink(missing_ok=True)
    ledger.write_bytes(contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assembly_dir", type=Path)
    parser.add_argument(
        "tree", help="Git tree containing the snapshot's built-in skills"
    )
    args = parser.parse_args()
    write_starter(args.assembly_dir, args.tree)
