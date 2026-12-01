"""The sandbox against the real latchkey CLI (the one setup_system.sh installs in the image): the session lands the
machine's browser state under the session's key K, latchkey describes services as the sign-in reads them, the image's
plugins add their services to a sandbox they are linked into, the script a page is shown with finds what opens a
sign-in's browser, and what a sign-in leaves is a store K opens, which is what the web client carries to the
workspace's machine."""

import base64
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from auth_sandbox.environment import sandbox_identity, sign_in_environment
from auth_sandbox.image_build import ImageBuildSettings, build_steps
from auth_sandbox.image_plugins import install_image_plugins
from auth_sandbox.latchkey_adapter import LatchkeyAdapter, SubprocessLatchkeyRunner
from auth_sandbox.mock_latchkey_test import (
    FakePluginHost,
    FakeScreenBrowser,
    example_plugin,
)
from auth_sandbox.primitives import LATCHKEY_GATEWAY_ENV_VAR, TEMPLATE_CONFIG_PATH
from auth_sandbox.runtime_files import SandboxPaths, write_private_file
from auth_sandbox.screen_browser import CHECK_OPTION, OPEN_SCREEN_PAGE_SCRIPT
from auth_sandbox.session import SessionSettings
from auth_sandbox.sign_in import offers_browser_sign_in
from auth_sandbox.sign_in_session import SandboxSession, SignInState
from auth_sandbox.store_queries import describe_service, stored_accounts
from auth_sandbox.template_config import render_template_config
from auth_sandbox.testing import (
    CONTROL_TOKEN,
    LATCHKEY_KEY,
    bearer,
    fabricate_browser_state,
    list_accounts,
    put_session,
    read_browser_state,
    sign_in_body,
    store_credential,
    wait_for_sign_in_to_end,
)
from flask.testing import FlaskClient
from imbue.mngr_latchkey.core import Latchkey
from imbue.mngr_latchkey.service_plugins import PLUGINS_DIR_NAME
from pydantic import SecretStr

_STATE: dict[str, object] = {"cookies": [{"name": "sid", "value": "1"}], "origins": []}
_KEY = SecretStr(LATCHKEY_KEY)


def _store_environment(paths: SandboxPaths) -> dict[str, str]:
    """The environment a sign-in's queries run under, for the sandbox's store under K."""
    return sign_in_environment(
        os.environ,
        sandbox_identity({}, SessionSettings(fingerprint_seed=None, timezone=None)),
        paths.latchkey_directory,
        _KEY,
    )


def test_a_session_lands_the_machines_browser_state_under_the_sessions_key(
    real_latchkey_client: FlaskClient,
    booted_sandbox: SandboxPaths,
    latchkey_binary: str,
    tmp_path: Path,
) -> None:
    # The machine hands its browser state over already encrypted under K.
    machine_state = fabricate_browser_state(
        latchkey_binary, tmp_path / "machine-state", _KEY, _STATE
    ).read_bytes()

    put_session(
        real_latchkey_client,
        browser_state=base64.b64encode(machine_state).decode("ascii"),
    )

    assert (
        read_browser_state(
            latchkey_binary, booted_sandbox.latchkey_browser_state_path, _KEY
        )
        == _STATE
    )
    # latchkey opens the store directory under K with the state in it, and holds no credential yet.
    assert list_accounts(latchkey_binary, booted_sandbox.latchkey_directory, _KEY) == {}


def test_latchkey_describes_services_and_lists_accounts_as_the_sign_in_reads_them(
    booted_sandbox: SandboxPaths, latchkey_binary: str
) -> None:
    runner = SubprocessLatchkeyRunner()
    environment = _store_environment(booted_sandbox)

    slack = describe_service(runner, latchkey_binary, environment, "slack")
    assert offers_browser_sign_in(slack) is True
    aws = describe_service(runner, latchkey_binary, environment, "aws")
    assert aws["authOptions"] == ["set"]
    assert offers_browser_sign_in(aws) is False
    assert (
        describe_service(runner, latchkey_binary, environment, "no-such-service") == {}
    )

    # A service the machine registered is one latchkey knows once the sign-in has written it into the config.
    name = "custom_https_api_example_com"
    assert describe_service(runner, latchkey_binary, environment, name) == {}
    LatchkeyAdapter(
        latchkey=Latchkey(
            latchkey_binary=latchkey_binary,
            latchkey_directory=booted_sandbox.latchkey_directory,
        ),
        screen_browser=FakeScreenBrowser(),
    ).register_service(
        name,
        {
            "origin": "https://api.example.com",
            "login": None,
            "credential_header": None,
        },
    )
    assert describe_service(runner, latchkey_binary, environment, name) != {}

    assert stored_accounts(runner, latchkey_binary, environment, "slack") == {}
    store_credential(
        latchkey_binary, booted_sandbox.latchkey_directory, _KEY, "slack", "me@example"
    )
    assert list(stored_accounts(runner, latchkey_binary, environment, "slack")) == [
        "me@example"
    ]


