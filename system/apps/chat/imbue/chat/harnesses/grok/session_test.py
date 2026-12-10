"""Unit tests for grok's session: its send, its stop and its send-now, against a scripted agent."""

from pathlib import Path
from typing import cast

import pytest

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_discovery import SendFailure
from imbue.chat.harnesses.grok.session import GROK_CANCEL_KEY
from imbue.chat.harnesses.grok.session import GrokHarnessSession
from imbue.chat.harnesses.grok.testing import ScriptedGrokAgent
from imbue.chat.harnesses.grok.testing import build_agent_info
from imbue.chat.harnesses.grok.testing import model_command
from imbue.chat.harnesses.interrupt import RestartProcess
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import ShoulderTapOutcome
from imbue.chat.harnesses.session_watcher import AgentSessionWatcher
from imbue.chat.models import AgentInterruptError
from imbue.imbue_common.model_update import to_update
from imbue.mngr.errors import SendFailureKind
from imbue.mngr.utils.polling import poll_until

_COMPOSER_HOLDS_TEXT = SendFailure(
    reason="refused to press C-c: grok's composer holds text, which Ctrl+C clears instead of cancelling the turn",
    kind=str(SendFailureKind.INPUT_BLOCKED),
)
_NO_TURN_TO_CANCEL = SendFailure(
    reason="refused to press C-c: grok is idle (no top-level turn is running)",
    kind=str(SendFailureKind.INPUT_BLOCKED),
)
_PROMPT_NOT_CLEARED = SendFailure(
    reason="pressed Ctrl+C to cancel the turn, but grok put its prompt back in its input box",
    kind=str(SendFailureKind.UNKNOWN),
)


def _agent(tmp_path: Path, lifecycle_state: str | None = "WAITING") -> ScriptedGrokAgent:
    return ScriptedGrokAgent.build(tmp_path / "agent-1", lifecycle_state)


def _session_holding(tmp_path: Path, *texts: str) -> tuple[ScriptedGrokAgent, GrokHarnessSession]:
    """An agent in a turn and its session, which holds ``texts`` sent during that turn."""
    agent = _agent(tmp_path)
    agent.start_turn()
    session = agent.session()
    for text in texts:
        session.send(text, text)
    return agent, session


def _agent_info(agent: ScriptedGrokAgent) -> AgentInfo:
    return build_agent_info(agent.state_dir)


def _stop(session: GrokHarnessSession, agent: ScriptedGrokAgent, settled: list[None] | None = None) -> str:
    """Stop through the session, as the stop route does; nothing but the activity settle is the session's to use."""

    def unused_restart() -> tuple[bool, str]:
        raise AssertionError("a grok stop never restarts the agent")

    def unused_press() -> bool:
        raise AssertionError("a grok stop presses its key through mngr's reporting press")

    return session.interrupt_to_composer(
        _agent_info(agent),
        cast(AgentSessionWatcher, None),
        cast(RestartProcess, unused_restart),
        (lambda: None) if settled is None else (lambda: settled.append(None)),
        unused_press,
        lambda: False,
    )


def _send_now(session: GrokHarnessSession, agent: ScriptedGrokAgent) -> ShoulderTapOutcome:
    def unused_press() -> bool:
        raise AssertionError("a grok send-now presses its key through mngr's reporting press")

    def unused_send(_text: str) -> bool:
        raise AssertionError("a grok send-now types through the outbox")

    return session.shoulder_tap(_agent_info(agent), cast(AgentSessionWatcher, None), unused_press, unused_send)


