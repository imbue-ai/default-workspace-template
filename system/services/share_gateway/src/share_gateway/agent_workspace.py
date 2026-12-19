"""The workspace's own coordinates as a visiting agent needs them: its ids, its name and its apps' origins.

Everything here is read from what the services agent's environment and the
host record already carry (``MNGR_HOST_DIR/data.json`` for the host id, the
primary agent's record for its display name, the registry for each app's
origin label); nothing is invented.
"""

import json
import os
from collections.abc import Sequence
from pathlib import Path

from share_gateway.caddyfile import LOOPBACK_HOSTS
from share_gateway.caddyfile import RegisteredApp
from share_gateway.log import log
from share_gateway.web_client import MACHINE_ORIGIN_APP_NAME

_WORKSPACE_DISPLAY_NAME_LABEL = "workspace_display_name"
_LAUNCH_MODE_LABEL = "launch_mode"
_IMBUE_CLOUD_LAUNCH_MODE = "IMBUE_CLOUD"


class WorkspaceCoordinates:
    """What the join answer and the ``me`` route report about this workspace."""

    def __init__(self, host_id: str, workspace_id: str, display_name: str) -> None:
        self.host_id = host_id
        self.workspace_id = workspace_id
        self.display_name = display_name

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, WorkspaceCoordinates):
            return NotImplemented
        return vars(self) == vars(other)

    def __repr__(self) -> str:
        return f"WorkspaceCoordinates({vars(self)!r})"


def _read_json_object(path: Path) -> dict[str, object]:
    """The JSON object at ``path``; an absent file reads as empty, a record that cannot be read is logged and reads as empty."""
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log(f"Could not read the workspace record at {path}: {exc}")
        return {}
    if not isinstance(raw, dict):
        log(f"The workspace record at {path} is not a JSON object")
        return {}
    return raw


def _host_id_from_record(host_dir: str) -> str:
    if not host_dir:
        return ""
    value = _read_json_object(Path(host_dir) / "data.json").get("host_id")
    return value if isinstance(value, str) else ""


def _label_from_record(agent_state_dir: str, label: str) -> str:
    if not agent_state_dir:
        return ""
    labels = _read_json_object(Path(agent_state_dir) / "data.json").get("labels")
    if not isinstance(labels, dict):
        return ""
    value = labels.get(label)
    return value if isinstance(value, str) else ""


def read_workspace_coordinates(
    environ: "os._Environ[str] | dict[str, str]",
    fallback_display_name: str,
) -> WorkspaceCoordinates:
    """Resolve the coordinates from the environment and the records it points at; missing pieces read as ''."""
    display_name = (
        _label_from_record(environ.get("MNGR_AGENT_STATE_DIR", ""), _WORKSPACE_DISPLAY_NAME_LABEL)
        or fallback_display_name
    )
    return WorkspaceCoordinates(
        host_id=_host_id_from_record(environ.get("MNGR_HOST_DIR", "")),
        workspace_id=environ.get("MNGR_AGENT_ID", ""),
        display_name=display_name,
    )


def read_launch_mode(environ: "os._Environ[str] | dict[str, str]") -> str:
    """Where Imbue Studio created the workspace, as the ``launch_mode`` label on the services agent names it
    (``IMBUE_CLOUD``, ``DOCKER``, ...); '' for a workspace created before the label was stamped."""
    return _label_from_record(environ.get("MNGR_AGENT_STATE_DIR", ""), _LAUNCH_MODE_LABEL)


def is_restarted_only_from_the_desktop(launch_mode: str, apps: Sequence[RegisteredApp]) -> bool:
    """Whether only the Imbue Studio desktop app can restart this workspace.

    The web client restarts an Imbue Cloud workspace through the connector; every other kind runs on the user's own
    computer or cloud account, which only the desktop app reaches. Without a ``launch_mode`` the machine origin is
    the evidence: a doorway on this container's loopback means the user's own computer serves the workspace, and
    anything else could be Imbue Cloud, so it does not count as desktop-only.
    """
    if launch_mode:
        return launch_mode != _IMBUE_CLOUD_LAUNCH_MODE
    machine = next((app for app in apps if app.name == MACHINE_ORIGIN_APP_NAME), None)
    return machine is not None and machine.backend_host in LOOPBACK_HOSTS


def app_origins_for(
    apps: Sequence[RegisteredApp],
    workspace_domain: str,
    app_names: Sequence[str] | None,
) -> list[dict[str, str]]:
    """``[{name, origin}]`` for every grantable app (``app_names`` None) or for the named ones that are registered."""
    origins: list[dict[str, str]] = []
    for app in sorted(apps, key=lambda entry: entry.name):
        if app_names is None:
            if not app.is_grantable:
                continue
        elif app.name not in app_names:
            continue
        origins.append({"name": app.name, "origin": f"https://{app.label}.{workspace_domain}"})
    return origins
