import os
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from auth_sandbox.mock_latchkey_test import FakeScreenProbe
from auth_sandbox.mock_sign_in_program_test import (
    FAKE_SIGN_IN_COMMAND,
    PLAN_ENV_VAR,
)
from auth_sandbox.primitives import (
    CALLBACK_PAYLOAD_ENV_VAR,
    LATCHKEY_BINARY_ENV_VAR,
    LATCHKEY_GATEWAY_ENV_VAR,
)
from auth_sandbox.runtime_files import SandboxPaths
from auth_sandbox.sign_in_program import SHIMS_DIR_OPTION
from auth_sandbox.sign_in_session import SandboxSession
from auth_sandbox.template_config import render_template_config
from auth_sandbox.testing import (
    CALLBACK_PAYLOAD,
    CONTROL_TOKEN,
    REAL_SIGN_IN_COMMAND,
    SHIMS_SOURCE_DIR,
    FakeSignInFiles,
    build_service_app,
    claim,
    latchkey_on_path,
)
from flask import Flask
from flask.testing import FlaskClient
from loguru import logger


@pytest.fixture
def sandbox_paths(tmp_path: Path) -> SandboxPaths:
    """A booted sandbox's runtime directory: its latchkey directory, and nothing of a user's."""
    paths = SandboxPaths(runtime_dir=tmp_path / "run")
    paths.latchkey_directory.mkdir(parents=True)
    return paths


@pytest.fixture
def fake_sign_in(tmp_path: Path) -> FakeSignInFiles:
    return FakeSignInFiles(
        plan_path=tmp_path / "sign-in-plan.json",
        record_path=tmp_path / "sign-in-record.json",
        release_path=tmp_path / "sign-in-release",
    )


def _fake_sign_in_session(
    paths: SandboxPaths, files: FakeSignInFiles, environment: dict[str, str]
) -> SandboxSession:
    """A session whose sign-in program is the stand-in over the fake latchkey, with the stand-in for ``xdg-open``
    where this library keeps it and not where the image installs it."""
    return SandboxSession(
        paths=paths,
        sign_in_command=(
            *FAKE_SIGN_IN_COMMAND,
            SHIMS_DIR_OPTION,
            str(SHIMS_SOURCE_DIR),
        ),
        base_environment={
            **os.environ,
            **environment,
            PLAN_ENV_VAR: str(files.plan_path),
        },
        stop_grace_seconds=1.0,
    )


@pytest.fixture
def sandbox_session(
    sandbox_paths: SandboxPaths, fake_sign_in: FakeSignInFiles
) -> Iterator[SandboxSession]:
    """A sandbox's session whose sign-in program is the stand-in over the fake latchkey."""
    session = _fake_sign_in_session(sandbox_paths, fake_sign_in, {})
    try:
        yield session
    finally:
        session.shut_down()


@pytest.fixture
def own_browser_session(
    sandbox_paths: SandboxPaths, fake_sign_in: FakeSignInFiles
) -> Iterator[SandboxSession]:
    """The session of a sandbox that was created with a callback payload, so it offers sign-ins in the owner's own
    browser; its sign-in program is the stand-in over the fake latchkey."""
    session = _fake_sign_in_session(
        sandbox_paths, fake_sign_in, {CALLBACK_PAYLOAD_ENV_VAR: CALLBACK_PAYLOAD}
    )
    try:
        yield session
    finally:
        session.shut_down()


@pytest.fixture
def screen_probe() -> FakeScreenProbe:
    """The sandbox's Screen, up unless a test takes it down."""
    return FakeScreenProbe()


@pytest.fixture
def service_app(
    sandbox_session: SandboxSession,
    sandbox_paths: SandboxPaths,
    screen_probe: FakeScreenProbe,
) -> Flask:
    return build_service_app(sandbox_session, sandbox_paths, screen_probe)


@pytest.fixture
def unclaimed_client(service_app: Flask) -> FlaskClient:
    """A caller of a sandbox nobody has claimed."""
    return service_app.test_client()


@pytest.fixture
def client(service_app: Flask, sandbox_paths: SandboxPaths) -> FlaskClient:
    """A caller of a sandbox claimed with ``CONTROL_TOKEN``."""
    claim(sandbox_paths, CONTROL_TOKEN)
    return service_app.test_client()


@pytest.fixture
def own_browser_client(
    own_browser_session: SandboxSession,
    sandbox_paths: SandboxPaths,
    screen_probe: FakeScreenProbe,
) -> FlaskClient:
    """A caller of a claimed sandbox that was created with a callback payload."""
    claim(sandbox_paths, CONTROL_TOKEN)
    return build_service_app(
        own_browser_session, sandbox_paths, screen_probe, CALLBACK_PAYLOAD
    ).test_client()


@pytest.fixture
def logged_messages() -> Iterator[list[str]]:
    """Every message the library logs during the test, at any level, as its sink would write it."""
    messages: list[str] = []
    handle = logger.add(messages.append, level="TRACE")
    try:
        yield messages
    finally:
        logger.remove(handle)


@pytest.fixture
def latchkey_binary() -> str:
    """The real ``latchkey`` on PATH, for the tests that run it; they are skipped where there is none."""
    binary = latchkey_on_path()
    if binary is None:
        pytest.skip("no latchkey on PATH")
    return binary


@pytest.fixture
def booted_sandbox(sandbox_paths: SandboxPaths) -> SandboxPaths:
    """A booted sandbox's runtime directory before the session: the template config, no key, no store."""
    (sandbox_paths.latchkey_directory / "config.json").write_text(
        render_template_config(Path("/bin/true"), datetime.now(timezone.utc))
    )
    return sandbox_paths


@pytest.fixture
def latchkey_without_a_browser(tmp_path: Path, latchkey_binary: str) -> Path:
    """The real latchkey with one thing replaced: its browser sign-in stores a credential for the account
    ``me@example.com`` without opening a browser."""
    executable = tmp_path / "bin" / "latchkey"
    executable.parent.mkdir()
    executable.write_text(
        "#!/bin/sh\n"
        'case "$1 $2" in\n'
        f"  'auth browser') exec '{latchkey_binary}' --account me@example.com auth set \"$3\""
        " -H 'Authorization: Bearer signed-in-token' ;;\n"
        f"  *) exec '{latchkey_binary}' \"$@\" ;;\n"
        "esac\n"
    )
    executable.chmod(0o755)
    return executable


@pytest.fixture
def real_latchkey_session(
    booted_sandbox: SandboxPaths, latchkey_without_a_browser: Path
) -> Iterator[SandboxSession]:
    """A sandbox's session whose sign-in program is the real one, over the real latchkey without its browser."""
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != LATCHKEY_GATEWAY_ENV_VAR
    }
    session = SandboxSession(
        paths=booted_sandbox,
        sign_in_command=REAL_SIGN_IN_COMMAND,
        base_environment={
            **environment,
            LATCHKEY_BINARY_ENV_VAR: str(latchkey_without_a_browser),
        },
    )
    try:
        yield session
    finally:
        session.shut_down()


@pytest.fixture
def real_latchkey_client(
    real_latchkey_session: SandboxSession,
    booted_sandbox: SandboxPaths,
    screen_probe: FakeScreenProbe,
) -> FlaskClient:
    claim(booted_sandbox, CONTROL_TOKEN)
    return build_service_app(
        real_latchkey_session, booted_sandbox, screen_probe
    ).test_client()