def test_latchkey_knows_a_plugins_service_once_the_images_plugins_are_linked_into_the_sandbox(
    booted_sandbox: SandboxPaths, latchkey_binary: str, tmp_path: Path
) -> None:
    plugin = example_plugin()
    (service,) = plugin.services
    image_plugins = install_image_plugins(
        tmp_path / "image", (plugin,), FakePluginHost().fetch_archive
    )
    runner = SubprocessLatchkeyRunner()
    environment = _store_environment(booted_sandbox)
    assert (
        describe_service(runner, latchkey_binary, environment, service.service_name)
        == {}
    )

    # The boot script's link: the image's plugins under the sandbox's latchkey directory.
    (booted_sandbox.latchkey_directory / PLUGINS_DIR_NAME).symlink_to(
        image_plugins, target_is_directory=True
    )

    described = describe_service(
        runner, latchkey_binary, environment, service.service_name
    )
    assert described["baseApiUrls"] == [f"https://{service.service_name}.example.com/"]
    # A plugin adds to what latchkey builds in, and takes nothing away.
    assert describe_service(runner, latchkey_binary, environment, "slack") != {}


def test_the_builds_plugin_check_passes_only_once_the_image_holds_the_plugins(
    latchkey_binary: str, tmp_path: Path
) -> None:
    plugin = example_plugin()
    image = tmp_path / "image"
    image.mkdir()
    (image / TEMPLATE_CONFIG_PATH.name).write_text(
        render_template_config(Path("/bin/true"), datetime.now(timezone.utc))
    )
    check = build_steps(
        ImageBuildSettings(
            latchkey_version="3.27.0",
            install_dir=image,
            plugin_service_names=tuple(
                service.service_name for service in plugin.services
            ),
        )
    )[-1]
    # The check runs the ``latchkey`` on PATH, and leaves its directory behind when it fails.
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != LATCHKEY_GATEWAY_ENV_VAR
    }
    environment["TMPDIR"] = str(tmp_path)

    def run_check() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-c", check.command],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    without_the_plugins = run_check()
    assert without_the_plugins.returncode != 0
    assert "Unknown service:" in without_the_plugins.stderr

    image_plugins = install_image_plugins(
        image, (plugin,), FakePluginHost().fetch_archive
    )
    with_the_plugins = run_check()
    assert with_the_plugins.returncode == 0, with_the_plugins.stderr
    # Removing the check's own directory removed its link, not the plugins the link named.
    assert (image_plugins / plugin.name / "index.js").is_file()


def test_the_script_a_page_is_shown_with_finds_what_opens_a_browser_in_latchkey(
    latchkey_binary: str, node_binary: str
) -> None:
    # What the image build runs, so a latchkey release that moves the two modules fails here first.
    checked = subprocess.run(
        [node_binary, str(OPEN_SCREEN_PAGE_SCRIPT), CHECK_OPTION, latchkey_binary],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert checked.returncode == 0, checked.stderr


def test_what_a_sign_in_leaves_is_a_store_the_sessions_key_opens(
    real_latchkey_client: FlaskClient,
    real_latchkey_session: SandboxSession,
    latchkey_binary: str,
    tmp_path: Path,
) -> None:
    put_session(real_latchkey_client)
    started = real_latchkey_client.post(
        "/sign-in", json=sign_in_body(), headers=bearer(CONTROL_TOKEN)
    )
    assert started.status_code == 202

    assert wait_for_sign_in_to_end(real_latchkey_session) == SignInState.SUCCEEDED
    status = real_latchkey_client.get("/sign-in", headers=bearer(CONTROL_TOKEN))
    assert status.get_json() == {
        "state": "SUCCEEDED",
        "account": "me@example.com",
        "detail": None,
    }

    result = real_latchkey_client.get(
        "/result", headers=bearer(CONTROL_TOKEN)
    ).get_json()
    assert result["account"] == "me@example.com"
    assert LATCHKEY_KEY not in json.dumps(result)
    # The two files, with K beside them, are a latchkey store that holds the one account: the bundle the web
    # client hands the machine.
    carried = tmp_path / "carried"
    carried.mkdir()
    write_private_file(
        carried / "credentials.json.enc", base64.b64decode(result["bundle"]["store"])
    )
    write_private_file(
        carried / "data-format-version",
        base64.b64decode(result["bundle"]["data_format_version"]),
    )
    assert list_accounts(latchkey_binary, carried, _KEY) == {
        "slack": ["me@example.com"]
    }
