#!/usr/bin/env python3
"""Entry point for :mod:`publish_template_skill.validate_template`."""

import sys
from pathlib import Path

# Kept as a stub: the assembly worker and the lead run this path without the workspace venv
# (`uv run --no-project`), so the package beside scripts/ is put on sys.path here.
# import-path: no-venv -- the publish flow runs it under `uv run --no-project`, since the assembly worktree's reset removes its .venv
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from publish_template_skill.validate_template import main

if __name__ == "__main__":
    sys.exit(main())
