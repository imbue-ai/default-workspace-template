"""What a reply cost at the model's public list price, for a harness that does not price its replies itself.

The prices come from LiteLLM's community-maintained table of model prices (``PRICES_URL``), which lists
current models from every provider. The chat keeps the downloaded table, as fetched, beside its other
state (``data/.apps/chat/model_prices.json``, with where and when it came from) and refetches it at most
once a day in the background; a failed fetch keeps the saved copy. With no saved copy, or a model the
table does not list, a reply has no estimate, so the card shows no cost rather than a guess.

An estimate is the reply's fresh input, cache writes, cache reads and output, each at its own price. It
leaves out what the table does not model per reply (long-context tiers, batch or priority discounts), which
is why the card labels it an estimate.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from typing import Final

import httpx
from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.mngr.utils.file_utils import atomic_write

PRICES_URL: Final[str] = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
MODEL_PRICES_FILENAME: Final[str] = "model_prices.json"
# How old the saved table may get before the next lookup refetches it, and how long a failed fetch waits.
_MAX_AGE_SECONDS: Final[float] = 24 * 3600.0
_RETRY_SECONDS: Final[float] = 3600.0
_FETCH_TIMEOUT_SECONDS: Final[float] = 30.0
# The provider prefixes the table files a model under when it does not list the bare id (gemini's are only
# under ``gemini/``).
_PROVIDER_PREFIXES: Final[tuple[str, ...]] = ("", "anthropic/", "openai/", "gemini/")


@pure
def price_of(prices: Mapping[str, Any], model: str) -> Mapping[str, Any] | None:
    """The table's entry for ``model``: the bare id, else under a provider prefix; None when it lists neither.

    A context-size tag a harness adds to the id (claude's ``[1m]``) is dropped first.
    """
    bare = model.split("[", 1)[0].strip()
    if not bare:
        return None
    for prefix in _PROVIDER_PREFIXES:
        entry = prices.get(f"{prefix}{bare}")
        if isinstance(entry, dict) and nonnegative_amount(entry.get("input_cost_per_token")) is not None:
            return entry
    return None


@pure
def estimate_reply_cost(prices: Mapping[str, Any], model: str | None, usage: Mapping[str, Any]) -> float | None:
    """What one reply cost at list price, from its ``usage`` (the harness-neutral token counts); None when unknown.

    A cache write or read the table gives no price for is charged at the input price.
    """
    if model is None:
        return None
    entry = price_of(prices, model)
    if entry is None:
        return None
    input_rate = nonnegative_amount(entry.get("input_cost_per_token"))
    output_rate = nonnegative_amount(entry.get("output_cost_per_token"))
    if input_rate is None or output_rate is None:
        return None
    write_rate = nonnegative_amount(entry.get("cache_creation_input_token_cost"))
    read_rate = nonnegative_amount(entry.get("cache_read_input_token_cost"))
    return (
        token_count(usage.get("input_tokens")) * input_rate
        + token_count(usage.get("cache_write_tokens")) * (write_rate if write_rate is not None else input_rate)
        + token_count(usage.get("cache_read_tokens")) * (read_rate if read_rate is not None else input_rate)
        + token_count(usage.get("output_tokens")) * output_rate
    )


@pure
def nonnegative_amount(value: Any) -> float | None:
    """A price, rate or cost as a transcript or the price table records it; None when it is not a number >= 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


@pure
def token_count(value: Any) -> int:
    """A token count as a transcript records it; 0 when it is not a number >= 0."""
    amount = nonnegative_amount(value)
    return int(amount) if amount is not None else 0


class ModelPriceTable(MutableModel):
    """The saved price table, loaded once and refetched in the background when it is more than a day old."""

    path: Path = Field(frozen=True, description="Where the table is saved as fetched, with its source and fetch time")
    url: str = Field(default=PRICES_URL, frozen=True, description="Where the table is fetched from")
    is_fetching: bool = Field(default=True, frozen=True, description="Whether a stale table is fetched again")

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _prices: Mapping[str, Any] | None = PrivateAttr(default=None)
    _fetched_at: float | None = PrivateAttr(default=None)
    _is_loaded: bool = PrivateAttr(default=False)
    _is_refresh_running: bool = PrivateAttr(default=False)
    _next_try_at: float = PrivateAttr(default=0.0)
    _listeners: list[Callable[[], None]] = PrivateAttr(default_factory=list)

    def add_listener(self, listener: Callable[[], None]) -> None:
        """Call ``listener`` (on the fetching thread) each time a newly fetched table that differs replaces the saved one.

        Listeners run one after another, after the table is in place; one that raises is logged and the rest still run.
        """
        with self._lock:
            self._listeners.append(listener)

    def prices(self) -> Mapping[str, Any]:
        """The table as last saved ({} before the first fetch lands); starts a refetch when it is stale."""
        with self._lock:
            if not self._is_loaded:
                self._is_loaded = True
                self._prices, self._fetched_at = _read_saved(self.path)
            is_stale = self._fetched_at is None or time.time() - self._fetched_at > _MAX_AGE_SECONDS
            should_fetch = (
                self.is_fetching and is_stale and not self._is_refresh_running and time.time() >= self._next_try_at
            )
            if should_fetch:
                self._is_refresh_running = True
            prices = self._prices or {}
        if should_fetch:
            threading.Thread(target=self._refresh, name="model-prices-refresh", daemon=True).start()
        return prices

    def _refresh(self) -> None:
        """Fetch and save the table, then tell the listeners when it differs from the one it replaces; the refresh
        ends however the fetch went."""
        fetched: tuple[Mapping[str, Any], float] | None = None
        try:
            fetched = self._fetch_and_save()
        finally:
            with self._lock:
                self._is_refresh_running = False
                is_changed = False
                if fetched is None:
                    self._next_try_at = time.time() + _RETRY_SECONDS
                else:
                    # A day's refetch usually brings the same table: re-pricing every chat for it would move nothing.
                    is_changed = fetched[0] != (self._prices or {})
                    self._prices, self._fetched_at = fetched
                listeners = list(self._listeners) if is_changed else []
        # The new table is in place before any listener runs, so one that fails costs no prices; each runs under a
        # logged catch of its own, so one that raises stops none of the others.
        for listener in listeners:
            logger.catch(message="A listener of the model price table failed")(listener)()

    def _fetch_and_save(self) -> tuple[Mapping[str, Any], float] | None:
        """The fetched table and when it was fetched, saved beside the chat's state; None when the fetch failed."""
        try:
            response = httpx.get(self.url, timeout=_FETCH_TIMEOUT_SECONDS, follow_redirects=True)
            response.raise_for_status()
        except httpx.HTTPError as error:
            logger.warning("Could not fetch the model price table from {}: {}", self.url, error)
            return None
        try:
            prices = response.json()
        except ValueError as error:
            logger.warning("Could not parse the model price table from {}: {}", self.url, error)
            return None
        if not isinstance(prices, dict) or not prices:
            logger.warning("Ignored the model price table from {}: it is not a non-empty JSON object", self.url)
            return None
        fetched_at = time.time()
        try:
            atomic_write(self.path, json.dumps({"source_url": self.url, "fetched_at": fetched_at, "prices": prices}))
        except OSError as error:
            logger.warning("Could not save the model price table to {}: {}", self.path, error)
            return None
        return prices, fetched_at


def _read_saved(path: Path) -> tuple[Mapping[str, Any] | None, float | None]:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError) as error:
        logger.warning("Could not read the saved model price table {}: {}", path, error)
        return None, None
    if not isinstance(data, dict) or not isinstance(data.get("prices"), dict):
        return None, None
    fetched_at = data.get("fetched_at")
    return data["prices"], float(fetched_at) if isinstance(fetched_at, (int, float)) else None
