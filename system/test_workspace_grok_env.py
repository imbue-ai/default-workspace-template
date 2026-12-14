"""No workspace-wide export sets one of grok's own variables."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).parents[1]
_SETTINGS_PATH = _REPO_ROOT / ".mngr" / "settings.toml"
_DOCKERFILE_PATH = _REPO_ROOT / "system" / "Dockerfile"
_SUPERVISORD_MAIN_CONF_PATH = _REPO_ROOT / "system" / "supervisord.conf"
_SUPERVISORD_CONF_DIR = _REPO_ROOT / "system" / "supervisord.conf.d"
# CLEANUP: drop GROK_AGENT_HOST_RUNTIME_DIR and the docstring's runtime clause below once a pinned grok starts from a runtime in an image layer (`grok local-admission unpack` after `docker commit` exits 0).
_GROK_VARIABLES = frozenset(
    {"GROK_AUTH_PATH", "XAI_API_KEY", "GROK_HOME", "GROK_AGENT_HOST_RUNTIME_DIR"}
)
_EXPORT_KEYS = frozenset({"env", "host_env", "pass_env", "pass_host_env"})
_DOCKERFILE_EXPORT_RE = re.compile(
    r"^\s*(?:ENV|ARG)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE
)
_SUPERVISORD_ENVIRONMENT_RE = re.compile(r"^\s*environment\s*=(.*)$", re.MULTILINE)
_SUPERVISORD_VARIABLE_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=")


def _exported_names(value: Any) -> list[str]:
    """The variable names an export value sets: a table's keys, or each list entry up to its `=`."""
    if isinstance(value, dict):
        return list(value.keys())
    if isinstance(value, list):
        return [entry.split("=", 1)[0] for entry in value if isinstance(entry, str)]
    return []


def _settings_export_names(value: Any) -> list[str]:
    """Every variable name an ``_EXPORT_KEYS`` key, or its ``__extend``, sets at any depth."""
    if isinstance(value, dict):
        names: list[str] = []
        for key, child in value.items():
            if key.removesuffix("__extend") in _EXPORT_KEYS:
                names.extend(_exported_names(child))
            names.extend(_settings_export_names(child))
        return names
    if isinstance(value, list):
        return [name for child in value for name in _settings_export_names(child)]
    return []


def test_no_workspace_wide_export_names_a_grok_variable() -> None:
    """None overrides the login and grok home mngr gives each agent, or moves grok's runtime off the volume.

    Outside the volume, the runtime lands in an image layer on a docker commit, which keeps file times only
    to the second, and grok then fails to replace it as stale.
    """
    settings_names = _settings_export_names(tomllib.loads(_SETTINGS_PATH.read_text()))
    dockerfile_names = _DOCKERFILE_EXPORT_RE.findall(_DOCKERFILE_PATH.read_text())
    supervisord_names = [
        name
        for conf_path in (
            _SUPERVISORD_MAIN_CONF_PATH,
            *sorted(_SUPERVISORD_CONF_DIR.glob("*.conf")),
        )
        for environment in _SUPERVISORD_ENVIRONMENT_RE.findall(conf_path.read_text())
        for name in _SUPERVISORD_VARIABLE_RE.findall(environment)
    ]

    assert "MNGR_AGENT_ROLE" in settings_names
    assert "XDG_CACHE_HOME" in dockerfile_names
    assert "MNGR_ALLOW_UNKNOWN_CONFIG" in supervisord_names
    assert "MALLOC_ARENA_MAX" in supervisord_names
    assert _GROK_VARIABLES.isdisjoint(
        [*settings_names, *dockerfile_names, *supervisord_names]
    )
