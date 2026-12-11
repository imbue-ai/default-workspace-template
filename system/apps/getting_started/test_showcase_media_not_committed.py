"""Showcase's videos and photos live in the onboarding media bucket (R2), never in this public repository.

The page names every media file by a path under ``SHOWCASE_MEDIA_BASE`` (``frontend/src/views/showcaseApps.ts``);
the files themselves are uploaded to the bucket. A copy for a staging preview goes in the gitignored
``frontend/public/assets/showcase/``. This holds that no video, photo or licensed font file is ever tracked under
the app.
"""

import subprocess
from pathlib import Path
from typing import Final

import pytest

_APP_DIR: Final[Path] = Path(__file__).parent
_MEDIA_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".mp4", ".mov", ".webm", ".gif", ".png", ".jpg", ".jpeg", ".webp", ".woff", ".woff2"}
)


def _tracked_files() -> list[str] | None:
    """The files git tracks under the app, relative to it; None outside a git checkout."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "--", "."], cwd=_APP_DIR, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return [line for line in result.stdout.splitlines() if line != ""]


def test_no_video_photo_or_font_file_is_tracked_under_the_app() -> None:
    tracked = _tracked_files()
    if tracked is None:
        pytest.skip("not a git checkout")
    media = [path for path in tracked if Path(path).suffix.lower() in _MEDIA_SUFFIXES]
    assert media == [], f"media must be served from R2, not committed: {media}"
