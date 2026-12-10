"""Unit tests for grok's outbox: what it holds, when it types, how a failed send settles, and the model bar's held
commands."""

from pathlib import Path
from typing import Any

import pytest

from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.harnesses.antigravity.queue_tracker import MAX_DELIVERY_ATTEMPTS
from imbue.chat.harnesses.grok.outbox import OUTBOX_FILENAME
from imbue.chat.harnesses.grok.outbox import drop_outbox
from imbue.chat.harnesses.grok.outbox import get_outbox
from imbue.chat.harnesses.grok.testing import ScriptedGrokAgent
from imbue.chat.harnesses.grok.testing import effort_command
from imbue.chat.harnesses.grok.testing import model_command
from imbue.chat.harnesses.grok.testing import record_model_state
from imbue.chat.harnesses.session import SendOutcome
from imbue.mngr.errors import SendFailureKind
from imbue.mngr.utils.polling import poll_until

_REFUSED = SendFailedError(
    "grok's last turn hit a rate limit and grok shows no composer", str(SendFailureKind.INPUT_BLOCKED)
)
_UNCONFIRMED = SendFailedError("nothing confirmed grok took the message", str(SendFailureKind.SUBMISSION_UNCONFIRMED))


def _agent(tmp_path: Path, lifecycle_state: str | None = "WAITING") -> ScriptedGrokAgent:
    return ScriptedGrokAgent.build(tmp_path / "agent-1", lifecycle_state)


def _agent_holding(tmp_path: Path, *texts: str) -> ScriptedGrokAgent:
    """An agent in a turn, whose outbox holds ``texts`` sent during it."""
    agent = _agent(tmp_path)
    agent.start_turn()
    for text in texts:
        agent.outbox().send_or_hold(text, True)
    return agent


def test_a_message_to_a_free_grok_is_typed_at_once_and_never_queued(tmp_path: Path) -> None:
    agent = _agent(tmp_path)

    assert agent.outbox().send_or_hold("hello", True) is SendOutcome.OK

    assert agent.typed == ["hello"]
    assert agent.queued() == []
    assert agent.published == []


@pytest.mark.parametrize("lifecycle_state", ["RUNNING", "UNKNOWN", None])
def test_a_message_is_held_while_mngr_does_not_report_grok_free(tmp_path: Path, lifecycle_state: str | None) -> None:
    agent = _agent(tmp_path, lifecycle_state)

    assert agent.outbox().send_or_hold("later", True) is SendOutcome.OK
    agent.outbox().flush_automatically()

    assert agent.typed == []
    assert agent.queued() == ["later"]
    assert [entry["is_sending"] for entry in agent.published[-1]] == [False]


@pytest.mark.parametrize("reported_state", ["WAITING", "RUNNING_BACKGROUND"])
def test_a_turn_mngr_marks_while_it_still_reports_no_turn_holds_the_message(
    tmp_path: Path, reported_state: str
) -> None:
    """mngr's ``active`` marker flips before its reported state does."""
    agent = _agent(tmp_path)
    agent.start_turn()
    agent.lifecycle_state = reported_state

    agent.outbox().send_or_hold("later", True)
    agent.outbox().flush_automatically()

    assert agent.outbox().is_turn_running()
    assert agent.typed == []
    assert agent.queued() == ["later"]


@pytest.mark.parametrize("free_state", ["WAITING", "RUNNING_BACKGROUND"])
def test_the_worker_types_the_held_messages_as_one_block_once_the_turn_ends(tmp_path: Path, free_state: str) -> None:
    agent = _agent_holding(tmp_path, "first", "second", "third")
    agent.outbox().flush_automatically()
    assert agent.typed == []

    agent.end_turn(free_state)
    agent.outbox().flush_automatically()

    assert agent.typed == ["first\nsecond\nthird"]
    assert agent.queued() == []
    assert agent.published[-1] == []


