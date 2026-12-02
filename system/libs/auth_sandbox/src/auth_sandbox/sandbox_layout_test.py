"""The sandbox's supervisord config and boot script, as files: what they name has to exist in the tree."""

import configparser
import os
import re
import subprocess
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest
from imbue.mngr_latchkey.service_plugins import PLUGINS_DIR_NAME

from auth_sandbox.image_build import (
    BOOT_SCRIPT_SOURCE,
    CLAIM_WATCHER_COMMAND,
    SERVICE_COMMAND,
    SIGN_IN_BROWSER_SOURCE,
    SUPERVISORD_CONF_SOURCE,
)
from auth_sandbox.primitives import (
    CHROME_ORIGIN_ENV_VAR,
    CONNECT_INFO_PATH,
    FORTRESS_LAUNCHER_PATH,
    INSTALL_DIR,
    LATCHKEY_DIRNAME,
    RUNTIME_DIR,
    SCREEN_PORT,
    SCREEN_SERVICE_URL,
    SCREEN_TOKEN_SHA256_FILENAME,
    SERVICE_PORT,
    SIGN_IN_BROWSER_PATH,
    VENV_DIRNAME,
    WORKSPACE_ROOT,
)

_REPO_ROOT = Path(__file__).resolve().parents[5]
_SECTION_PATTERN = re.compile(
    r"^\[(program|eventlistener|group):([^\]]+)\]", re.MULTILINE
)
_STACK_PROGRAMS = frozenset(
    {"screen-xorg", "screen-pulse", "screen-session", "screen-neko"}
)
_STACK_GROUP = "screen-stack"
_SCREEN_PROGRAM = "screen"
_WATCHER_PROGRAM = "screen-watch"
_SERVICE_PROGRAM = "auth-sandbox-service"
_WORKSPACE_DROPINS = _REPO_ROOT / "system" / "supervisord.conf.d"


def _sandbox_config() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(_REPO_ROOT / SUPERVISORD_CONF_SOURCE)
    return parser


def _included_dropins() -> list[Path]:
    parser = _sandbox_config()
    assert parser.get("supervisord", "nodaemon") == "true"
    included: list[Path] = []
    for pattern in parser.get("include", "files").split():
        path = Path(pattern)
        assert (
            path.is_absolute()
            and path.parent == WORKSPACE_ROOT / "system" / "supervisord.conf.d"
        ), pattern
        included.append(_WORKSPACE_DROPINS / path.name)
    return included


def test_sandbox_supervisord_includes_exactly_the_screens_stack_and_its_watcher() -> (
    None
):
    declared: set[str] = set()
    for dropin in _included_dropins():
        assert dropin.is_file(), dropin
        for kind, name in _SECTION_PATTERN.findall(dropin.read_text()):
            assert kind != "group", dropin
            declared.add(name)
    assert declared == _STACK_PROGRAMS | {_WATCHER_PROGRAM}


def test_sandbox_supervisord_declares_the_two_services_and_the_stacks_group() -> None:
    text = (_REPO_ROOT / SUPERVISORD_CONF_SOURCE).read_text()
    assert _SECTION_PATTERN.findall(text) == [
        ("program", _SCREEN_PROGRAM),
        ("group", _STACK_GROUP),
        ("program", _SERVICE_PROGRAM),
    ]
    parser = _sandbox_config()
    # The group the Screen service drives through supervisorctl, as a workspace's screen.conf declares it.
    workspace_screen = configparser.ConfigParser(interpolation=None)
    workspace_screen.read(_WORKSPACE_DROPINS / "screen.conf")
    assert (
        parser[f"group:{_STACK_GROUP}"]["programs"]
        == workspace_screen[f"group:{_STACK_GROUP}"]["programs"]
    )
    assert (
        set(parser[f"group:{_STACK_GROUP}"]["programs"].split(",")) == _STACK_PROGRAMS
    )

    screen = parser[f"program:{_SCREEN_PROGRAM}"]
    # No registration: a sandbox has no shell. The address comes from SCREEN_LISTEN_HOST, which the boot exports.
    assert screen["command"] == (
        f"{WORKSPACE_ROOT}/.venv/bin/screen-service --no-register --port {SCREEN_PORT}"
    )
    service = parser[f"program:{_SERVICE_PROGRAM}"]
    # Every interface, since Modal's tunnel reaches the service from outside the sandbox.
    assert service["command"] == (
        f"{INSTALL_DIR / VENV_DIRNAME / 'bin' / SERVICE_COMMAND} --host 0.0.0.0 --port {SERVICE_PORT}"
    )
    for program in (screen, service):
        assert program["directory"] == str(WORKSPACE_ROOT)
        assert program["autostart"] == "true"
        assert program["autorestart"] == "true"
        # Each service stops what it started (the stack, a sign-in) when told to stop, so the signal is its alone.
        assert program["stopasgroup"] == "false"


