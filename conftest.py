from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final, NoReturn

import pytest
from app_manifest.selection import read_projectless_user_apps
from playwright.sync_api import Browser, BrowserContext, ViewportSize, sync_playwright
from workspace_bare_scripts import user_packages

# The workspace's browser engine is Fortress (a stealth-patched Chromium fork)
# provisioned by env-converge before any agent starts. Playwright's browser-cache
# lookup only auto-discovers builds Playwright downloaded itself, so a launch has
# to name this binary explicitly. Every suite collected under the repo root
# inherits this override, so `module_browser` drives Fortress with no per-app
# setup. The `chat` and `system_interface` apps are NOT under it: the root pytest
# config ignores them and each runs from its own directory.
FORTRESS_CHROMIUM_PATH = Path("/opt/fortress/tilion-fortress/tilion")

# A user package, and a built-in package the root workspace excludes, is a standalone
# project whose tests run from its own directory and venv; collected here they would
# import packages the root venv does not have. A user app that is no Python project has
# no venv at all, and a test file it holds was written for its publisher's environment.
_UNCOLLECTED_DIRECTORIES: Final[tuple[Path, ...]] = tuple(
    (Path(__file__).parent / relative).resolve()
    for relative in (
        *user_packages.user_packages(Path(__file__).parent),
        *user_packages.built_in_standalone_projects(Path(__file__).parent),
        *read_projectless_user_apps(Path(__file__).parent),
    )
)


def pytest_ignore_collect(collection_path: Path) -> bool | None:
    resolved = collection_path.resolve()
    if any(
        resolved.is_relative_to(directory) for directory in _UNCOLLECTED_DIRECTORIES
    ):
        return True
    return None


# The phone the plan's e2e sizes name (an iPhone 15 in portrait), with touch.
_PHONE_VIEWPORT: Final[ViewportSize] = {"width": 393, "height": 852}
_DESKTOP_WINDOW_VIEWPORT: Final[ViewportSize] = {"width": 900, "height": 700}


@pytest.fixture(scope="session")
def browser_type_launch_args(
    browser_type_launch_args: dict[str, Any],
) -> dict[str, Any]:
    # Without Fortress (CI, a developer laptop) leave the launch args untouched
    # so Playwright falls through to its own managed browser. Never skip on
    # browser absence: a browser that cannot launch must fail the run loudly.
    if not FORTRESS_CHROMIUM_PATH.exists():
        return browser_type_launch_args
    return {**browser_type_launch_args, "executable_path": str(FORTRESS_CHROMIUM_PATH)}


@pytest.fixture(scope="session")
def playwright() -> NoReturn:
    """Refuses pytest-playwright's session Playwright, which its `browser`, `context`
    and `page` all stand on: its asyncio loop stays running in the worker until the
    session ends, so every later browser test there fails. Fails only the test that
    asks for it."""
    pytest.fail(
        "pytest-playwright's page, context and browser fixtures break every later "
        "browser test in this worker; use `module_browser` from the root conftest.py",
        pytrace=False,
    )


@pytest.fixture(scope="module")
def module_browser(browser_type_launch_args: dict[str, Any]) -> Iterator[Browser]:
    """A Chromium for one test module, closed with its Playwright when the module ends.

    Use it rather than pytest-playwright's `browser` or `page`: those live for the
    whole session, and their sync Playwright keeps an asyncio loop running in the
    worker's main thread until then, so every later `asyncio.run` in the worker fails.
    """
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**browser_type_launch_args)
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def phone_context(module_browser: Browser) -> Iterator[BrowserContext]:
    """A touch-enabled mobile browser context the size of a phone.

    ``is_mobile`` makes Chromium honour the page's viewport tag, as a phone does;
    without it the page is laid out at the context's width whatever the tag says.
    """
    context = module_browser.new_context(
        viewport=_PHONE_VIEWPORT, has_touch=True, is_mobile=True
    )
    try:
        yield context
    finally:
        context.close()


@pytest.fixture
def desktop_context(module_browser: Browser) -> Iterator[BrowserContext]:
    """A browser context the size of a window on a desktop."""
    context = module_browser.new_context(viewport=_DESKTOP_WINDOW_VIEWPORT)
    try:
        yield context
    finally:
        context.close()