def test_the_worker_types_nothing_into_a_grok_that_is_down(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn("STOPPED")

    agent.outbox().flush_automatically()

    assert agent.typed == []
    assert agent.queued() == ["held"]


def test_held_messages_show_as_sending_while_they_are_typed_and_leave_before_their_turn_is_emitted(
    tmp_path: Path,
) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    seen: list[Any] = []
    agent.on_typed = lambda _text: seen.append(
        (agent.outbox().is_emit_held, [entry["is_sending"] for entry in agent.published[-1]])
    )
    agent.outbox().set_held_events_emitter(lambda: seen.append(("emitted", agent.published[-1])))

    agent.outbox().flush_automatically()

    assert seen == [(True, [True]), ("emitted", [])]
    assert not agent.outbox().is_emit_held


def test_the_watcher_emits_again_after_a_typed_block_whose_settling_failed(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    outbox = agent.outbox()

    def fail_once_the_block_has_left(snapshot: list[dict[str, Any]]) -> None:
        if not snapshot:
            raise RuntimeError("the queue's publish failed")

    outbox.queue.attach(publish=fail_once_the_block_has_left, wake=outbox.wake)

    with pytest.raises(RuntimeError, match="the queue's publish failed"):
        outbox.type_held()

    assert agent.typed == ["held"]
    assert not outbox.is_emit_held


def test_a_held_message_is_identified_as_groks(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")

    (entry,) = agent.outbox().queue.snapshot()

    assert str(entry["queued_id"]).startswith("grok-")


def test_a_message_sent_while_another_is_being_typed_is_held(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.on_typed = lambda text: agent.outbox().send_or_hold("second", True) if text == "first" else None

    agent.outbox().send_or_hold("first", True)

    assert agent.typed == ["first"]
    assert agent.queued() == ["second"]


def test_a_turn_that_starts_between_the_check_and_the_typing_still_takes_the_block(tmp_path: Path) -> None:
    """grok queues what is typed into a turn that just started, and mngr confirms it: the block is delivered."""
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    agent.on_typed = lambda _text: agent.start_turn()

    agent.outbox().flush_automatically()
    agent.outbox().flush_automatically()

    assert agent.typed == ["held"]
    assert agent.queued() == []


def test_a_refused_block_stays_held_and_is_not_typed_again_by_itself(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    agent.send_failures.append(_REFUSED)

    for _pass in range(5):
        agent.outbox().flush_automatically()

    assert agent.typed == ["held"]
    assert agent.queued() == ["held"]
    assert [entry["is_sending"] for entry in agent.published[-1]] == [False]


def test_a_refused_block_is_typed_again_ahead_of_the_next_message(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    agent.send_failures.append(_REFUSED)
    agent.outbox().flush_automatically()

    assert agent.outbox().send_or_hold("next", True) is SendOutcome.OK

    assert agent.typed == ["held", "held\nnext"]
    assert agent.queued() == []


def test_a_refused_block_is_typed_again_once_a_newer_message_is_held_behind_it(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    agent.send_failures.append(_REFUSED)
    agent.outbox().flush_automatically()
    agent.start_turn()
    agent.outbox().send_or_hold("newer", True)
    agent.end_turn()

    agent.outbox().flush_automatically()

    assert agent.typed == ["held", "held\nnewer"]
    assert agent.queued() == []


def test_a_failed_send_to_a_free_grok_raises_mngrs_reason_and_holds_nothing_of_it(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.send_failures.append(_REFUSED)

    with pytest.raises(SendFailedError) as raised:
        agent.outbox().send_or_hold("hello", True)

    assert (raised.value.detail, raised.value.kind) == (_REFUSED.detail, "input_blocked")
    assert agent.queued() == []


def test_a_refusal_costs_a_held_message_no_try_and_an_unconfirmed_send_does(tmp_path: Path) -> None:
    """A message grok may have taken is tried three times at most; one mngr refused outright can always be retried."""
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    queued_id = str(agent.outbox().queue.snapshot()[0]["queued_id"])

    for _try in range(4):
        agent.send_failures.append(_REFUSED)
        with pytest.raises(SendFailedError):
            agent.outbox().type_held()
    assert not agent.outbox().queue.is_exhausted(queued_id)

    for _try in range(3):
        agent.send_failures.append(_UNCONFIRMED)
        with pytest.raises(SendFailedError):
            agent.outbox().type_held()
    assert agent.outbox().queue.is_exhausted(queued_id)
    assert agent.outbox().type_held() is None
    assert agent.queued() == ["held"]


def test_a_block_grok_took_before_a_dialog_blocked_it_leaves_the_queue(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    agent.send_failures.append(SendFailedError("a dialog is open", str(SendFailureKind.INPUT_BLOCKED), True))

    agent.outbox().flush_automatically()

    assert agent.queued() == []


def test_a_held_block_mngr_sent_twice_is_noted_as_sent_again(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    agent.send_outcome = SendOutcome.RESENT
    noted: list[str] = []
    agent.outbox().set_resent_note(lambda text, _sent_after: noted.append(text))

    agent.outbox().flush_automatically()

    assert noted == ["held"]


@pytest.mark.parametrize(
    ("earlier_failure", "is_noted"), [(_REFUSED, False), (_UNCONFIRMED, True)], ids=["refused", "unconfirmed"]
)
def test_a_held_block_delivered_on_a_later_try_is_noted_as_sent_again_only_when_grok_may_hold_an_earlier_copy(
    tmp_path: Path, earlier_failure: SendFailedError, is_noted: bool
) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    noted: list[str] = []
    agent.outbox().set_resent_note(lambda text, _sent_after: noted.append(text))
    agent.send_failures.append(earlier_failure)
    agent.outbox().flush_automatically()

    agent.outbox().allow_automatic_retry()
    agent.outbox().flush_automatically()

    assert agent.typed == ["held", "held"]
    assert agent.queued() == []
    assert noted == (["held"] if is_noted else [])


def test_a_new_grok_process_returns_what_was_held_for_the_old_one_and_types_none_of_it(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "for the old process")

    agent.restart_process()
    agent.outbox().flush_automatically()
    notices_after_the_return = len(agent.change_notices)
    agent.outbox().flush_automatically()

    assert agent.typed == []
    assert agent.queued() == []
    assert agent.returned() == ["for the old process"]
    assert [entry["is_returned"] for entry in agent.published[-1]] == [True]
    assert len(agent.change_notices) == notices_after_the_return, "a returned message gives the worker nothing to do"


def test_a_message_held_then_the_workspace_restarted_is_returned_when_grok_next_starts(tmp_path: Path) -> None:
    """The restart sequence: a message held behind a turn, the workspace stopped (grok down, the chat app rebuilt
    from its journal), then grok started again, which moves its process-start marker."""
    agent = _agent_holding(tmp_path, "held during a turn")
    agent.end_turn("STOPPED")
    drop_outbox(agent.state_dir)
    assert agent.queued() == ["held during a turn"]

    agent.restart_process()
    agent.outbox().send_or_hold("sent after the start", True)

    assert agent.typed == ["sent after the start"]
    assert agent.returned() == ["held during a turn"]
    assert agent.session().take_returned_block() == "held during a turn"
    assert agent.returned() == []


def test_a_grok_launched_between_the_workers_look_and_its_claim_gets_nothing_held_for_the_grok_before_it(
    tmp_path: Path,
) -> None:
    """The dev-Studio run b5: a message held behind a turn, the workspace restarted mid-turn (grok's ``active`` marker
    left behind), the chat listing grok alive once its start returned, and a second message held behind that dead turn.
    grok's launch clears the marker and moves its process-start marker after the worker adopted the old process and
    before it found grok free."""
    agent = _agent_holding(tmp_path, "held across the restart")
    drop_outbox(agent.state_dir)
    agent.lifecycle_state = "WAITING"
    agent.outbox().send_or_hold("sent after the restart", True)
    assert agent.queued() == ["held across the restart", "sent after the restart"]
    agent.before_next_lifecycle_read = agent.launch

    agent.outbox().flush_automatically()

    assert agent.typed == []
    assert agent.queued() == []
    assert agent.returned() == ["held across the restart", "sent after the restart"]


def test_held_messages_survive_a_chat_app_restart_while_the_same_grok_runs(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    assert (agent.state_dir / OUTBOX_FILENAME).exists()

    drop_outbox(agent.state_dir)

    assert [entry["content"] for entry in get_outbox(agent.state_dir).queue.snapshot()] == ["held"]


def test_a_stop_in_progress_keeps_the_worker_from_typing(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()

    with agent.outbox().holding_automatic_flushes():
        agent.outbox().flush_automatically()
        assert agent.typed == []
    agent.outbox().flush_automatically()

    assert agent.typed == ["held"]


def test_the_worker_thread_types_what_is_held_when_it_is_woken(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.outbox().start()
    try:
        agent.end_turn()
        agent.outbox().wake()
        assert poll_until(lambda: agent.typed == ["held"], timeout=10.0, poll_interval=0.02)
    finally:
        agent.outbox().close()
    assert agent.queued() == []


def test_the_worker_ends_once_its_agent_is_no_longer_tracked_and_starts_again_when_it_is(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    outbox = agent.outbox()
    outbox.start()
    try:
        agent.is_tracked = False
        outbox.wake()
        assert poll_until(lambda: not outbox.is_worker_running, timeout=10.0, poll_interval=0.02)
        agent.end_turn()
        assert agent.typed == []

        agent.is_tracked = True
        outbox.start()
        outbox.wake()
        assert poll_until(lambda: agent.typed == ["held"], timeout=10.0, poll_interval=0.02)
    finally:
        outbox.close()


def test_a_control_command_is_groks_own_slash_command() -> None:
    assert model_command("grok-4.5").text == "/model grok-4.5"
    assert effort_command("xhigh").text == "/effort xhigh"


def test_a_held_pick_wakes_the_worker_and_is_never_shown_or_journalled(tmp_path: Path) -> None:
    agent = _agent(tmp_path, "RUNNING")
    outbox = agent.outbox()
    outbox.start()
    try:
        outbox.hold_control_command(model_command("grok-4.5"))
        agent.end_turn()
        outbox.wake()
        assert poll_until(lambda: agent.typed == ["/model grok-4.5"], timeout=10.0, poll_interval=0.02)
    finally:
        outbox.close()
    assert all(snapshot == [] for snapshot in agent.published)
    assert not (agent.state_dir / OUTBOX_FILENAME).exists()


def test_the_worker_types_each_pick_alone_model_first_and_the_newest_of_each_then_the_held_block(
    tmp_path: Path,
) -> None:
    agent = _agent_holding(tmp_path, "first", "second")
    outbox = agent.outbox()
    for command in (
        effort_command("low"),
        model_command("grok-4.6"),
        effort_command("xhigh"),
        model_command("grok-4.5"),
    ):
        outbox.hold_control_command(command)
    agent.end_turn()

    outbox.flush_automatically()

    assert agent.typed == ["/model grok-4.5", "/effort xhigh", "first\nsecond"]
    assert agent.queued() == []
    assert outbox.has_control_commands() is False


@pytest.mark.parametrize("lifecycle_state", ["RUNNING", "STOPPED", "UNKNOWN", None])
def test_no_pick_is_typed_while_mngr_does_not_report_grok_free(tmp_path: Path, lifecycle_state: str | None) -> None:
    agent = _agent(tmp_path, lifecycle_state)
    agent.outbox().hold_control_command(model_command("grok-4.5"))

    agent.outbox().flush_automatically()

    assert agent.typed == []
    assert agent.outbox().has_control_commands() is True


def test_a_pick_is_not_typed_while_mngrs_active_marker_shows_a_turn(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.start_turn()
    agent.lifecycle_state = "WAITING"
    agent.outbox().hold_control_command(effort_command("low"))

    agent.outbox().flush_automatically()

    assert agent.typed == []


@pytest.mark.parametrize("held_efforts", [(), ("low",)], ids=["model_only", "model_and_effort"])
def test_a_turn_that_starts_while_a_pick_is_typed_keeps_what_follows_held(
    tmp_path: Path, held_efforts: tuple[str, ...]
) -> None:
    agent = _agent_holding(tmp_path, "held")
    outbox = agent.outbox()
    outbox.hold_control_command(model_command("grok-4.5"))
    for level in held_efforts:
        outbox.hold_control_command(effort_command(level))
    agent.end_turn()
    agent.on_typed = lambda text: agent.start_turn() if text.startswith("/model") else None

    outbox.flush_automatically()

    assert agent.typed == ["/model grok-4.5"]
    assert agent.queued() == ["held"]
    agent.on_typed = None
    agent.end_turn()
    outbox.flush_automatically()
    assert agent.typed == ["/model grok-4.5", *(f"/effort {level}" for level in held_efforts), "held"]
    assert agent.queued() == []


def test_a_pick_the_model_state_already_records_is_dropped_untyped(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    record_model_state(agent.state_dir, "grok-4.5", "medium")
    agent.outbox().hold_control_command(model_command("grok-4.5"))
    agent.outbox().hold_control_command(effort_command("medium"))
    agent.end_turn()

    agent.outbox().flush_automatically()

    assert agent.typed == ["held"]
    assert agent.outbox().has_control_commands() is False


def test_each_pick_is_judged_by_the_model_state_the_one_before_it_left(tmp_path: Path) -> None:
    """A model switch can move grok to another effort, so the effort picked with it is judged after it."""
    agent = _agent(tmp_path)
    record_model_state(agent.state_dir, "grok-4.6", "low")
    agent.on_typed = (
        lambda text: record_model_state(agent.state_dir, "grok-4.5", "high") if text.startswith("/model") else None
    )
    agent.outbox().hold_control_command(model_command("grok-4.5"))
    agent.outbox().hold_control_command(effort_command("low"))

    agent.outbox().flush_automatically()

    assert agent.typed == ["/model grok-4.5", "/effort low"]


def test_a_newer_pick_made_while_an_older_one_is_typed_is_typed_after_it(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    outbox = agent.outbox()
    agent.on_typed = (
        lambda text: outbox.hold_control_command(model_command("grok-4.5")) if text == "/model grok-4.6" else None
    )
    outbox.hold_control_command(model_command("grok-4.6"))

    outbox.flush_automatically()

    assert agent.typed == ["/model grok-4.6", "/model grok-4.5"]
    assert outbox.has_control_commands() is False


def test_a_pick_mngr_did_not_deliver_holds_the_block_until_its_attempts_are_spent(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.outbox().hold_control_command(model_command("grok-4.5"))
    agent.end_turn()
    agent.send_failures.extend([_UNCONFIRMED] * MAX_DELIVERY_ATTEMPTS)

    for _pass in range(MAX_DELIVERY_ATTEMPTS):
        agent.outbox().flush_automatically()
        assert agent.queued() == ["held"]
    agent.outbox().flush_automatically()

    assert agent.typed == ["/model grok-4.5"] * MAX_DELIVERY_ATTEMPTS + ["held"]
    assert agent.queued() == []


def test_a_pick_whose_send_raises_is_charged_an_attempt(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.outbox().hold_control_command(effort_command("low"))

    def raise_from_mngr(_text: str) -> None:
        raise OSError("mngr could not reach the agent")

    agent.on_typed = raise_from_mngr
    for _pass in range(MAX_DELIVERY_ATTEMPTS):
        with pytest.raises(OSError):
            agent.outbox().flush_automatically()

    assert agent.typed == ["/effort low"] * MAX_DELIVERY_ATTEMPTS
    assert agent.outbox().has_control_commands() is False


def test_a_message_to_a_free_grok_is_typed_after_a_held_pick(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.outbox().hold_control_command(model_command("grok-4.5"))

    assert agent.outbox().send_or_hold("hello", True) is SendOutcome.OK

    assert agent.typed == ["/model grok-4.5", "hello"]
    assert agent.queued() == []


def test_a_message_behind_a_pick_mngr_did_not_deliver_is_held_not_typed(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.outbox().hold_control_command(model_command("grok-4.5"))
    agent.send_failures.append(_REFUSED)

    assert agent.outbox().send_or_hold("hello", True) is SendOutcome.OK

    assert agent.typed == ["/model grok-4.5"]
    assert agent.queued() == ["hello"]
    agent.outbox().flush_automatically()
    assert agent.typed == ["/model grok-4.5", "/model grok-4.5", "hello"]


def test_a_pick_is_typed_alone_when_the_held_block_already_failed_by_itself(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.end_turn()
    agent.send_failures.append(_REFUSED)
    agent.outbox().flush_automatically()
    agent.outbox().hold_control_command(effort_command("low"))

    agent.outbox().flush_automatically()

    assert agent.typed == ["held", "/effort low"]
    assert agent.queued() == ["held"]


def test_a_held_pick_outlives_a_grok_relaunch_and_a_stop(tmp_path: Path) -> None:
    agent = _agent_holding(tmp_path, "held")
    agent.outbox().hold_control_command(model_command("grok-4.5"))

    assert agent.outbox().queue.take_unclaimed()[0] == "held"
    agent.restart_process()
    agent.outbox().flush_automatically()

    assert agent.typed == ["/model grok-4.5"]


def test_a_stop_in_progress_keeps_a_pick_untyped(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    agent.outbox().hold_control_command(model_command("grok-4.5"))

    with agent.outbox().holding_automatic_flushes():
        agent.outbox().flush_automatically()
        assert agent.typed == []
    agent.outbox().flush_automatically()

    assert agent.typed == ["/model grok-4.5"]