def test_boot_script_parses_runs_strict_and_names_the_contract_paths() -> None:
    boot_script = _REPO_ROOT / BOOT_SCRIPT_SOURCE
    text = boot_script.read_text()
    assert text.startswith("#!/bin/bash\n")
    assert "set -euo pipefail" in text
    assert (
        subprocess.run(
            ["bash", "-n", str(boot_script)],
            capture_output=True,
            text=True,
            check=False,
        ).returncode
        == 0
    )
    assert f'readonly RUNTIME_DIR="{RUNTIME_DIR}"' in text
    assert f'readonly INSTALL_DIR="{INSTALL_DIR}"' in text
    assert f'readonly SCREEN_URL="{SCREEN_SERVICE_URL}"' in text
    assert f"${{{CHROME_ORIGIN_ENV_VAR}:?" in text
    # Nothing about a user comes at create, and the boot generates no key: the session brings its own.
    assert "TOKEN_SHA256=" not in text
    assert "openssl rand" not in text
    # Nothing here runs a command a caller names, or lays out what such a daemon would read.
    for remnant in (
        "owner-exec",
        "OWNER_EXEC",
        "authorized_keys",
        "share.env",
        "MNGR_HOST_DIR",
        "HOST_ID",
    ):
        assert remnant not in text
    assert 'supervisord -n -c "$INSTALL_DIR/supervisord.conf"' in text
    assert '-X POST "$SCREEN_URL/api/start"' in text


def test_boot_script_hands_the_screen_its_sandbox_settings() -> None:
    text = (_REPO_ROOT / BOOT_SCRIPT_SOURCE).read_text()
    exports = text[: text.index("supervisord -n")]
    assert 'export SCREEN_LISTEN_HOST="0.0.0.0"' in exports
    assert (
        f'export SCREEN_OWNER_TOKEN_SHA256_FILE="$RUNTIME_DIR/{SCREEN_TOKEN_SHA256_FILENAME}"'
        in exports
    )
    assert f'export SCREEN_FRAME_ANCESTORS="${CHROME_ORIGIN_ENV_VAR}"' in exports
    assert f'readonly CONNECT_INFO_PATH="{CONNECT_INFO_PATH}"' in text
    assert 'export SCREEN_CONNECT_INFO_PATH="$CONNECT_INFO_PATH"' in exports
    # The Screen's sign-in picture: every browser's codec at high quality, a display exactly the sign-in window
    # (1288x805, plus a row for an even height), the control profile throughout, no panel, and neko as an ICE lite
    # agent.
    assert 'export SCREEN_VIDEO_CODEC="vp8"' in exports
    assert 'export SCREEN_VIDEO_QUALITY="high"' in exports
    assert 'export SCREEN_FIXED_SIZE="1288x806"' in exports
    assert 'export SCREEN_VIDEO_PROFILE="control"' in exports
    assert 'export SCREEN_DESKTOP_PANEL="off"' in exports
    assert 'export SCREEN_ICE_LITE="on"' in exports
    # The connector may write the connect-info file before the script runs: the script never touches it.
    assert text.count("$CONNECT_INFO_PATH") == 1
    assert f'export HOME="{WORKSPACE_ROOT.parent}"' in exports
    # The sandbox's latchkey directory starts as the image's template config and a link to the image's plugins,
    # under the name latchkey loads plugins from, and nothing else.
    assert (
        'cp "$INSTALL_DIR/config.json" "$RUNTIME_DIR/latchkey/config.json"' in exports
    )
    assert (
        f'ln -sfn "$INSTALL_DIR/{PLUGINS_DIR_NAME}" "$RUNTIME_DIR/{LATCHKEY_DIRNAME}/{PLUGINS_DIR_NAME}"'
        in exports
    )


