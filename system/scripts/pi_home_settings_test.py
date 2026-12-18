"""Tests for the env.d unit that pins pi's terminal mode, cache warming and built-in extensions."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

_UNIT = Path(__file__).parent / "env.d" / "1150-pi-home-settings.sh"
_PINNED = {
    "tuiMode": "regular",
    "cacheWarming": "streaming",
    "extensions": ["-builtin:mcp", "-builtin:codemode", "-builtin:tool-search"],
}


def _run_unit(agent_home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_UNIT)],
        env={**os.environ, "PI_AGENT_HOME": str(agent_home)},
        capture_output=True,
        text=True,
        check=False,
    )


def _settings_after_unit(
    tmp_path: Path, settings: dict[str, Any] | None
) -> dict[str, Any]:
    agent_home = tmp_path / ".pi" / "agent"
    if settings is not None:
        agent_home.mkdir(parents=True)
        (agent_home / "settings.json").write_text(json.dumps(settings))
    result = _run_unit(agent_home)
    assert result.returncode == 0, result.stderr
    return json.loads((agent_home / "settings.json").read_text())


def test_a_home_with_no_settings_gets_the_pinned_ones(tmp_path: Path) -> None:
    assert _settings_after_unit(tmp_path, None) == _PINNED


def test_the_seeded_settings_are_kept_beside_the_pinned_ones(tmp_path: Path) -> None:
    seeded = {
        "defaultProvider": "openrouter",
        "defaultModel": "z-ai/glm-5.3",
        "packages": ["npm:pi-subagents@0.45.0"],
    }

    assert _settings_after_unit(tmp_path, seeded) == {**seeded, **_PINNED}


def test_a_value_the_user_set_wins(tmp_path: Path) -> None:
    users = {
        "tuiMode": "fullscreen",
        "cacheWarming": "idle",
        "extensions": [
            "/home/user/my-extension.ts",
            "+builtin:mcp",
            "builtin:codemode",
        ],
    }

    assert _settings_after_unit(tmp_path, users) == {
        **users,
        "extensions": [*users["extensions"], "-builtin:tool-search"],
    }


def test_a_second_run_leaves_the_file_untouched(tmp_path: Path) -> None:
    agent_home = tmp_path / ".pi" / "agent"
    agent_home.mkdir(parents=True)
    settings = agent_home / "settings.json"
    settings.write_text(json.dumps({"defaultModel": "z-ai/glm-5.3"}))
    assert _run_unit(agent_home).returncode == 0
    first_write = settings.stat()

    second = _run_unit(agent_home)

    assert second.returncode == 0, second.stderr
    assert "satisfied" in second.stdout
    assert settings.stat().st_ino == first_write.st_ino
    assert settings.stat().st_mtime_ns == first_write.st_mtime_ns
