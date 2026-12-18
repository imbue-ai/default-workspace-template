"""Where a script makes a scratch directory big enough for a copy of the workspace."""

import os
from pathlib import Path

# A workspace's /tmp is a small in-memory disk, not for a copy of the workspace.
_DISK_SCRATCH = Path("/var/tmp")


def scratch_parent() -> Path | None:
    """The parent for a large scratch directory: /var/tmp where it exists, unless an
    explicit TMPDIR decides; None leaves it to the system default."""
    if os.environ.get("TMPDIR") or not _DISK_SCRATCH.is_dir():
        return None
    return _DISK_SCRATCH