def test_sign_in_browser_script_runs_the_fortress_launcher_with_its_window_at_the_corner() -> (
    None
):
    script = _REPO_ROOT / SIGN_IN_BROWSER_SOURCE
    assert os.access(script, os.X_OK)
    assert SIGN_IN_BROWSER_PATH.name == script.name
    text = script.read_text()
    assert text.startswith("#!/bin/bash\n")
    commands = [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert commands == [
        "set -euo pipefail",
        f'exec {FORTRESS_LAUNCHER_PATH} --window-position=0,0 "$@"',
    ]


def test_boot_script_turns_off_xfwm4s_compositor_before_the_screen_starts_it() -> None:
    text = (_REPO_ROOT / BOOT_SCRIPT_SOURCE).read_text()
    opener = (
        """cat > "$HOME/.config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml" <<'EOF'\n"""
    )
    start = text.index(opener) + len(opener)
    assert start < text.index("supervisord -n")
    channel = ElementTree.fromstring(text[start : text.index("\nEOF\n", start)])
    assert channel.tag == "channel"
    assert channel.get("name") == "xfwm4"
    (general,) = channel.findall("property")
    assert general.get("name") == "general"
    assert [prop.attrib for prop in general] == [
        {"name": "use_compositing", "type": "bool", "value": "false"}
    ]


def test_boot_script_runs_the_claim_watcher_and_ends_the_sandbox_with_it() -> None:
    text = (_REPO_ROOT / BOOT_SCRIPT_SOURCE).read_text()
    assert (
        f'readonly CLAIM_WATCHER="$INSTALL_DIR/{VENV_DIRNAME}/bin/{CLAIM_WATCHER_COMMAND}"'
        in text
    )
    # Started ahead of supervisord, so a claim written right after create is not waiting on the stack.
    assert text.index('"$CLAIM_WATCHER" &') < text.index("supervisord -n")
    assert 'wait -n "$CLAIM_WATCHER_PID" "$SUPERVISORD_PID"' in text
    ending = text[text.index("wait -n") :]
    assert 'kill -TERM "$CLAIM_WATCHER_PID" "$SUPERVISORD_PID"' in ending
    assert ending.rstrip().endswith('exit "$EXIT_STATUS"')


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (None, "must carry the web client origin"),
        ("https://studio.example.com/", "must be a bare origin"),
        ("https://studio.example.com/app", "must be a bare origin"),
        ("https://studio.example.com\nexport X=1", "must be a bare origin"),
        ("https://studio.example.com; frame-ancestors *", "must be a bare origin"),
    ],
)
def test_boot_script_refuses_a_missing_or_malformed_origin_before_writing_anything(
    value: str | None, reason: str
) -> None:
    # Every case is invalid, so the script exits at its checks, ahead of the first write.
    environment = {
        key: item
        for key, item in os.environ.items()
        if not key.startswith("AUTH_SANDBOX_")
    }
    if value is not None:
        environment[CHROME_ORIGIN_ENV_VAR] = value
    completed = subprocess.run(
        ["bash", str(_REPO_ROOT / BOOT_SCRIPT_SOURCE)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode != 0
    assert reason in completed.stderr
