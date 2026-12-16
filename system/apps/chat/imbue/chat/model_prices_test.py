import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from imbue.chat.model_prices import ModelPriceTable
from imbue.chat.model_prices import estimate_reply_cost
from imbue.chat.model_prices import price_of
from imbue.chat.usage_breakdown import LedgerReply
from imbue.chat.usage_breakdown import SegmentLedger
from imbue.mngr.utils.polling import wait_for

# Entries copied from the LiteLLM table (December 2026), in its own shape.
_PRICES: dict[str, Any] = {
    "claude-opus-5-5": {
        "input_cost_per_token": 4e-06,
        "output_cost_per_token": 2e-05,
        "cache_read_input_token_cost": 2e-07,
        "cache_creation_input_token_cost": 5e-06,
        "litellm_provider": "anthropic",
    },
    "gpt-6-luna": {"input_cost_per_token": 1e-07, "output_cost_per_token": 5e-07},
    "gemini/gemini-4-hydrogen": {"input_cost_per_token": 1e-06, "output_cost_per_token": 4e-06},
    "sample_spec": {"input_cost_per_token": "0.0"},
}


def test_a_model_is_found_bare_under_a_provider_prefix_or_with_a_context_tag() -> None:
    assert price_of(_PRICES, "claude-opus-5-5") is _PRICES["claude-opus-5-5"]
    assert price_of(_PRICES, "claude-opus-5-5[1m]") is _PRICES["claude-opus-5-5"]
    assert price_of(_PRICES, "gemini-4-hydrogen") is _PRICES["gemini/gemini-4-hydrogen"]
    assert price_of(_PRICES, "unknown-model") is None
    # An entry without a usable input price is not a price.
    assert price_of(_PRICES, "sample_spec") is None


def test_each_kind_of_token_is_charged_at_its_own_price() -> None:
    usage = {"input_tokens": 1000, "cache_write_tokens": 2000, "cache_read_tokens": 100_000, "output_tokens": 500}
    cost = estimate_reply_cost(_PRICES, "claude-opus-5-5", usage)
    assert cost == pytest.approx(1000 * 4e-06 + 2000 * 5e-06 + 100_000 * 2e-07 + 500 * 2e-05)


def test_a_cache_price_the_table_lacks_is_charged_as_input() -> None:
    usage = {"input_tokens": 10, "cache_write_tokens": 20, "cache_read_tokens": 30, "output_tokens": 40}
    assert estimate_reply_cost(_PRICES, "gpt-6-luna", usage) == pytest.approx(60 * 1e-07 + 40 * 5e-07)


def test_an_unknown_or_missing_model_has_no_estimate() -> None:
    assert estimate_reply_cost(_PRICES, "unknown-model", {"output_tokens": 5}) is None
    assert estimate_reply_cost(_PRICES, None, {"output_tokens": 5}) is None
    assert estimate_reply_cost({}, "claude-opus-5-5", {"output_tokens": 5}) is None


def _reply(key: str, usage: dict[str, Any], model: str = "claude-opus-5-5", at: str = "2026-12-15T10:00:00Z") -> dict:
    return {"type": "assistant_message", "event_id": key, "model": model, "timestamp": at, "usage": usage}


def _only_reply(ledger: SegmentLedger) -> LedgerReply:
    (reply,) = ledger.replies.values()
    return reply


def test_the_ledger_estimates_a_reply_with_no_reported_cost_and_keeps_a_reported_one() -> None:
    ledger = SegmentLedger()
    ledger.fold([_reply("a", {"input_tokens": 1000, "output_tokens": 100})], prices=_PRICES)
    estimated = _only_reply(ledger)
    assert estimated.cost_usd == pytest.approx(1000 * 4e-06 + 100 * 2e-05)
    assert estimated.is_cost_estimated
    # A reply whose harness prices it (pi) keeps its own figure, and is no estimate.
    reported = SegmentLedger()
    reported.fold([_reply("b", {"input_tokens": 1000, "output_tokens": 100, "cost_usd": 0.5})], prices=_PRICES)
    assert (_only_reply(reported).cost_usd, _only_reply(reported).is_cost_estimated) == (0.5, False)


