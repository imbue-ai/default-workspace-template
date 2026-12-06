"""Unit tests for pi's parsed catalog, its model resolver, and the locked flush writer."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.claude.model import ClaudeModelResolver
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import PickerMode
from imbue.chat.harnesses.model import SwitchMode
from imbue.chat.harnesses.pi_coding.bedrock_catalog import BedrockCatalogError
from imbue.chat.harnesses.pi_coding.bedrock_catalog import regional_targets
from imbue.chat.harnesses.pi_coding.model import PiFlushTapStatus
from imbue.chat.harnesses.pi_coding.model import PiModelResolver
from imbue.chat.harnesses.pi_coding.model import _parse_list_models
from imbue.chat.harnesses.pi_coding.model import _supported_thinking_levels
from imbue.chat.harnesses.pi_coding.model import build_catalog
from imbue.chat.harnesses.pi_coding.model import flush_pi_queue_atomic
from imbue.chat.harnesses.registry import get_catalog
from imbue.chat.testing import put_stand_in_pi_on_path


def _agent_info(tmp_path: Path) -> AgentInfo:
    return AgentInfo(
        id="pi-1",
        name="a",
        state="RUNNING",
        agent_state_dir=tmp_path,
        claude_config_dir=tmp_path / "unused",
        harness=HarnessType.PI_CODING,
    )


# effort derivation (pi's getSupportedThinkingLevels)


def test_non_reasoning_model_supports_only_off() -> None:
    # The reasoning gate short-circuits: a non-reasoning model offers only "off",
    # whatever its thinkingLevelMap says.
    assert _supported_thinking_levels({"reasoning": False, "thinkingLevelMap": {"high": "high"}}) == ("off",)


def test_reasoning_model_sparse_map_nulls_disable_and_xhigh_max_opt_in() -> None:
    # A nulled level is dropped; xhigh/max appear only when explicitly mapped; every
    # other level is on. (This mirrors a real anthropic entry: off nulled, xhigh/max mapped.)
    levels = _supported_thinking_levels(
        {"reasoning": True, "thinkingLevelMap": {"off": None, "xhigh": "xhigh", "max": "max"}}
    )
    assert levels == ("minimal", "low", "medium", "high", "xhigh", "max")


def test_reasoning_model_no_map_drops_xhigh_and_max() -> None:
    # With no map, everything up to high is on, but xhigh/max are opt-in only.
    assert _supported_thinking_levels({"reasoning": True}) == ("off", "minimal", "low", "medium", "high")


# catalog build (efforts are verbatim strings)


def _write_provider(data_dir: Path, provider: str, models: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / f"{provider}.json").write_text(json.dumps({f"{provider}-api": models}))


def test_build_catalog_tags_and_string_efforts(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_provider(
        data_dir,
        "anthropic",
        {
            "claude-sonnet-5": {"reasoning": True, "thinkingLevelMap": {"off": None, "xhigh": "xhigh"}},
            "haiku-lite": {"reasoning": False},
        },
    )
    catalog = build_catalog(data_dir)
    assert catalog.picker_mode == PickerMode.SEARCH
    assert catalog.switch_mode == SwitchMode.EAGER_THEN_RECONCILE
    by_id = {opt.id: opt for opt in catalog.options}
    # id == label == provider/model
    assert by_id["anthropic/claude-sonnet-5"].label == "anthropic/claude-sonnet-5"
    # efforts are the model's thinking levels, verbatim strings, in pi's order
    assert [e.level for e in by_id["anthropic/claude-sonnet-5"].efforts] == [
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
    ]
    # a non-reasoning model still declares its single "off" level
    assert [e.level for e in by_id["anthropic/haiku-lite"].efforts] == ["off"]
    # no model supports fast
    assert all(not opt.supports_fast for opt in catalog.options)


def test_the_pi_catalog_is_read_from_the_pi_on_path_even_after_another_pi_was_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_stand_in_pi_on_path(tmp_path / "first", "openrouter", ["vendor/first-model"], monkeypatch)
    assert [option.id for option in get_catalog(HarnessType.PI_CODING).options] == ["openrouter/vendor/first-model"]

    put_stand_in_pi_on_path(tmp_path / "second", "groq", ["vendor/second-model"], monkeypatch)
    assert [option.id for option in get_catalog(HarnessType.PI_CODING).options] == ["groq/vendor/second-model"]


# pi --list-models parsing (the authed offer set)


def test_parse_list_models_takes_provider_and_model_columns() -> None:
    # Real `pi --list-models` output: a header row then whitespace-column rows whose
    # first two columns are provider and model.
    output = (
        "provider   model                     context  max-out  thinking  images\n"
        "anthropic  claude-opus-4-8           1M       128K     yes       yes\n"
        "anthropic  claude-sonnet-5           1M       128K     yes       yes\n"
    )
    assert _parse_list_models(output) == ("anthropic/claude-opus-4-8", "anthropic/claude-sonnet-5")


def test_parse_list_models_no_header_is_empty() -> None:
    # When unauthenticated pi prints a message with no table header -> no offer set.
    assert _parse_list_models("No models available. Use /login to authenticate.\n") == ()


def test_parse_list_models_empty_output_is_empty() -> None:
    assert _parse_list_models("") == ()


# resolver


def test_list_offered_models_defaults_to_whole_catalog_for_non_pi(tmp_path: Path) -> None:
    # The base resolver hook returns None (offer the whole catalog); only a dynamic,
    # account-gated harness overrides it.
    assert ClaudeModelResolver.build(_agent_info(tmp_path)).list_offered_models() is None


def test_switch_writes_the_control_file_and_wakes_the_agent(tmp_path: Path) -> None:
    woken: list[str] = []
    resolver = PiModelResolver.build(_agent_info(tmp_path), start_agent_fn=woken.append)
    result = resolver.switch(
        ModelIdentity(model_id="anthropic/claude-opus-4-8", effort="high", fast=False),
        frozenset({ModelAxis.MODEL}),
        lambda line: True,
    )
    assert result.ok
    # The wake happens AFTER the mailbox write (a stopped agent's session-start
    # consume must see the intent) and is token-free (process start, no message).
    assert woken == [_agent_info(tmp_path).name]
    # The mailbox is a single JSON object, not a JSONL log line.
    assert json.loads((tmp_path / "pi_control.json").read_text()) == {
        "model_id": "anthropic/claude-opus-4-8",
        "thinking_level": "high",
    }


def test_switch_twice_leaves_only_the_latest_intent(tmp_path: Path) -> None:
    # Single-slot mailbox: a second switch atomically overwrites the first (last wins),
    # so the file holds exactly one intent -- the newest -- rather than an appended log.
    resolver = PiModelResolver.build(_agent_info(tmp_path), start_agent_fn=lambda name: None)
    resolver.switch(
        ModelIdentity(model_id="anthropic/claude-opus-4-8", effort="low", fast=False),
        frozenset({ModelAxis.MODEL}),
        lambda line: True,
    )
    result = resolver.switch(
        ModelIdentity(model_id="openai/gpt-5", effort="high", fast=False),
        frozenset({ModelAxis.MODEL, ModelAxis.EFFORT}),
        lambda line: True,
    )
    assert result.ok
    control_path = tmp_path / "pi_control.json"
    # Exactly one intent in the file (a JSONL append would leave two lines).
    assert len(control_path.read_text().splitlines()) == 1
    assert json.loads(control_path.read_text()) == {"model_id": "openai/gpt-5", "thinking_level": "high"}


# the locked atomic flush writer
# The send-in-flight branch (a held ``message.lock`` -> SEND_IN_FLIGHT, no write) is pinned in
# server_test.py beside its codex sibling, where the bounded-wait constant is patched down; the
# uncontended path is unit-tested here.


def test_flush_appends_the_sentinel_when_no_send_is_in_flight(tmp_path: Path) -> None:
    status = flush_pi_queue_atomic(tmp_path)
    assert status == PiFlushTapStatus.TAPPED
    assert (tmp_path / "pi_inbox").read_text().splitlines() == ['{"minds_interrupt": true}']


def test_bedrock_offers_direct_streaming_text_and_active_regional_profiles() -> None:
    direct = {
        "modelId": "direct",
        "inferenceTypesSupported": ["ON_DEMAND"],
        "responseStreamingSupported": True,
        "outputModalities": ["TEXT"],
    }

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        if request.url.path == "/foundation-models":
            assert request.url.params["byInferenceType"] == "ON_DEMAND"
            return httpx.Response(
                200,
                json={
                    "modelSummaries": [
                        direct,
                        {**direct, "modelId": "requires-profile", "inferenceTypesSupported": ["INFERENCE_PROFILE"]},
                        {**direct, "modelId": "image", "outputModalities": ["IMAGE"]},
                        {**direct, "modelId": "audio-only", "inputModalities": ["SPEECH"]},
                        {**direct, "modelId": "no-stream", "responseStreamingSupported": False},
                    ]
                },
            )
        assert request.url.path == "/inference-profiles" and request.url.params["type"] == "SYSTEM_DEFINED"
        if request.url.params.get("nextToken") == "next":
            return httpx.Response(
                200,
                json={
                    "inferenceProfileSummaries": [
                        {"inferenceProfileId": "global.new", "status": "ACTIVE"},
                        {"inferenceProfileId": "retired", "status": "INACTIVE"},
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "inferenceProfileSummaries": [{"inferenceProfileId": "us.requires-profile", "status": "ACTIVE"}],
                "nextToken": "next",
            },
        )

    with httpx.Client(base_url="https://bedrock.example", transport=httpx.MockTransport(respond)) as client:
        assert regional_targets(client) == {"direct", "us.requires-profile", "global.new"}


@pytest.mark.parametrize(("status", "reason"), [(401, "expiration"), (403, "ListInferenceProfiles"), (429, "retry")])
def test_bedrock_discovery_errors_explain_the_failure_without_exposing_the_response(status: int, reason: str) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(status, text="private upstream message"))
    with httpx.Client(base_url="https://bedrock.example", transport=transport) as client:
        with pytest.raises(BedrockCatalogError, match=reason) as error:
            regional_targets(client)
    assert "private upstream message" not in str(error.value)
