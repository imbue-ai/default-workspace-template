"""Invariants of the ``[agent_types.grok]`` block in ``.mngr/settings.toml``, loaded through mngr's own config loader."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from imbue.concurrency_group.concurrency_group import ConcurrencyGroup
from imbue.mngr.config.agent_config_registry import resolve_agent_type
from imbue.mngr.config.loader import load_config
from imbue.mngr.main import get_or_create_plugin_manager
from imbue.mngr.primitives import AgentTypeName
from imbue.mngr_grok.grok_config import (
    STATUS_LINE_SCRIPT_RELATIVE_PATH,
    build_config_toml,
)

_REPO_ROOT = Path(__file__).parents[1]
_SETTINGS_PATH = _REPO_ROOT / ".mngr" / "settings.toml"
_OOM_LAUNCHER_COMMAND = "python3 ${MNGR_AGENT_WORK_DIR:-.}/system/services/oom_priority/bin/agent_oom_launch.py grok"
_PRIVACY_BANNER_ACKED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _load_grok_agent_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    config_dir = tmp_path / ".mngr"
    config_dir.mkdir()
    # The opt-in is a top-level key, so it goes ahead of the committed file's tables.
    (config_dir / "settings.toml").write_text(
        "is_allowed_in_pytest = true\n" + _SETTINGS_PATH.read_text()
    )
    monkeypatch.setenv("MNGR_PROJECT_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path / "host"))
    with ConcurrencyGroup(name="grok-settings-test") as cg:
        context = load_config(get_or_create_plugin_manager(), cg, strict=True)
    resolved = resolve_agent_type(AgentTypeName("grok"), context.config)
    return resolved.agent_config.model_dump(mode="json")


def _render_grok_config_toml(settings_overrides: dict[str, Any]) -> dict[str, Any]:
    """The config.toml body mngr renders for a new grok agent."""
    return build_config_toml(
        model=None,
        reasoning_effort=None,
        is_auto_allow_permissions=True,
        is_self_update_disabled=True,
        is_memory_enabled=False,
        is_isolated_from_claude_config=True,
        subagent_names_to_disable=(),
        enabled_claude_plugin_keys=(),
        privacy_banner_acked_at=_PRIVACY_BANNER_ACKED_AT,
        existing_agent_config_text="",
        user_config_text="",
        settings_overrides=settings_overrides,
        is_settings_narrowing_allowed=False,
        previously_rendered_model_settings={},
        status_line_command_path=Path("agent") / STATUS_LINE_SCRIPT_RELATIVE_PATH,
    ).body


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        pytest.param("share_auth", True, id="never_turns_shared_auth_off"),
        pytest.param(
            "command",
            _OOM_LAUNCHER_COMMAND,
            id="launches_through_the_oom_band_launcher",
        ),
        pytest.param("version", None, id="pins_no_version"),
    ],
)
def test_grok_block_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str, expected: object
) -> None:
    assert _load_grok_agent_config(tmp_path, monkeypatch)[field] == expected


def test_grok_settings_overrides_keep_every_key_mngr_renders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_overrides = _load_grok_agent_config(tmp_path, monkeypatch)[
        "settings_overrides"
    ]
    rendered = _render_grok_config_toml({})

    patched = _render_grok_config_toml(settings_overrides)

    assert patched["features"] == {**rendered["features"], "backend_tools": False}
    assert patched["disable_web_search"] is True
    assert {
        key: value
        for key, value in patched.items()
        if key not in ("features", "disable_web_search", "permission")
    } == {key: value for key, value in rendered.items() if key != "features"}


def test_grok_file_tools_are_denied_the_secrets_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_overrides = _load_grok_agent_config(tmp_path, monkeypatch)[
        "settings_overrides"
    ]
    assert settings_overrides["permission"] == {
        "deny": ["Read(**/.secrets/**)", "Read(**/.mcpc/**)"]
    }
