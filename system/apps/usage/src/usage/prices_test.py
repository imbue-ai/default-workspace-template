import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from usage.data_types import TokenCounts
from usage.prices import SavedPriceTable, estimate_cost, find_price


def _estimate(
    prices: SavedPriceTable,
    model: str,
    input_uncached: int,
    cache_read: int,
    cache_write: int,
    output: int,
) -> float | None:
    tokens = TokenCounts(
        input_uncached=input_uncached,
        cache_read=cache_read,
        cache_write=cache_write,
        output=output,
    )
    cost = estimate_cost(prices, model, tokens)
    return None if cost is None else float(cost)


def test_the_estimate_prices_each_kind_of_token_at_its_own_rate(
    prices: SavedPriceTable,
) -> None:
    cost = _estimate(prices, "claude-opus-5-5", 1000, 2000, 3000, 400)

    assert cost == pytest.approx(
        1000 * 4e-06 + 3000 * 5e-06 + 2000 * 2e-07 + 400 * 2e-05
    )


def test_a_model_without_cache_rates_prices_cached_input_as_input(
    prices: SavedPriceTable,
) -> None:
    assert _estimate(
        prices, "gemini-4-hydrogen", 1000, 2000, 3000, 400
    ) == pytest.approx(6000 * 1e-06 + 400 * 4e-06)


def test_the_lookup_drops_a_bracketed_suffix_and_tries_each_provider_prefix(
    prices: SavedPriceTable,
) -> None:
    assert prices.price("claude-opus-5-5[1m]") == prices.price("claude-opus-5-5")
    assert prices.price("gemini-4-hydrogen") is not None
    assert prices.price("nobody-knows-1") is None
    assert prices.price(None) is None
    assert _estimate(prices, "nobody-knows-1", 1, 1, 1, 1) is None


def test_an_entry_counts_only_with_a_usable_input_rate() -> None:
    table = {
        "a": {"output_cost_per_token": 1e-05},
        "b": {"input_cost_per_token": -1.0, "output_cost_per_token": 1e-05},
        "c": {"input_cost_per_token": True},
        "openai/d": {"input_cost_per_token": 0, "output_cost_per_token": 1e-05},
    }

    assert [find_price(table, model) for model in ("a", "b", "c")] == [None, None, None]
    price = find_price(table, "d")
    assert price is not None and (price.input, price.output, price.cache_read) == (
        0,
        Decimal("1e-05"),
        0,
    )


def test_a_missing_or_broken_table_gives_no_estimates(tmp_path: Path) -> None:
    broken = tmp_path / "model_prices.json"
    broken.write_text("{not json")

    assert (
        SavedPriceTable(path=tmp_path / "absent.json").price("claude-opus-5-5") is None
    )
    assert SavedPriceTable(path=broken).price("claude-opus-5-5") is None
    assert SavedPriceTable(path=None).price("claude-opus-5-5") is None


def test_a_rewritten_table_is_read_again(
    prices_file: Path, prices: SavedPriceTable
) -> None:
    assert prices.price("claude-opus-5-5") is not None
    prices_file.write_text(
        json.dumps(
            {
                "source_url": "x",
                "fetched_at": 0.0,
                "prices": {"new-model": {"input_cost_per_token": 1e-06}},
            }
        )
    )
    os.utime(prices_file, (2e9, 2e9))

    assert prices.price("claude-opus-5-5") is None
    assert prices.price("new-model") is not None


def test_a_rate_that_is_not_a_finite_number_is_not_a_usable_rate(
    tmp_path: Path,
) -> None:
    table = tmp_path / "model_prices.json"
    table.write_text(
        '{"prices": {"nan-model": {"input_cost_per_token": NaN}, "inf-model": {"input_cost_per_token": Infinity},'
        ' "ok-model": {"input_cost_per_token": 1e-06, "output_cost_per_token": NaN}}}'
    )
    prices = SavedPriceTable(path=table)

    assert (prices.price("nan-model"), prices.price("inf-model")) == (None, None)
    price = prices.price("ok-model")
    assert price is not None and (price.input, price.output) == (Decimal("1e-06"), 0)
