"""How the workspace's scripts launch Fortress, the workspace's Chromium, with no window."""

from pathlib import Path
from typing import Final

FORTRESS_PATH: Final[Path] = Path("/opt/fortress/tilion-fortress/tilion")
HEADLESS_LAUNCH_ARGS: Final[tuple[str, ...]] = (
    "--no-sandbox",
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--single-process",
)


def fortress_executable_path() -> str | None:
    """Fortress where it is installed; elsewhere None, which leaves Playwright to its own browser."""
    return str(FORTRESS_PATH) if FORTRESS_PATH.exists() else None