def test_with_no_price_table_a_reply_has_no_cost() -> None:
    ledger = SegmentLedger()
    ledger.fold([_reply("a", {"input_tokens": 1000, "output_tokens": 100})], prices={})
    assert _only_reply(ledger).cost_usd is None


def test_the_saved_table_is_read_without_fetching(tmp_path: Path) -> None:
    path = tmp_path / "model_prices.json"
    path.write_text(json.dumps({"source_url": "https://example.invalid", "fetched_at": 1.0, "prices": _PRICES}))
    table = ModelPriceTable(path=path, is_fetching=False)
    assert table.prices() == _PRICES


def test_a_missing_or_broken_saved_table_reads_as_empty(tmp_path: Path) -> None:
    assert ModelPriceTable(path=tmp_path / "absent.json", is_fetching=False).prices() == {}
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    assert ModelPriceTable(path=broken, is_fetching=False).prices() == {}


def test_a_table_arriving_after_the_replies_were_counted_reprices_them() -> None:
    """The first fetch lands after a chat's replies were counted: re-pricing gives them their estimates."""
    ledger = SegmentLedger()
    ledger.fold([_reply("a", {"input_tokens": 1000, "output_tokens": 100})], prices={})
    (reply,) = ledger.replies.values()
    assert reply.cost_usd is None
    assert ledger.reprice(_PRICES)
    (repriced,) = ledger.replies.values()
    assert repriced.cost_usd == pytest.approx(1000 * 4e-06 + 100 * 2e-05)
    assert repriced.is_cost_estimated


def test_the_breakdown_ledger_drops_an_estimate_when_the_model_leaves_the_table() -> None:
    ledger = SegmentLedger()
    ledger.fold(
        [
            _reply("a", {"input_tokens": 1000, "output_tokens": 100}),
            _reply("b", {"input_tokens": 10, "output_tokens": 1, "cost_usd": 0.5}),
        ],
        prices=_PRICES,
    )
    revision = ledger.revision
    assert not ledger.reprice(_PRICES)
    assert ledger.revision == revision
    assert ledger.reprice({})
    assert ledger.revision == revision + 1
    by_key = {key: reply for (_, key), reply in ledger.replies.items()}
    assert (by_key["a"].cost_usd, by_key["a"].is_cost_estimated) == (None, False)
    assert (by_key["b"].cost_usd, by_key["b"].is_cost_estimated) == (0.5, False)


