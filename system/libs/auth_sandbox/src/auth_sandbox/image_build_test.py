import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from imbue.mngr_latchkey.core import LATCHKEY_MIN_VERSION
from imbue.mngr_latchkey.service_plugins import KNOWN_SERVICE_PLUGIN_SERVICE_NAMES
from pydantic import ValidationError

from auth_sandbox.errors import ImageBuildError
from auth_sandbox.image_build import (
    BOOT_SCRIPT_SOURCE,
    CLAIM_WATCHER_COMMAND,
    DEFAULT_SNAPSHOT_TTL_SECONDS,
    INSTALL_PLUGINS_COMMAND,
    LIBRARY_SOURCE_DIR,
    RENDER_CONFIG_COMMAND,
    SANDBOX_COMMANDS,
    SERVICE_COMMAND,
    SIGN_IN_BROWSER_SOURCE,
    SIGN_IN_PACKAGES_CHECK,
    SUPERVISORD_CONF_SOURCE,
    XDG_OPEN_SHIM_SOURCE,
    ImageBuildSettings,
    build_steps,
    pinned_latchkey_version,
    run_build,
)
from auth_sandbox.mock_latchkey_test import FakeBuildSandbox
from auth_sandbox.primitives import FORTRESS_LAUNCHER_PATH
from auth_sandbox.sign_in_session import SIGN_IN_COMMAND_NAME

_REPO_ROOT = Path(__file__).resolve().parents[5]
_SETTINGS = ImageBuildSettings(latchkey_version="3.27.0")


def test_pinned_latchkey_version_reads_the_setup_scripts_pin() -> None:
    assert pinned_latchkey_version(': "${LATCHKEY_VERSION:=3.27.0}"\n') == "3.27.0"
    # The real pin moves with every latchkey bump, so only its shape is checked here.
    assert re.fullmatch(
        r"\d+\.\d+\.\d+",
        pinned_latchkey_version(
            (_REPO_ROOT / "system" / "scripts" / "setup_system.sh").read_text()
        ),
    )
    with pytest.raises(ImageBuildError):
        pinned_latchkey_version("nothing here")


def test_build_steps_seed_then_screen_then_the_sign_in_pieces_each_checked() -> None:
    commands = [step.command for step in build_steps(_SETTINGS)]
    assert commands[0] == "default-workspace-template-seed"
    assert "git checkout-index -f --stdin" in commands[1]
    assert commands[2].startswith(
        "ENV_CONVERGE_WORKSPACE_DIR=/home/user/workspace bash /home/user/workspace/system/scripts/env.d/2000-screen.sh"
    )
    assert f"test -x {FORTRESS_LAUNCHER_PATH}" in commands[2]
    # The version is read under a throwaway directory and key, inside the substitution that runs latchkey.
    assert commands[3] == (
        'd="$(mktemp -d)" && v="$(LATCHKEY_DIRECTORY="$d" LATCHKEY_ENCRYPTION_KEY="$(openssl rand -base64 32)"'
        ' LATCHKEY_DISABLE_COUNTING=1 latchkey --version)" && rm -rf "$d" && test "$v" = 3.27.0'
    )
    # The library comes from its own lock into its own environment, which no workspace venv carries.
    assert commands[4] == (
        "cd /home/user/workspace && UV_PROJECT_ENVIRONMENT=/opt/auth-sandbox/venv uv sync --locked --no-dev"
        f" --no-editable --python .venv/bin/python --project {LIBRARY_SOURCE_DIR}"
    )
    assert commands[5].startswith("/opt/auth-sandbox/venv/bin/python -c ")
    assert commands[5].endswith(" 3.27.0")
    install = commands[6]
    assert (
        f"install -m 0755 /home/user/workspace/{BOOT_SCRIPT_SOURCE} /opt/auth-sandbox/boot.sh"
        in install
    )
    assert (
        f"install -m 0644 /home/user/workspace/{SUPERVISORD_CONF_SOURCE} /opt/auth-sandbox/supervisord.conf"
        in install
    )
    assert (
        f"install -m 0755 /home/user/workspace/{SIGN_IN_BROWSER_SOURCE} /opt/auth-sandbox/sign-in-browser.sh"
        in install
    )
    # The stand-in for xdg-open goes in a directory of its own, which one program puts on its PATH.
    assert "install -d /opt/auth-sandbox /opt/auth-sandbox/shims" in install
    assert (
        f"install -m 0755 /home/user/workspace/{XDG_OPEN_SHIM_SOURCE} /opt/auth-sandbox/shims/xdg-open"
        in install
    )
    assert "bash -n /opt/auth-sandbox/boot.sh" in install
    assert "bash -n /opt/auth-sandbox/sign-in-browser.sh" in install
    assert "bash -n /opt/auth-sandbox/shims/xdg-open" in install
    for name in SANDBOX_COMMANDS:
        assert f"test -x /opt/auth-sandbox/venv/bin/{name}" in install
    # Nothing is linked onto PATH: no caller names a command for a sandbox to run.
    assert "ln -s" not in install
    assert "/usr/local/bin" not in install
    assert commands[7] == (
        "/opt/auth-sandbox/venv/bin/auth-sandbox-render-config"
        " --browser-executable /opt/auth-sandbox/sign-in-browser.sh /opt/auth-sandbox/config.json"
    )
    assert "latchkey ensure-browser --source existing-config" in commands[8]
    assert "LATCHKEY_ENCRYPTION_KEY=" in commands[8]
    # The plugins land beside the template config, under the name latchkey reads them by.
    assert commands[9] == (
        "/opt/auth-sandbox/venv/bin/auth-sandbox-install-plugins /opt/auth-sandbox"
    )
    assert len(commands) == 11


