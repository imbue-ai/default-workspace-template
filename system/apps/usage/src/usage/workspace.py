"""What the page needs from the rest of the workspace: account labels, app names, where each app is, and list prices.

Each lookup is cached for a minute and never fails the page: without the chat app, accounts show by id;
without the shell, rows open in the drawer instead of linking out.
"""

import json
import threading
import time
import tomllib
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from imbue.app_sdk.apps import resolve_app_url
from imbue.app_sdk.errors import AppNotRegisteredError, ShellUnreachableError
from loguru import logger
from pydantic import Field, PrivateAttr

from usage.data_types import NO_ACCOUNTS, Accounts, accounts_of_listing
from usage.interfaces import PriceSourceInterface, WorkspaceInterface
from usage.prices import PRICES_PATH, SavedPriceTable

CACHE_SECONDS: Final = 60.0
APP_REGISTRY_PATH: Final = Path("data/.state/apps.toml")
ACCOUNTS_TIMEOUT_SECONDS: Final = 3.0
_LOOKUP_ERRORS: Final = (
    AppNotRegisteredError,
    ShellUnreachableError,
    OSError,
    ValueError,
)


def _app_url(name: str) -> str | None:
    try:
        return resolve_app_url(name)
    except (AppNotRegisteredError, ShellUnreachableError):
        return None


def _load_accounts() -> Accounts:
    chat = _app_url("chat")
    if chat is None:
        return NO_ACCOUNTS
    with urllib.request.urlopen(
        f"{chat}/api/accounts", timeout=ACCOUNTS_TIMEOUT_SECONDS
    ) as response:
        body = json.loads(response.read())
    return accounts_of_listing(body.get("accounts") if isinstance(body, dict) else None)


def _load_app_names() -> frozenset[str]:
    try:
        registry = tomllib.loads(APP_REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return frozenset()
    apps = registry.get("apps")
    return (
        frozenset(
            str(app["name"])
            for app in apps
            if isinstance(app, dict) and app.get("name")
        )
        if isinstance(apps, list)
        else frozenset()
    )


def _load_links(app_names: frozenset[str]) -> dict[str, str | None]:
    links: dict[str, str | None] = {
        "chat": _app_url("chat"),
        "routines": _app_url("routines"),
    }
    for name in app_names:
        links[f"app:{name}"] = _app_url(name)
    return links


class LiveWorkspace(WorkspaceInterface):
    """The workspace's own lookups, each loaded again once ``CACHE_SECONDS`` passed; a failed load keeps the last."""

    price_table: SavedPriceTable = Field(
        default_factory=lambda: SavedPriceTable(path=PRICES_PATH),
        frozen=True,
        description="The chat's saved prices",
    )
    cached_accounts: Accounts = Field(
        default=NO_ACCOUNTS, description="The accounts as last loaded"
    )
    cached_app_names: frozenset[str] = Field(
        default=frozenset(), description="The app names as last loaded"
    )
    cached_links: dict[str, str | None] = Field(
        default_factory=dict, description="The links as last loaded"
    )
    loaded_at: float | None = Field(
        default=None,
        description="When the lookups were last loaded (monotonic seconds)",
    )
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    def accounts(self) -> Accounts:
        self._refresh_when_stale()
        return self.cached_accounts

    def app_names(self) -> frozenset[str]:
        self._refresh_when_stale()
        return self.cached_app_names

    def links(self) -> Mapping[str, str | None]:
        self._refresh_when_stale()
        return self.cached_links

    def prices(self) -> PriceSourceInterface:
        """The chat app's saved list prices, read again when the file changes."""
        return self.price_table

    def _refresh_when_stale(self) -> None:
        with self._lock:
            now = time.monotonic()
            if self.loaded_at is not None and now - self.loaded_at < CACHE_SECONDS:
                return
            self.loaded_at = now
            try:
                self.cached_accounts = _load_accounts()
            except _LOOKUP_ERRORS as e:
                logger.debug(
                    "Usage could not list the accounts: {}: {}", type(e).__name__, e
                )
            self.cached_app_names = _load_app_names()
            try:
                self.cached_links = _load_links(self.cached_app_names)
            except _LOOKUP_ERRORS as e:
                logger.debug(
                    "Usage could not find the apps' links: {}: {}", type(e).__name__, e
                )


class StaticWorkspace(WorkspaceInterface):
    """Fixed lookups, for tests and for a run outside a workspace."""

    fixed_accounts: Accounts = Field(frozen=True, description="The accounts")
    fixed_app_names: frozenset[str] = Field(
        frozen=True, description="The registered apps' names"
    )
    fixed_links: dict[str, str | None] = Field(
        frozen=True, description="Where the chat, routines and apps are"
    )
    fixed_prices: SavedPriceTable = Field(frozen=True, description="The list prices")

    def accounts(self) -> Accounts:
        return self.fixed_accounts

    def app_names(self) -> frozenset[str]:
        return self.fixed_app_names

    def links(self) -> Mapping[str, str | None]:
        return self.fixed_links

    def prices(self) -> PriceSourceInterface:
        return self.fixed_prices