class _PriceServer:
    """A loopback stand-in for the price table's host: answers each GET with ``status`` and ``body``."""

    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body
        self.hits = 0
        server = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.hits += 1
                self.send_response(server.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(server.body)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}/prices.json"
        self._thread = threading.Thread(target=self._http.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()


@pytest.fixture
def price_server() -> Iterator[_PriceServer]:
    server = _PriceServer(200, json.dumps(_PRICES).encode())
    yield server
    server.close()


def _is_refresh_finished(table: ModelPriceTable) -> bool:
    with table._lock:
        return not table._is_refresh_running


def _wait_for_refresh(table: ModelPriceTable) -> None:
    """Until the table's background fetch has finished, whether it landed or failed."""
    wait_for(
        lambda: _is_refresh_finished(table),
        timeout=5.0,
        poll_interval=0.01,
        error_message="the price table's fetch did not finish",
    )


def test_a_first_lookup_fetches_the_table_saves_it_and_tells_the_listeners(
    tmp_path: Path, price_server: _PriceServer
) -> None:
    path = tmp_path / "model_prices.json"
    table = ModelPriceTable(path=path, url=price_server.url)
    landed = threading.Event()
    table.add_listener(landed.set)
    # Nothing saved yet: no prices until the fetch lands, and the lookup does not wait for it.
    assert table.prices() == {}
    assert landed.wait(5.0)
    _wait_for_refresh(table)
    assert table.prices()["claude-opus-5-5"] == _PRICES["claude-opus-5-5"]
    # Saved as fetched, with where and when it came from (the usage app reads this file too).
    saved = json.loads(path.read_text())
    assert set(saved) == {"source_url", "fetched_at", "prices"}
    assert saved["source_url"] == price_server.url and saved["prices"] == _PRICES
    assert abs(saved["fetched_at"] - time.time()) < 60
    # A fresh table is not fetched again.
    table.prices()
    assert price_server.hits == 1


def test_a_saved_table_a_day_old_is_used_while_it_is_refetched(tmp_path: Path, price_server: _PriceServer) -> None:
    path = tmp_path / "model_prices.json"
    stale = {"claude-opus-5-5": {"input_cost_per_token": 1.0, "output_cost_per_token": 1.0}}
    path.write_text(json.dumps({"source_url": "x", "fetched_at": time.time() - 2 * 86400, "prices": stale}))
    table = ModelPriceTable(path=path, url=price_server.url)
    assert table.prices() == stale
    _wait_for_refresh(table)
    assert price_server.hits == 1
    assert table.prices() == _PRICES
    # A table saved today is used without a fetch.
    fresh_path = tmp_path / "fresh.json"
    fresh_path.write_text(json.dumps({"source_url": "x", "fetched_at": time.time() - 60, "prices": stale}))
    assert ModelPriceTable(path=fresh_path, url=price_server.url).prices() == stale
    assert price_server.hits == 1


def _wait_for_refresh_thread_to_end() -> None:
    """Until no fetch thread is alive: its listeners run on it, so after this none of them is still to run."""
    wait_for(
        lambda: not any(thread.name == "model-prices-refresh" for thread in threading.enumerate()),
        timeout=5.0,
        poll_interval=0.01,
        error_message="the price table's fetch thread did not end",
    )


def test_a_refetch_that_brings_the_same_table_tells_no_listener(tmp_path: Path, price_server: _PriceServer) -> None:
    """A day's refetch of an unchanged table re-prices nothing: every chat would be recounted for no change."""
    path = tmp_path / "model_prices.json"
    path.write_text(json.dumps({"source_url": "x", "fetched_at": time.time() - 2 * 86400, "prices": _PRICES}))
    table = ModelPriceTable(path=path, url=price_server.url)
    calls: list[str] = []
    table.add_listener(lambda: calls.append("repriced"))
    assert table.prices() == _PRICES
    _wait_for_refresh_thread_to_end()
    assert price_server.hits == 1
    assert calls == []
    # The refetch still counts as one: the saved table is fresh again.
    assert json.loads(path.read_text())["fetched_at"] > time.time() - 60


@pytest.mark.parametrize(("status", "body"), [(500, b"oops"), (200, b"[]"), (200, b"{}"), (200, b"not json")])
def test_a_failed_fetch_keeps_the_saved_table_and_waits_before_trying_again(
    tmp_path: Path, price_server: _PriceServer, status: int, body: bytes
) -> None:
    price_server.status, price_server.body = status, body
    path = tmp_path / "model_prices.json"
    saved = {"source_url": "x", "fetched_at": time.time() - 2 * 86400, "prices": _PRICES}
    path.write_text(json.dumps(saved))
    table = ModelPriceTable(path=path, url=price_server.url)
    landed = threading.Event()
    table.add_listener(landed.set)
    assert table.prices() == _PRICES
    _wait_for_refresh(table)
    assert price_server.hits == 1
    assert not landed.is_set()
    assert json.loads(path.read_text()) == saved
    # Within the retry wait a lookup does not fetch again.
    assert table.prices() == _PRICES
    assert price_server.hits == 1


def test_a_failing_listener_does_not_stop_the_others(
    tmp_path: Path, price_server: _PriceServer, loguru_records: list[str]
) -> None:
    table = ModelPriceTable(path=tmp_path / "model_prices.json", url=price_server.url)
    landed = threading.Event()

    def broken() -> None:
        raise RuntimeError("listener broke")

    table.add_listener(broken)
    table.add_listener(landed.set)
    assert table.prices() == {}
    assert landed.wait(5.0)
    # The new table is in place, and the failure is in the chat's log rather than only on the thread's stderr.
    assert table.prices() == _PRICES
    assert any(record.startswith("ERROR A listener of the model price table failed") for record in loguru_records)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_fetch_that_fails_unexpectedly_does_not_stop_later_refreshes(tmp_path: Path) -> None:
    """An error the fetch does not expect (an address httpx cannot parse) still ends the refresh, so a later lookup can
    start another instead of finding one forever running."""
    table = ModelPriceTable(path=tmp_path / "model_prices.json", url="http://[::1")
    assert table.prices() == {}
    _wait_for_refresh(table)
    assert not (tmp_path / "model_prices.json").exists()
