import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from usage.agents import classify, find_agent_dirs, read_agent_info, step_usage
from usage.data_types import AgentKind

_SEEN = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
_PATH = Path("/x/events.jsonl")


def _step(**overrides: object) -> dict[str, object]:
    step: dict[str, object] = {
        "type": "step",
        "event_id": "e1-assistant",
        "timestamp": "2026-12-14T10:00:00.000Z",
        "source": "agent",
        "message": "the answer",
        "llm_call_count": 1,
        "model_name": "claude-opus-5-5",
        "metrics": {
            "prompt_tokens": 1000,
            "completion_tokens": 50,
            "cached_tokens": 700,
            "extra": {"cache_creation_input_tokens": 200},
        },
        "extra": {"message_id": "msg_1"},
    }
    step.update(overrides)
    return step


def test_a_reply_is_normalized_so_cache_is_not_counted_twice() -> None:
    reply = step_usage(_step(), "agent-a", _PATH, _SEEN)

    assert reply is not None
    assert (
        reply.input_uncached,
        reply.cache_read,
        reply.cache_write,
        reply.output,
    ) == (100, 700, 200, 50)
    assert reply.source_key == "agent-a:msg_1"
    assert reply.ts == "2026-12-14T10:00:00.000Z" and not reply.ts_estimated
    assert "the answer" not in reply.raw_json


def test_only_finished_agent_replies_count() -> None:
    assert step_usage(_step(source="user"), "a", _PATH, _SEEN) is None
    assert step_usage(_step(type="observation"), "a", _PATH, _SEEN) is None
    assert step_usage(_step(metrics=None), "a", _PATH, _SEEN) is None
    assert step_usage(_step(llm_call_count=0), "a", _PATH, _SEEN) is None
    assert step_usage(_step(is_copied_context=True), "a", _PATH, _SEEN) is None


def test_the_key_falls_back_to_the_event_id_and_the_sidechain_flag_is_kept() -> None:
    reply = step_usage(_step(extra={"is_sidechain": True}), "agent-a", _PATH, _SEEN)

    assert reply is not None
    assert reply.source_key == "agent-a:e1-assistant"
    assert reply.sidechain


def test_a_missing_or_future_timestamp_falls_back_to_when_it_was_seen() -> None:
    missing = step_usage(_step(timestamp=None), "a", _PATH, _SEEN)
    future = step_usage(_step(timestamp="2030-01-01T00:00:00Z"), "a", _PATH, _SEEN)

    assert (
        missing is not None
        and missing.ts_estimated
        and missing.ts == "2026-12-14T12:00:00.000Z"
    )
    assert future is not None and future.ts_estimated


def test_a_reply_with_no_token_counts_is_kept_as_not_reported() -> None:
    reply = step_usage(_step(metrics={}), "a", _PATH, _SEEN)

    assert reply is not None
    assert (
        reply.input_uncached,
        reply.cache_read,
        reply.cache_write,
        reply.output,
    ) == (None, None, None, None)


def test_labels_decide_the_kind() -> None:
    assert classify({"routine": "caretaker"}, "claude") == AgentKind.CARETAKER
    assert (
        classify({"routine": "inbox-digest", "user_created": "true"}, "claude")
        == AgentKind.ROUTINE
    )
    assert classify({"lead_agent": "agent-x"}, "claude") == AgentKind.HELPER
    assert classify({"chat_id": "agent-c"}, "claude") == AgentKind.CHAT
    assert classify({"user_created": "true"}, "claude") == AgentKind.CHAT
    assert (
        classify({"user_created": "true", "is_primary": "true"}, "main")
        == AgentKind.OTHER
    )
    assert classify({}, "claude") == AgentKind.OTHER


def test_live_and_removed_agents_are_found_and_classified(mngr_root: Path) -> None:
    infos = {
        info.agent_id: info
        for agent in find_agent_dirs(mngr_root)
        if (info := read_agent_info(agent))
    }

    assert infos["agent-aa0f84e56e50410ebe0db26f1c29cc41"].kind == AgentKind.CHAT
    assert (
        infos["agent-aa0f84e56e50410ebe0db26f1c29cc41"].chat_id
        == "agent-421c78df1691430b93bdb082c27ebe05"
    )
    assert infos["agent-03be89f618de4736b96eba04852584b9"].kind == AgentKind.HELPER
    assert infos["agent-7ab8e726b414449ab2421d144b1507fc"].kind == AgentKind.CARETAKER
    removed = infos["agent-4ffecd6e0ce44787b3521ebbc13c7971"]
    assert (removed.kind, removed.display_name, removed.chat_id) == (
        AgentKind.CHAT,
        "Chat 1",
        removed.agent_id,
    )
    assert removed.removed_at is not None


def test_only_harness_transcripts_are_read_not_mngrs_own_logs(mngr_root: Path) -> None:
    [main] = [
        agent
        for agent in find_agent_dirs(mngr_root)
        if agent.agent_id.startswith("agent-aa0f")
    ]

    assert [path.parent.parent.name for path in main.transcripts()] == ["claude"]


@pytest.mark.parametrize(
    "bad",
    [float("inf"), float("-inf"), float("nan"), 1e30, 10**400],
    ids=["inf", "-inf", "nan", "1e30", "10**400"],
)
def test_a_token_count_that_is_not_finite_or_out_of_range_counts_as_not_reported(
    bad: float,
) -> None:
    metrics = {
        "prompt_tokens": bad,
        "completion_tokens": 50,
        "cached_tokens": bad,
        "extra": {},
    }

    reply = step_usage(_step(metrics=metrics), "a", _PATH, _SEEN)

    assert reply is not None
    assert (reply.input_uncached, reply.cache_read, reply.output) == (None, 0, 50)


def test_a_cost_that_is_not_a_finite_number_counts_as_not_reported() -> None:
    for bad in (float("nan"), float("inf")):
        metrics = {"prompt_tokens": 10, "completion_tokens": 5, "cost_usd": bad}
        reply = step_usage(_step(metrics=metrics), "a", _PATH, _SEEN)
        assert reply is not None and reply.cost_usd is None


@pytest.mark.parametrize(
    "stamp", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"]
)
def test_a_timestamp_outside_what_a_date_can_hold_falls_back_to_when_it_was_seen(
    stamp: str,
) -> None:
    reply = step_usage(_step(timestamp=stamp), "a", _PATH, _SEEN)

    assert reply is not None
    assert (reply.ts, reply.ts_estimated) == ("2026-12-14T12:00:00.000Z", True)


def test_the_kept_raw_record_holds_only_the_known_fields_of_a_step() -> None:
    step = _step(
        extra={
            "message_id": "msg_1",
            "finish_reason": "end_turn",
            "draft_reply": "a sentence the user wrote 39015",
        },
        metrics={
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "note": "free text 39015",
            "extra": {"tool_args": "x"},
        },
    )

    reply = step_usage(step, "a", _PATH, _SEEN)

    assert reply is not None
    raw = json.loads(reply.raw_json)
    assert raw["extra"] == {"message_id": "msg_1", "finish_reason": "end_turn"}
    assert raw["metrics"] == {"prompt_tokens": 10, "completion_tokens": 5, "extra": {}}
    assert "39015" not in reply.raw_json