def test_build_steps_check_every_plugin_service_from_a_directory_laid_out_as_the_boot_lays_one_out() -> (
    None
):
    settings = ImageBuildSettings(
        latchkey_version="3.27.0", plugin_service_names=("first", "second")
    )
    check = build_steps(settings)[-1]
    environment = (
        'LATCHKEY_DIRECTORY="$d" LATCHKEY_ENCRYPTION_KEY="$(openssl rand -base64 32)"'
        " LATCHKEY_DISABLE_COUNTING=1"
    )
    assert check.command == (
        'd="$(mktemp -d)" && cp /opt/auth-sandbox/config.json "$d/config.json"'
        ' && ln -s /opt/auth-sandbox/plugins "$d/plugins"'
        f" && {environment} latchkey services info first --offline >/dev/null"
        f" && {environment} latchkey services info second --offline >/dev/null"
        ' && rm -rf "$d"'
    )
    assert check.description.endswith(": first, second")


def test_the_build_checks_the_services_of_the_plugins_its_mngr_latchkey_pins() -> None:
    assert len(KNOWN_SERVICE_PLUGIN_SERVICE_NAMES) > 0
    assert _SETTINGS.plugin_service_names == tuple(
        sorted(KNOWN_SERVICE_PLUGIN_SERVICE_NAMES)
    )
    check = build_steps(_SETTINGS)[-1].command
    for name in KNOWN_SERVICE_PLUGIN_SERVICE_NAMES:
        assert f" latchkey services info {name} --offline " in check


def test_build_steps_install_files_this_library_ships() -> None:
    for source in (
        BOOT_SCRIPT_SOURCE,
        SIGN_IN_BROWSER_SOURCE,
        SUPERVISORD_CONF_SOURCE,
        XDG_OPEN_SHIM_SOURCE,
    ):
        assert (_REPO_ROOT / source).is_file(), source
    assert (_REPO_ROOT / LIBRARY_SOURCE_DIR / "uv.lock").is_file()


def test_the_sandboxs_commands_are_this_librarys_console_scripts() -> None:
    scripts = tomllib.loads(
        (_REPO_ROOT / LIBRARY_SOURCE_DIR / "pyproject.toml").read_text()
    )["project"]["scripts"]
    assert set(scripts) == {
        *SANDBOX_COMMANDS,
        RENDER_CONFIG_COMMAND,
        INSTALL_PLUGINS_COMMAND,
    }
    assert set(SANDBOX_COMMANDS) == {
        SERVICE_COMMAND,
        SIGN_IN_COMMAND_NAME,
        CLAIM_WATCHER_COMMAND,
    }


def test_run_build_runs_every_step_in_order_then_snapshots() -> None:
    sandbox = FakeBuildSandbox(image_id="im-123")
    assert run_build(sandbox, _SETTINGS) == "im-123"
    assert sandbox.commands == [step.command for step in build_steps(_SETTINGS)]
    assert sandbox.snapshot_count == 1


def test_run_build_keeps_the_image_a_year_unless_its_settings_name_another_lifetime() -> (
    None
):
    assert DEFAULT_SNAPSHOT_TTL_SECONDS == 365 * 24 * 3600
    kept_by_default = FakeBuildSandbox()
    run_build(kept_by_default, _SETTINGS)
    assert kept_by_default.snapshot_ttls_seconds == [365 * 24 * 3600]

    kept_a_day = FakeBuildSandbox()
    run_build(
        kept_a_day,
        ImageBuildSettings(latchkey_version="3.27.0", snapshot_ttl_seconds=86400),
    )
    assert kept_a_day.snapshot_ttls_seconds == [86400]


@pytest.mark.parametrize("ttl_seconds", [0, -1])
def test_the_images_lifetime_is_a_positive_number_of_seconds(ttl_seconds: int) -> None:
    with pytest.raises(ValidationError):
        ImageBuildSettings(latchkey_version="3.27.0", snapshot_ttl_seconds=ttl_seconds)


def test_run_build_stops_at_the_first_failing_step_and_never_snapshots() -> None:
    sandbox = FakeBuildSandbox(failing_command_fragments=("latchkey --version",))
    with pytest.raises(
        ImageBuildError, match="check the image carries latchkey 3.27.0: exited 1"
    ):
        run_build(sandbox, _SETTINGS)
    assert len(sandbox.commands) == 4
    assert sandbox.snapshot_count == 0


def _sign_in_packages_check_exit_code(latchkey_version: str) -> int:
    """The exit code of the image build's sign-in packages check for a pinned latchkey version."""
    return subprocess.run(
        [sys.executable, "-c", SIGN_IN_PACKAGES_CHECK, latchkey_version], check=False
    ).returncode


def test_the_sign_in_packages_check_refuses_a_latchkey_below_the_floor_the_venv_enforces() -> (
    None
):
    assert _sign_in_packages_check_exit_code(LATCHKEY_MIN_VERSION) == 0
    assert _sign_in_packages_check_exit_code("0.0.1") == 1


def test_the_setup_scripts_latchkey_pin_passes_the_check_the_image_build_runs_on_it() -> (
    None
):
    pinned_version = pinned_latchkey_version(
        (_REPO_ROOT / "system" / "scripts" / "setup_system.sh").read_text()
    )
    assert _sign_in_packages_check_exit_code(pinned_version) == 0, (
        f"system/scripts/setup_system.sh pins latchkey {pinned_version}, below the {LATCHKEY_MIN_VERSION} "
        "the pinned imbue-mngr-latchkey accepts: no sign-in sandbox image can be built from this tree. "
        "Move LATCHKEY_VERSION in setup_system.sh up to it."
    )
