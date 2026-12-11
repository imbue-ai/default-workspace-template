"""Write the canonical empty ledger into a template assembly directory."""

import argparse
from pathlib import Path

from update_self_skill.update_ledger import VERSION_HISTORY_STARTER

STARTER_BYTES = VERSION_HISTORY_STARTER.encode("utf-8")
LEDGER_PATH = Path("docs/VERSION_HISTORY.md")


def write_starter(root: Path) -> None:
    ledger = root / LEDGER_PATH
    if ledger.parent.is_symlink():
        raise OSError(f"{ledger.parent} must be a directory in the snapshot")
    ledger.parent.mkdir(exist_ok=True)
    ledger.unlink(missing_ok=True)
    ledger.write_bytes(STARTER_BYTES)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assembly_dir", type=Path)
    write_starter(parser.parse_args().assembly_dir)
