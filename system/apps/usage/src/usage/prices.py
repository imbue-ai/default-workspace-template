"""List-price estimates for replies that reported no cost, from the chat app's saved price table.

The chat app saves LiteLLM's ``model_prices_and_context_window.json`` as
``{"source_url": .., "fetched_at": .., "prices": {<model id>: {"input_cost_per_token": .., ...}}}``. Pricing happens
when the page asks, so a newer table re-prices history without re-reading any source. This is the only code that
knows the table's shape; a missing or broken file means no estimates.
"""

import json
import threading
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from pydantic import Field, PrivateAttr

from usage.data_types import ModelPrice, TokenCounts, cost_at, usd_of
from usage.interfaces import PriceSourceInterface

# Relative to the workspace root, where the app runs (as workspace.py's registry path is).
PRICES_PATH: Final = Path("data/.apps/chat/model_prices.json")
PROVIDER_PREFIXES: Final = ("anthropic/", "openai/", "gemini/")


def _rate(value: Any) -> Decimal | None:
    rate = usd_of(value)
    return None if rate is None or rate < 0 else rate


def _price_of(entry: Any) -> ModelPrice | None:
    if not isinstance(entry, dict):
        return None
    input_rate = _rate(entry.get("input_cost_per_token"))
    if input_rate is None:
        return None
    output_rate = _rate(entry.get("output_cost_per_token"))
    cache_read = _rate(entry.get("cache_read_input_token_cost"))
    cache_write = _rate(entry.get("cache_creation_input_token_cost"))
    return ModelPrice(
        input=input_rate,
        output=output_rate if output_rate is not None else Decimal(0),
        cache_read=cache_read if cache_read is not None else input_rate,
        cache_write=cache_write if cache_write is not None else input_rate,
    )


def parse_prices(text: str) -> dict[str, Any]:
    """The ``prices`` mapping of a saved price table; {} when it does not parse."""
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    prices = data.get("prices") if isinstance(data, dict) else None
    return prices if isinstance(prices, dict) else {}


def find_price(prices: Mapping[str, Any], model: str | None) -> ModelPrice | None:
    """The model's price: its id up to any ``[``, bare and then under each provider prefix; None when not listed."""
    if not model:
        return None
    bare = model.split("[", 1)[0].strip()
    if not bare:
        return None
    for candidate in (bare, *(prefix + bare for prefix in PROVIDER_PREFIXES)):
        price = _price_of(prices.get(candidate))
        if price is not None:
            return price
    return None


def estimate_cost(
    prices: PriceSourceInterface, model: str | None, tokens: TokenCounts
) -> Decimal | None:
    """What ``tokens`` cost at the model's list price; None when the model is not in the table."""
    price = prices.price(model)
    return None if price is None else cost_at(price, tokens)


class SavedPriceTable(PriceSourceInterface):
    """The chat app's saved price table, read again whenever its file changes; no file (``path`` None) lists nothing."""

    path: Path | None = Field(
        frozen=True, description="The saved table, relative to the workspace root"
    )
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _stamp: float | None = PrivateAttr(default=None)
    _prices: dict[str, Any] = PrivateAttr(default_factory=dict)
    _found: dict[str, ModelPrice | None] = PrivateAttr(default_factory=dict)

    def price(self, model: str | None) -> ModelPrice | None:
        with self._lock:
            self._reload_when_changed()
            key = model or ""
            if key not in self._found:
                self._found[key] = find_price(self._prices, model)
            return self._found[key]

    def _reload_when_changed(self) -> None:
        try:
            stamp = self.path.stat().st_mtime if self.path is not None else None
        except OSError:
            stamp = None
        if stamp == self._stamp:
            return
        self._stamp = stamp
        self._found = {}
        if self.path is None or stamp is None:
            self._prices = {}
            return
        try:
            self._prices = parse_prices(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            self._prices = {}