def test_a_send_to_a_free_grok_is_typed_and_answers_as_mngr_did(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.send_outcome = SendOutcome.RESENT

    assert agent.session().send("hello", "m1") is SendOutcome.RESENT

    assert agent.typed == ["hello"]
    assert agent.queued() == []
    assert agent.change_notices


def test_a_send_during_a_turn_is_held_as_a_chip(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.start_turn()
    session = agent.session()

    assert session.send("first", "m1") is SendOutcome.OK
    assert session.send("second", "m2") is SendOutcome.OK

    assert agent.typed == []
    assert agent.queued() == ["first", "second"]
    assert session.is_tap_available(has_queued=True)


def test_a_send_that_reads_the_turn_ending_is_typed_behind_what_is_held(tmp_path: Path) -> None:
    agent, _ = _session_holding(tmp_path, "held")

    def read_lifecycle_state_ending_the_turn() -> str | None:
        reading = agent.lifecycle_state
        agent.end_turn()
        return reading

    deps = agent.deps()
    session = GrokHarnessSession.build(
        deps.model_copy_update(to_update(deps.field_ref().read_lifecycle_state, read_lifecycle_state_ending_the_turn))
    )

    assert session.send("after", "m2") is SendOutcome.OK

    assert agent.typed == ["held\nafter"]
    assert agent.queued() == []


def test_a_send_mngr_refuses_fails_with_mngrs_reason_and_kind(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.send_failures.append(
        SendFailedError("grok has no usable credential: run `grok login`", str(SendFailureKind.INPUT_BLOCKED))
    )

    with pytest.raises(SendFailedError) as raised:
        agent.session().send("hello", "m1")

    assert raised.value.detail == "grok has no usable credential: run `grok login`"
    assert raised.value.kind == "input_blocked"
    assert agent.queued() == []


@pytest.mark.parametrize("dead_state", ["STOPPED", "DONE"])
def test_a_send_to_a_grok_that_is_down_goes_to_mngr_which_starts_it(tmp_path: Path, dead_state: str) -> None:
    agent = _agent(tmp_path, dead_state)

    assert agent.session().send("wake up", "m1") is SendOutcome.OK

    assert agent.typed == ["wake up"]
    assert agent.queued() == []


@pytest.mark.parametrize("unobserved_state", ["UNKNOWN", None])
def test_a_send_after_a_workspace_restart_goes_to_mngr_which_starts_grok(
    tmp_path: Path, unobserved_state: str | None
) -> None:
    """After a workspace restart the chat reads a young chat's stopped grok as UNKNOWN: neither free nor in a turn."""
    agent = _agent(tmp_path)
    session = agent.session()
    session.send("before the restart", "m1")
    agent.lifecycle_state = unobserved_state

    assert session.send("after the restart", "m2") is SendOutcome.OK
    agent.outbox().flush_automatically()

    assert agent.typed == ["before the restart", "after the restart"]
    assert agent.queued() == []


def test_a_send_to_a_grok_that_would_not_start_fails_with_mngrs_reason(tmp_path: Path) -> None:
    agent = _agent(tmp_path, "STOPPED")
    agent.send_failures.append(
        SendFailedError("grok's SessionStart hook did not run within 60s", str(SendFailureKind.AGENT_UNREACHABLE))
    )

    with pytest.raises(SendFailedError) as raised:
        agent.session().send("wake up", "m1")

    assert raised.value.kind == "agent_unreachable"
    assert "SessionStart hook did not run" in raised.value.detail
    assert agent.queued() == []


def test_stop_cancels_the_turn_with_one_key_and_hands_the_held_messages_back_in_order(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "first", "second", "third")
    agent.on_pressed = lambda _key: agent.end_turn()
    settled: list[None] = []

    block = _stop(session, agent, settled)

    assert block == "first\nsecond\nthird"
    assert agent.pressed == [GROK_CANCEL_KEY]
    assert settled == [None]
    assert agent.queued() == []
    agent.outbox().flush_automatically()
    assert agent.typed == []


def test_stop_keeps_the_worker_from_typing_the_messages_it_hands_back(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")

    def end_the_turn_and_run_a_worker_pass(_key: str) -> None:
        agent.end_turn()
        agent.outbox().flush_automatically()

    agent.on_pressed = end_the_turn_and_run_a_worker_pass

    assert _stop(session, agent) == "held"

    assert agent.typed == []


def test_stop_with_no_turn_running_presses_nothing_and_hands_back_what_is_held(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.end_turn("RUNNING_BACKGROUND")

    assert _stop(session, agent) == "held"

    assert agent.pressed == []


def test_stop_reports_mngrs_reason_when_the_key_is_refused_and_the_turn_runs_on(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.press_failures.append(_COMPOSER_HOLDS_TEXT)

    with pytest.raises(AgentInterruptError) as raised:
        _stop(session, agent)

    assert str(raised.value) == _COMPOSER_HOLDS_TEXT.reason
    assert agent.queued() == ["held"]


@pytest.mark.parametrize(
    "press_failure",
    [_NO_TURN_TO_CANCEL, _PROMPT_NOT_CLEARED],
    ids=["ended-on-its-own", "cancelled-before-its-first-reply"],
)
def test_stop_hands_the_held_messages_back_when_the_key_failed_and_the_turn_is_over(
    tmp_path: Path, press_failure: SendFailure
) -> None:
    """mngr refuses a Ctrl+C into a turn that just ended, and fails one whose cancel it could not finish clearing
    up; either way its ``active`` marker shows no turn left."""
    agent, session = _session_holding(tmp_path, "held")
    agent.press_failures.append(press_failure)
    agent.on_pressed = lambda _key: agent.end_turn()

    assert _stop(session, agent) == "held"

    assert agent.pressed == [GROK_CANCEL_KEY]
    assert agent.queued() == []


def test_stop_leaves_a_block_being_typed_to_its_typist_and_cancels_behind_it(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.end_turn()
    blocks: list[str] = []

    def stop_while_typing(_text: str) -> None:
        agent.on_typed = None
        session.send("sent during the typing", "m2")
        blocks.append(_stop(session, agent))

    agent.on_typed = stop_while_typing

    agent.outbox().flush_automatically()

    assert agent.typed == ["held"]
    assert agent.pressed == [GROK_CANCEL_KEY]
    assert blocks == ["sent during the typing"]
    assert agent.queued() == []


def test_send_now_cancels_the_turn_and_types_the_held_block(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "first", "second")
    agent.on_pressed = lambda _key: agent.end_turn()

    outcome = _send_now(session, agent)

    assert (outcome.status, outcome.error_detail) == ("flushed", None)
    assert agent.pressed == [GROK_CANCEL_KEY]
    assert agent.typed == ["first\nsecond"]
    assert agent.queued() == []


def test_send_now_leaves_the_typing_to_the_worker_until_mngr_reports_grok_free(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")

    outcome = _send_now(session, agent)

    assert outcome.status == "flushed"
    assert agent.pressed == [GROK_CANCEL_KEY]
    assert agent.typed == []
    assert agent.queued() == ["held"]
    agent.end_turn()
    agent.outbox().flush_automatically()
    assert agent.typed == ["held"]


def test_send_now_lets_the_worker_type_again_a_block_it_failed_to_deliver(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.end_turn()
    agent.send_failures.append(SendFailedError("a card is open", str(SendFailureKind.INPUT_BLOCKED)))
    agent.outbox().flush_automatically()
    agent.start_turn()

    outcome = _send_now(session, agent)

    assert outcome.status == "flushed"
    assert agent.typed == ["held"]
    agent.end_turn()
    agent.outbox().flush_automatically()
    assert agent.typed == ["held", "held"]
    assert agent.queued() == []


def test_send_now_lets_the_worker_type_the_block_behind_a_pick_mngr_did_not_deliver(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.end_turn()
    refusal = SendFailedError("a card is open", str(SendFailureKind.INPUT_BLOCKED))
    agent.send_failures.extend([refusal, refusal])
    agent.outbox().flush_automatically()
    agent.outbox().hold_control_command(model_command("grok-4.5"))

    outcome = _send_now(session, agent)

    assert outcome.status == "flushed"
    assert agent.typed == ["held", "/model grok-4.5"]
    agent.outbox().flush_automatically()
    assert agent.typed == ["held", "/model grok-4.5", "/model grok-4.5", "held"]
    assert agent.queued() == []


def test_send_now_reports_mngrs_reason_when_the_key_is_refused_and_keeps_the_messages_held(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.press_failures.append(_COMPOSER_HOLDS_TEXT)

    outcome = _send_now(session, agent)

    assert (outcome.status, outcome.error_detail, outcome.error_status_code) == (
        "press_refused",
        _COMPOSER_HOLDS_TEXT.reason,
        409,
    )
    assert agent.typed == []
    assert agent.queued() == ["held"]


def test_send_now_types_a_block_mngr_refused_earlier_and_reports_why_it_is_refused_again(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.end_turn()
    refusal = SendFailedError("grok's last turn hit a rate limit", str(SendFailureKind.INPUT_BLOCKED))
    agent.send_failures.extend([refusal, refusal])
    agent.outbox().flush_automatically()

    refused = _send_now(session, agent)
    delivered = _send_now(session, agent)

    assert (refused.status, refused.error_detail, refused.error_status_code) == (
        "not_flushed",
        "grok's last turn hit a rate limit",
        409,
    )
    assert (delivered.status, delivered.error_detail) == ("flushed", None)
    assert agent.typed == ["held", "held", "held"]
    assert agent.pressed == []
    assert agent.queued() == []


def test_send_now_with_nothing_held_does_nothing(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.start_turn()

    assert _send_now(agent.session(), agent).status == "nothing_queued"

    assert agent.pressed == []


def test_send_now_while_a_block_is_being_typed_presses_nothing(tmp_path: Path) -> None:
    agent, session = _session_holding(tmp_path, "held")
    agent.end_turn()
    statuses: list[str] = []
    availability: list[bool] = []

    def tap_while_typing(_text: str) -> None:
        agent.on_typed = None
        session.send("newer", "m2")
        availability.append(session.is_tap_available(has_queued=True))
        statuses.append(_send_now(session, agent).status)

    agent.on_typed = tap_while_typing

    agent.outbox().flush_automatically()

    assert statuses == ["send_in_flight"]
    assert availability == [False]
    assert agent.pressed == []
    assert agent.queued() == ["newer"]
    assert session.is_tap_available(has_queued=True)


def test_closing_the_session_ends_its_worker(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    session = agent.session()
    session.ensure_live()
    outbox = agent.outbox()
    assert outbox.is_worker_running

    session.close()

    assert not outbox.is_worker_running


def test_the_sessions_worker_types_what_is_held_once_the_turn_ends(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.start_turn()
    session = agent.session()
    session.ensure_live()
    try:
        session.send("held", "m1")
        agent.end_turn()
        agent.outbox().wake()
        assert poll_until(lambda: agent.typed == ["held"], timeout=10.0, poll_interval=0.02)
    finally:
        session.close()
    assert agent.published[-1] == []
