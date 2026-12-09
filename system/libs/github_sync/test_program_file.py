"""The program file the github-sync skill copies into supervisord.conf.d/ holds to the rules every installed program does.

It lives outside ``system/supervisord.conf.d/`` until sync is enabled, so the tests that read every
program there never see it.
"""

import configparser
import shlex
from pathlib import Path
from typing import Final

_PROGRAM_FILE: Final[Path] = Path(__file__).parent / "github-sync.conf"
_PROGRAM: Final[str] = "github-sync"
_OOM_TAG: Final[str] = "system/services/oom_priority/bin/oom_tag_service.py"


def _read() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(_PROGRAM_FILE)
    return parser


def test_the_file_declares_only_the_program_it_is_named_for() -> None:
    """Installed as ``supervisord.conf.d/github-sync.conf``, it must declare that one program, as every drop-in does."""
    assert _read().sections() == [f"program:{_PROGRAM}"]
    assert _PROGRAM_FILE.stem == _PROGRAM


def test_the_program_runs_under_its_oom_band_and_not_under_uv_run() -> None:
    """The OOM tag names the program's band, and ``uv run`` would leave a wrapper process as the one supervisord signals."""
    words = shlex.split(_read()[f"program:{_PROGRAM}"]["command"])
    assert words[:3] == ["python3", _OOM_TAG, _PROGRAM]
    assert "uv run" not in " ".join(words)
