"""The workspace arming its own updates: the decision, and the minute that makes it against a staged workspace."""

import json
import math
import os
import shlex
import shutil
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from workspace_update_control import control
from workspace_update_control.arming import (
    ArmingFacts,
    LastDispatch,
    read_installed_version,
    should_auto_arm,
    tick_self_arming,
)
from workspace_update_control.channel import (
    CHANNEL_READ_INTERVAL_SECONDS,
    CLIENT_CEILING_HOLD_SECONDS,
)
from workspace_update_control.dispatcher import AgentEnvironment
from workspace_update_control.release_tags import RELEASE_TAG_FETCH_RETRY_SECONDS
from workspace_update_control.testing import (
    STAGED_FEED_BASE_URL,
    RecordingFeed,
    RecordingFeedByFile,
    StagedUpdateWorkspace,
    arm_schedule_in,
    armed_schedule,
    epoch_at,
    stage_checkout_at,
    stage_template_upstream,
    stage_update_workspace,
    update_settings_document,
    write_parent_file,
)

_INSTALLED = "minds-v0.9.0"
_ON_THE_CHANNEL = "minds-v0.10.0"

# The staged settings' window is 02:00 to 05:00, read in UTC while the workspace records no timezone.
_OUTSIDE_THE_WINDOW = epoch_at("2026-10-20T12:00:00+00:00")
_INSIDE_THE_WINDOW = epoch_at("2026-10-21T03:00:00+00:00")
_NOW = _OUTSIDE_THE_WINDOW

_NOTHING_IN_THE_WAY = ArmingFacts(
    is_enabled=True,
    is_scheduled=False,
    is_run_in_flight=False,
    shown_verdict="",
    run_chat_agent_name="",
    run_recurrence_id="",
    skipped_target_ref="",
    last_dispatch=None,
)
_UPDATE_CHAT = "update-to-minds-v0-4-1"


def _dispatch_to(target_ref: str, chat: str = _UPDATE_CHAT) -> LastDispatch:
    return LastDispatch(target_ref=target_ref, chat_agent_name=chat, recurrence_id="")


def _offered() -> bool:
    return True


def _not_offered() -> bool:
    return False


@pytest.mark.parametrize(
    ("facts", "is_armed"),
    [
        (_NOTHING_IN_THE_WAY, True),
        (_NOTHING_IN_THE_WAY._replace(is_enabled=False), False),
        (_NOTHING_IN_THE_WAY._replace(is_scheduled=True), False),
        (_NOTHING_IN_THE_WAY._replace(is_run_in_flight=True), False),
        (_NOTHING_IN_THE_WAY._replace(shown_verdict="NEEDS_DECISION"), False),
        (_NOTHING_IN_THE_WAY._replace(skipped_target_ref="minds-v0.4.1"), False),
        # A release skipped earlier does not hold back a newer one.
        (_NOTHING_IN_THE_WAY._replace(skipped_target_ref="minds-v0.4.0"), True),
        # A run that failed after its lead's best effort is not retried unwatched.
        (
            _NOTHING_IN_THE_WAY._replace(
                shown_verdict="STUCK", run_chat_agent_name=_UPDATE_CHAT
            ),
            False,
        ),
        # A run that landed is no reason to hold the next release back.
        (
            _NOTHING_IN_THE_WAY._replace(
                shown_verdict="UPDATED", run_chat_agent_name="update-to-minds-v0-4-0"
            ),
            True,
        ),
    ],
)
def test_the_workspace_arms_only_with_arming_on_and_nothing_in_the_way(
    facts: ArmingFacts, is_armed: bool
) -> None:
    assert should_auto_arm(facts, "minds-v0.4.1", _offered) is is_armed


def test_a_workspace_that_is_not_behind_the_version_is_not_armed() -> None:
    assert should_auto_arm(_NOTHING_IN_THE_WAY, "minds-v0.4.1", _not_offered) is False


@pytest.mark.parametrize(
    "facts",
    [
        _NOTHING_IN_THE_WAY._replace(is_enabled=False),
        _NOTHING_IN_THE_WAY._replace(is_scheduled=True),
        _NOTHING_IN_THE_WAY._replace(skipped_target_ref="minds-v0.4.1"),
        _NOTHING_IN_THE_WAY._replace(last_dispatch=_dispatch_to("minds-v0.4.1")),
    ],
)
def test_the_checkouts_version_is_not_asked_for_when_something_else_already_decides(
    facts: ArmingFacts,
) -> None:
    asked: list[bool] = []

    assert (
        should_auto_arm(facts, "minds-v0.4.1", lambda: bool(asked.append(True)))
        is False
    )
    assert asked == []


@pytest.mark.parametrize("shown_verdict", ("STUCK", ""), ids=("shown", "dismissed"))
def test_a_failed_release_is_tried_again_only_once_a_newer_one_is_out(
    shown_verdict: str,
) -> None:
    """Reading the failure dismisses it; the attempt is still on record, so dismissing arms nothing again."""
    facts = _NOTHING_IN_THE_WAY._replace(
        shown_verdict=shown_verdict,
        run_chat_agent_name=_UPDATE_CHAT,
        last_dispatch=_dispatch_to("minds-v0.4.1"),
    )

    assert should_auto_arm(facts, "minds-v0.4.1", _offered) is False
    assert should_auto_arm(facts, "minds-v0.4.2", _offered) is True


def test_a_shown_failure_the_last_dispatch_did_not_make_holds_the_release_back() -> (
    None
):
    failed_by_hand = _NOTHING_IN_THE_WAY._replace(
        shown_verdict="REFUSED",
        run_chat_agent_name="update-by-hand",
        last_dispatch=_dispatch_to("minds-v0.4.1"),
    )

    assert should_auto_arm(failed_by_hand, "minds-v0.4.2", _offered) is False


@pytest.mark.parametrize("shown_verdict", ("", "STUCK"), ids=("dismissed", "shown"))
def test_the_release_on_the_channel_is_armed_after_a_run_to_a_version_the_user_named(
    shown_verdict: str,
) -> None:
    facts = _NOTHING_IN_THE_WAY._replace(
        shown_verdict=shown_verdict,
        run_chat_agent_name=_UPDATE_CHAT,
        last_dispatch=_dispatch_to("minds-v0.3.15"),
    )

    assert should_auto_arm(facts, "minds-v0.4.1", _offered) is True


@pytest.mark.parametrize(
    ("run_recurrence_id", "is_armed"),
    [("recurrence-agent-run", True), ("recurrence-agent-earlier", False)],
    ids=("the_dispatchs_failure", "an_earlier_failure_in_the_same_chat"),
)
def test_auto_arming_tells_the_last_dispatchs_failure_by_its_recurrence_id(
    run_recurrence_id: str, is_armed: bool
) -> None:
    """A failure the last dispatch did not make says nothing of what it aimed at, though its chat was Updates too."""
    facts = _NOTHING_IN_THE_WAY._replace(
        shown_verdict="STUCK",
        run_chat_agent_name="Updates",
        run_recurrence_id=run_recurrence_id,
        last_dispatch=LastDispatch(
            target_ref="minds-v0.3.15",
            chat_agent_name="Updates",
            recurrence_id="recurrence-agent-run",
        ),
    )

    assert should_auto_arm(facts, "minds-v0.4.1", _offered) is is_armed


def _stage_a_workspace_behind_its_channel(
    staged: StagedUpdateWorkspace, **settings: Any
) -> RecordingFeed:
    """A checkout at ``_INSTALLED`` with update settings (arming on unless ``settings`` say otherwise), and a feed
    whose stable channel is on ``_ON_THE_CHANNEL``."""
    stage_checkout_at(staged.root, ("the template at a release", _INSTALLED))
    staged.write_state("settings.json", update_settings_document(**settings))
    return RecordingFeed(_ON_THE_CHANNEL)


def _tick(staged: StagedUpdateWorkspace, feed: RecordingFeed, now: float) -> float:
    return tick_self_arming(
        now=now,
        live_cron_dir=str(staged.live_cron_dir),
        agent_environment=AgentEnvironment(),
        fetch_channel_file=feed,
    )


def _armed_target(staged: StagedUpdateWorkspace) -> str | None:
    schedule = staged.read_state("schedule.json")
    return schedule["ceiling"] if schedule is not None else None


def test_a_workspace_behind_its_channel_arms_its_own_update_with_no_client_present(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)

    _tick(staged, feed, _NOW)

    assert feed.asked == [f"{STAGED_FEED_BASE_URL}/stable-workspace.json"]
    assert staged.read_state("schedule.json") == {
        "schema": 1,
        "armed_at": _NOW,
        "marked_chat": "",
        "marked_recurrence_id": "",
        "marked_at": None,
        "window_seen_open_at": None,
        "pending_skip_reason": "",
        "next_attempt_at": None,
        "last_skip_reason": "",
        "last_skip_at": None,
        "ceiling": _ON_THE_CHANNEL,
        "window_start_minute_utc": 2 * 60,
        "window_length_minutes": 3 * 60,
        "is_backup_configured": False,
        "override_ref": "",
        "is_auto_armed": True,
    }
    assert (staged.live_cron_dir / "update-self-dispatch").exists()
    assert any(
        line.endswith(f"armed the update to {_ON_THE_CHANNEL} for the workspace itself")
        for line in staged.dispatcher_log_lines()
    )


def test_a_workspace_arms_for_its_channels_workspace_update_pin_and_not_the_release_web_creates_start_at(
    staged: StagedUpdateWorkspace,
) -> None:
    """The feed names a newer release for new web workspaces (and in the file templates before this one read) than
    for this channel's workspaces: the workspace stays where its own pin says."""
    stage_checkout_at(staged.root, ("the template at a release", _INSTALLED))
    staged.write_state("settings.json", update_settings_document())
    feed = RecordingFeedByFile(
        {
            "stable-workspace.json": _INSTALLED,
            "stable-web-create.json": _ON_THE_CHANNEL,
            "stable-web.json": _ON_THE_CHANNEL,
        }
    )

    _tick(staged, feed, _NOW)

    assert _armed_target(staged) is None
    assert feed.asked == [f"{STAGED_FEED_BASE_URL}/stable-workspace.json"]


def test_the_armed_window_is_the_settings_hours_in_the_workspaces_recorded_timezone(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    (staged.root / "data" / ".state" / "user_timezone").write_text(
        "America/Los_Angeles\n"
    )
    staged.write_backup_credentials()

    _tick(staged, feed, _NOW)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    # 02:00 in Los Angeles is 09:00 UTC in October.
    assert (schedule["window_start_minute_utc"], schedule["window_length_minutes"]) == (
        9 * 60,
        3 * 60,
    )
    assert schedule["is_backup_configured"] is True


def test_the_armed_window_is_the_workspaces_own_hours_where_it_has_them(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(
        staged, window_start_hour_here=22, window_end_hour_here=1
    )

    _tick(staged, feed, _NOW)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["window_start_minute_utc"], schedule["window_length_minutes"]) == (
        22 * 60,
        3 * 60,
    )

    # Hours of its own that the owner takes away again leave the account's in force.
    staged.write_state("settings.json", update_settings_document())
    _tick(staged, feed, _NOW + 60)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["window_start_minute_utc"], schedule["window_length_minutes"]) == (
        2 * 60,
        3 * 60,
    )


@pytest.mark.parametrize(
    ("is_enabled", "is_enabled_here", "is_armed"),
    [
        (False, None, False),
        (True, False, False),
        (False, True, True),
    ],
)
def test_arming_follows_the_workspaces_own_answer_and_then_the_accounts(
    staged: StagedUpdateWorkspace,
    is_enabled: bool,
    is_enabled_here: bool | None,
    is_armed: bool,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(
        staged,
        is_auto_update_enabled=is_enabled,
        is_auto_update_enabled_here=is_enabled_here,
    )

    _tick(staged, feed, _NOW)

    assert (staged.read_state("schedule.json") is not None) is is_armed
    # The channel's version is read for display whether or not the workspace arms.
    channel_version = staged.read_state("channel-version.json")
    assert channel_version is not None
    assert channel_version["template_ref"] == _ON_THE_CHANNEL


def test_a_workspace_with_no_update_settings_reads_no_feed_and_arms_nothing(
    staged: StagedUpdateWorkspace,
) -> None:
    stage_checkout_at(staged.root, ("the template at a release", _INSTALLED))
    feed = RecordingFeed(_ON_THE_CHANNEL)

    _tick(staged, feed, _NOW)

    assert feed.asked == []
    assert not (staged.root / "data").exists()


@pytest.mark.parametrize(
    "on_the_channel",
    [_INSTALLED, "minds-v0.8.0"],
    ids=("the-version-installed", "an-older-version"),
)
def test_a_workspace_that_is_not_behind_its_channel_arms_nothing(
    staged: StagedUpdateWorkspace, on_the_channel: str
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    feed.template_ref = on_the_channel

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") is None


def test_a_workspace_moved_to_a_channel_behind_its_version_reads_it_at_once_and_stays_where_it_is(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    _tick(staged, feed, _NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL

    # The owner moves the workspace to a channel that is on an older release than the one installed.
    staged.write_state("settings.json", update_settings_document(channel="stable"))
    feed.template_ref = "minds-v0.8.0"
    _tick(staged, feed, _NOW + 60)

    assert feed.asked == [
        f"{STAGED_FEED_BASE_URL}/beta-workspace.json",
        f"{STAGED_FEED_BASE_URL}/stable-workspace.json",
    ]
    channel_version = staged.read_state("channel-version.json")
    assert channel_version is not None
    assert (channel_version["channel"], channel_version["template_ref"]) == (
        "stable",
        "minds-v0.8.0",
    )
    # The update armed for the channel it left is cancelled, and none is armed to the older release.
    assert staged.read_state("schedule.json") is None

    _tick(staged, feed, _NOW + 120)

    assert staged.read_state("schedule.json") is None

    # Once that channel passes the workspace's version, the workspace follows it.
    feed.template_ref = "minds-v0.9.1"
    _tick(staged, feed, _NOW + 60 + CHANNEL_READ_INTERVAL_SECONDS)

    assert _armed_target(staged) == "minds-v0.9.1"


def test_a_schedule_armed_for_a_channel_the_workspace_left_is_cancelled_before_the_new_channel_is_read(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    _tick(staged, feed, _NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL

    # Nothing is cancelled while the settings name the channel the schedule was armed for.
    assert control.cancel_schedule_armed_for_a_channel_left(_NOW + 30) is False
    assert _armed_target(staged) == _ON_THE_CHANNEL

    staged.write_state("settings.json", update_settings_document(channel="stable"))

    assert control.cancel_schedule_armed_for_a_channel_left(_NOW + 60) is True

    assert staged.read_state("schedule.json") is None
    assert staged.read_state("schedule-origin.json") is None
    assert any(
        line.endswith("it was armed for a channel the workspace no longer follows")
        for line in staged.dispatcher_log_lines()
    )
    assert control.cancel_schedule_armed_for_a_channel_left(_NOW + 120) is False


def test_a_schedule_armed_for_a_channel_the_workspace_left_does_not_stand_while_the_new_channel_cannot_be_read(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    _tick(staged, feed, _NOW)
    staged.write_state("settings.json", update_settings_document(channel="stable"))
    feed.template_ref = None

    # The arming half has no version of the new channel to hold the schedule against, and leaves it.
    _tick(staged, feed, _NOW + 60)
    assert _armed_target(staged) == _ON_THE_CHANNEL

    assert control.cancel_schedule_armed_for_a_channel_left(_NOW + 120) is True

    assert staged.read_state("schedule.json") is None


def test_a_request_that_reads_the_new_channels_version_cancels_the_schedule_armed_for_the_channel_left_first(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    _tick(staged, feed, _INSIDE_THE_WINDOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL
    staged.write_state("settings.json", update_settings_document(channel="stable"))
    feed.template_ref = "minds-v0.8.0"

    # A start that leaves the newest version to the workspace reads the new channel's, so the workspace holds a
    # version for the channel its settings name from then on. Its chat is still being created a minute later.
    answer = control.start_update(
        ceiling=None,
        override_ref="minds-v0.9.1",
        is_backup_configured=None,
        now=_INSIDE_THE_WINDOW + 30,
        live_cron_dir=str(staged.live_cron_dir),
        proc_root=str(staged.proc_root),
        agent_environment=AgentEnvironment(),
        read_agents=staged.read_listed_agents,
        run_in_background=lambda create: None,
        clock=lambda: _INSIDE_THE_WINDOW + 30,
        fetch_channel_file=feed,
    )

    assert answer["outcome"] == "STARTING"
    channel_version = staged.read_state("channel-version.json")
    assert channel_version is not None
    assert (channel_version["channel"], channel_version["template_ref"]) == (
        "stable",
        "minds-v0.8.0",
    )
    assert staged.read_state("schedule.json") is None
    assert staged.read_state("schedule-origin.json") is None

    # The window is open, and the dispatcher's minute starts nothing for the channel left.
    assert (
        control.cancel_schedule_armed_for_a_channel_left(_INSIDE_THE_WINDOW + 60)
        is False
    )
    staged.tick(_INSIDE_THE_WINDOW + 60)

    assert staged.update_starts() == []


def test_a_schedule_somebody_asked_for_stands_when_the_workspace_leaves_its_channel(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    arm_schedule_in(staged, feed, now=_NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL
    staged.write_state("settings.json", update_settings_document(channel="stable"))

    assert control.cancel_schedule_armed_for_a_channel_left(_NOW + 60) is False

    assert _armed_target(staged) == _ON_THE_CHANNEL


def test_a_schedule_armed_for_a_version_a_client_named_stands_when_the_workspace_leaves_its_channel(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    # Armed by a client for the version it names, with the window and the backup flag left to the workspace.
    armed = arm_schedule_in(
        staged,
        feed,
        now=_NOW - CLIENT_CEILING_HOLD_SECONDS,
        ceiling="minds-v0.9.5",
        is_auto_armed=True,
    )["schedule"]
    assert staged.read_state("schedule-origin.json") is not None
    staged.write_state("settings.json", update_settings_document(channel="stable"))

    assert control.cancel_schedule_armed_for_a_channel_left(_NOW) is False

    assert staged.read_state("schedule.json") == armed


def test_a_schedule_armed_for_a_channel_left_stands_while_a_client_that_names_its_version_keeps_asking(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    _tick(staged, feed, _NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL
    staged.write_state("settings.json", update_settings_document(channel="stable"))
    # A desktop from before the workspace armed its own updates rewrites the schedule with its own values.
    swept_at = _NOW + 30
    refreshed = _sweep_as_a_client_that_names_its_version(staged, feed, swept_at)

    assert control.cancel_schedule_armed_for_a_channel_left(_NOW + 60) is False

    assert refreshed is not None
    assert staged.read_state("schedule.json") == refreshed

    # Once that client stops asking, the schedule is the workspace's own to cancel again.
    assert (
        control.cancel_schedule_armed_for_a_channel_left(
            swept_at + CLIENT_CEILING_HOLD_SECONDS
        )
        is True
    )

    assert staged.read_state("schedule.json") is None


def test_a_schedule_the_workspace_armed_stands_once_it_holds_no_update_settings(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, channel="beta")
    _tick(staged, feed, _NOW)
    armed = staged.read_state("schedule.json")
    origin = staged.read_state("schedule-origin.json")
    assert armed is not None and origin is not None
    staged.state_path("settings.json").unlink()

    assert control.cancel_schedule_armed_for_a_channel_left(_NOW + 60) is False

    assert staged.read_state("schedule.json") == armed
    assert staged.read_state("schedule-origin.json") == origin


def test_a_checkout_that_names_no_version_arms_nothing(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("settings.json", update_settings_document())

    _tick(staged, RecordingFeed(_ON_THE_CHANNEL), _NOW)

    assert staged.read_state("schedule.json") is None


def _stage_a_workspace_with_none_of_its_templates_tags(
    staged: StagedUpdateWorkspace,
) -> RecordingFeed:
    """A checkout at ``_INSTALLED`` that holds no tag saying so, as one made from a published copy of the
    template, with update settings and a feed whose stable channel is on ``_ON_THE_CHANNEL``."""
    stage_checkout_at(staged.root, ("the template at a release", ""))
    stage_template_upstream(
        staged.root, staged.root.parent / "template-upstream", _INSTALLED
    )
    staged.write_state("settings.json", update_settings_document())
    return RecordingFeed(_ON_THE_CHANNEL)


def _tag_fetch_attempted_at(staged: StagedUpdateWorkspace) -> float | None:
    """When the staged workspace last tried to fetch its template's release tags; None when it never did."""
    record = staged.read_state("release-tags-fetch.json")
    return record["attempted_at"] if record is not None else None


def test_a_checkout_with_none_of_its_templates_tags_fetches_them_and_arms_in_the_same_minute(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_with_none_of_its_templates_tags(staged)

    _tick(staged, feed, _NOW)

    installed = staged.read_state("installed-version.json")
    assert installed is not None and installed["template_ref"] == _INSTALLED
    assert _armed_target(staged) == _ON_THE_CHANNEL


def test_a_workspace_that_does_not_arm_itself_still_fetches_the_tags_that_name_its_version(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_with_none_of_its_templates_tags(staged)
    staged.write_state(
        "settings.json", update_settings_document(is_auto_update_enabled=False)
    )

    _tick(staged, feed, _NOW)

    assert read_installed_version(_NOW) == _INSTALLED
    assert staged.read_state("schedule.json") is None


def test_no_tags_are_fetched_while_an_update_is_running(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_with_none_of_its_templates_tags(staged)
    staged.write_state("run.json", {"chat_agent_name": "update", "started_at": _NOW})

    _tick(staged, feed, _NOW)

    assert staged.read_state("release-tags-fetch.json") is None
    assert read_installed_version(_NOW) == ""

    # The run ends, and the next read of the channel fetches them.
    staged.write_state(
        "run.json",
        {"chat_agent_name": "update", "started_at": _NOW, "verdict": "REFUSED"},
    )
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert read_installed_version(_NOW + CHANNEL_READ_INTERVAL_SECONDS) == _INSTALLED


def test_tags_that_cannot_be_fetched_are_tried_again_once_a_day_and_only_when_the_channel_is_read(
    staged: StagedUpdateWorkspace,
) -> None:
    stage_checkout_at(staged.root, ("the template at a release", ""))
    write_parent_file(staged.root, str(staged.root.parent / "no-such-template"))
    staged.write_state("settings.json", update_settings_document())
    feed = RecordingFeed(_ON_THE_CHANNEL)

    _tick(staged, feed, _NOW)
    assert _tag_fetch_attempted_at(staged) == _NOW

    _tick(staged, feed, _NOW + 60)
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)
    assert _tag_fetch_attempted_at(staged) == _NOW

    # The channel is read a minute before the day is out, so the minute the day is out in reads nothing.
    a_day_later = _NOW + RELEASE_TAG_FETCH_RETRY_SECONDS
    _tick(staged, feed, a_day_later - 60)
    _tick(staged, feed, a_day_later)
    assert _tag_fetch_attempted_at(staged) == _NOW

    the_next_read = a_day_later - 60 + CHANNEL_READ_INTERVAL_SECONDS
    _tick(staged, feed, the_next_read)
    assert _tag_fetch_attempted_at(staged) == the_next_read
    assert staged.read_state("schedule.json") is None


def test_a_workspace_whose_settings_name_no_feed_still_fetches_the_tags_that_name_its_version(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_with_none_of_its_templates_tags(staged)
    # What a tier that publishes no release feed writes: there is no channel to read a version for.
    staged.write_state("settings.json", update_settings_document(feed_base_url=""))

    _tick(staged, feed, _NOW)

    assert feed.asked == []
    assert read_installed_version(_NOW) == _INSTALLED
    assert staged.read_state("schedule.json") is None


def test_tags_that_cannot_be_fetched_with_no_feed_named_are_still_tried_only_once_a_day(
    staged: StagedUpdateWorkspace,
) -> None:
    stage_checkout_at(staged.root, ("the template at a release", ""))
    write_parent_file(staged.root, str(staged.root.parent / "no-such-template"))
    staged.write_state("settings.json", update_settings_document(feed_base_url=""))
    feed = RecordingFeed(_ON_THE_CHANNEL)

    _tick(staged, feed, _NOW)
    _tick(staged, feed, _NOW + 60)
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)
    assert _tag_fetch_attempted_at(staged) == _NOW

    a_day_later = _NOW + RELEASE_TAG_FETCH_RETRY_SECONDS
    _tick(staged, feed, a_day_later)
    assert _tag_fetch_attempted_at(staged) == a_day_later


def test_a_checkout_that_names_its_version_fetches_nothing(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    write_parent_file(staged.root, str(staged.root.parent / "no-such-template"))

    _tick(staged, feed, _NOW)

    assert staged.read_state("release-tags-fetch.json") is None
    assert _armed_target(staged) == _ON_THE_CHANNEL


def test_a_version_the_user_skipped_is_not_armed_and_the_next_one_is(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    control.skip_target(target_ref=_ON_THE_CHANNEL, skipped_at=_NOW - 60)

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") is None

    feed.template_ref = "minds-v0.10.1"
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert _armed_target(staged) == "minds-v0.10.1"


def test_a_version_a_run_already_went_out_for_is_not_armed_again(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    run_started_at = staged.write_failed_run(_ON_THE_CHANNEL, _NOW - 24 * 60 * 60)

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") is None

    control.record_dismissals(
        note_run_started_at=None, outcome_run_started_at=run_started_at
    )
    _tick(staged, feed, _NOW + 60)

    assert staged.read_state("schedule.json") is None

    feed.template_ref = "minds-v0.10.1"
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert _armed_target(staged) == "minds-v0.10.1"


def test_a_decision_waiting_for_the_user_holds_arming_back_until_they_dismiss_it(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    run_started_at = _NOW - 2 * 60 * 60
    staged.write_state(
        "run.json",
        {
            "chat_agent_name": "update-by-hand",
            "started_at": run_started_at,
            "verdict": "NEEDS_DECISION",
        },
    )

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") is None

    control.record_dismissals(
        note_run_started_at=None, outcome_run_started_at=run_started_at
    )
    _tick(staged, feed, _NOW + 60)

    assert _armed_target(staged) == _ON_THE_CHANNEL


def test_a_run_with_no_verdict_holds_arming_back(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    staged.write_state(
        "run.json", {"chat_agent_name": "update-by-hand", "started_at": _NOW - 60}
    )

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") is None


def test_a_channel_file_that_cannot_be_read_arms_nothing(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    feed.template_ref = None

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") is None
    channel_version = staged.read_state("channel-version.json")
    assert channel_version is not None
    assert (channel_version["template_ref"], channel_version["error"]) == (
        "",
        "the feed is down",
    )


def test_a_read_that_fails_keeps_the_last_version_for_display_and_arms_nothing_on_it(
    staged: StagedUpdateWorkspace,
) -> None:
    """The version read an hour ago is skipped, so nothing is armed then; once the feed is down, the skip's
    removal still arms nothing, because the last read is not one that succeeded."""
    feed = _stage_a_workspace_behind_its_channel(staged)
    control.skip_target(target_ref=_ON_THE_CHANNEL, skipped_at=_NOW - 60)
    _tick(staged, feed, _NOW)
    staged.state_path("skipped-target.json").unlink()
    feed.template_ref = None
    later = _NOW + CHANNEL_READ_INTERVAL_SECONDS

    _tick(staged, feed, later)

    assert staged.read_state("schedule.json") is None
    channel_version = staged.read_state("channel-version.json")
    assert channel_version is not None
    assert (
        channel_version["template_ref"],
        channel_version["read_at"],
        channel_version["checked_at"],
        channel_version["error"],
    ) == (_ON_THE_CHANNEL, _NOW, later, "the feed is down")


def test_the_feed_is_read_at_most_once_an_hour_however_often_the_minute_runs(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged, is_auto_update_enabled=False)

    for minute in range(60):
        _tick(staged, feed, _NOW + minute * 60)

    assert len(feed.asked) == 1

    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert len(feed.asked) == 2


def test_the_checkouts_version_is_read_once_while_the_run_record_stands_still(
    staged: StagedUpdateWorkspace,
) -> None:
    stage_checkout_at(staged.root, ("the template at a release", _INSTALLED))

    assert read_installed_version(_NOW) == _INSTALLED

    stage_checkout_at(
        staged.root, ("update-self: merge upstream template (minds-v0.10.0)", "")
    )

    # The checkout moved without a run saying so, which is read again only once the hour is out.
    assert read_installed_version(_NOW + 60) == _INSTALLED
    assert read_installed_version(_NOW + 60 * 60) == "minds-v0.10.0"


def test_a_read_of_the_checkouts_version_that_git_could_not_make_is_not_kept(
    staged: StagedUpdateWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage_checkout_at(staged.root, ("the template at a release", _INSTALLED))
    path_with_git = os.environ["PATH"]
    # The stub tools alone, so there is no git to run.
    monkeypatch.setenv("PATH", str(staged.bin_dir))

    assert read_installed_version(_NOW) == ""
    assert staged.read_state("installed-version.json") is None

    monkeypatch.setenv("PATH", path_with_git)

    assert read_installed_version(_NOW + 60) == _INSTALLED


def test_the_checkouts_version_is_read_again_once_a_run_records_a_verdict(
    staged: StagedUpdateWorkspace,
) -> None:
    stage_checkout_at(staged.root, ("the template at a release", _INSTALLED))
    staged.write_state("run.json", {"chat_agent_name": "update", "started_at": _NOW})
    assert read_installed_version(_NOW) == _INSTALLED
    stage_checkout_at(
        staged.root, ("update-self: merge upstream template (minds-v0.10.0)", "")
    )

    staged.write_state(
        "run.json",
        {"chat_agent_name": "update", "started_at": _NOW, "verdict": "UPDATED"},
    )

    assert read_installed_version(_NOW + 60) == "minds-v0.10.0"


def test_a_self_armed_update_starts_inside_the_window_and_not_outside_it(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _tick(staged, feed, _OUTSIDE_THE_WINDOW)

    staged.tick(_OUTSIDE_THE_WINDOW + 60)

    assert staged.update_starts() == []

    staged.tick(_INSIDE_THE_WINDOW)

    calls = staged.recurrence_calls()
    assert len(calls) == 1
    assert f"- Target: {_ON_THE_CHANNEL}" in calls[0][-1]
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None
    assert (dispatch["target_ref"], dispatch["started_by"]) == (
        _ON_THE_CHANNEL,
        "scheduled",
    )


def test_a_self_armed_schedule_follows_the_channel_and_the_settings(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _tick(staged, feed, _NOW)
    armed = staged.read_state("schedule.json")
    assert armed is not None
    armed_at = armed["armed_at"]
    feed.template_ref = "minds-v0.10.1"
    staged.write_state(
        "settings.json",
        update_settings_document(window_start_hour=22, window_end_hour=23),
    )

    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (
        schedule["ceiling"],
        schedule["window_start_minute_utc"],
        schedule["window_length_minutes"],
        schedule["armed_at"],
        schedule["is_auto_armed"],
    ) == ("minds-v0.10.1", 22 * 60, 60, armed_at, True)


def test_a_schedule_a_client_armed_with_its_own_values_is_left_to_that_client(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    armed = arm_schedule_in(
        staged,
        feed,
        now=_NOW - CLIENT_CEILING_HOLD_SECONDS,
        ceiling="minds-v0.9.5",
        window=(9 * 60, 3 * 60),
        is_backup_configured=True,
    )["schedule"]

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") == armed
    assert staged.read_state("schedule-origin.json") is None


def _skip(staged: StagedUpdateWorkspace, target_ref: str) -> None:
    control.skip_target(target_ref=target_ref, skipped_at=_NOW - 60)


def _fail_a_run_to(staged: StagedUpdateWorkspace, target_ref: str) -> None:
    """A run that went out for ``target_ref`` a day ago and ended stuck."""
    staged.write_failed_run(target_ref, _NOW - 24 * 60 * 60)


def _hold_nothing_back(staged: StagedUpdateWorkspace, target_ref: str) -> None:
    pass


@pytest.mark.parametrize(
    ("hold_back", "moved_to", "reason"),
    [
        (_skip, "minds-v0.10.1", "was skipped or already tried"),
        (_fail_a_run_to, "minds-v0.10.1", "was skipped or already tried"),
        # A channel taken back to the version the workspace is on.
        (_hold_nothing_back, _INSTALLED, "is not behind"),
    ],
    ids=["skipped", "already-tried", "not-behind"],
)
def test_a_self_armed_schedule_is_cancelled_when_its_channel_moves_to_a_version_the_workspace_does_not_arm(
    staged: StagedUpdateWorkspace,
    hold_back: Callable[[StagedUpdateWorkspace, str], None],
    moved_to: str,
    reason: str,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    hold_back(staged, moved_to)
    _tick(staged, feed, _NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL

    feed.template_ref = moved_to
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert staged.read_state("schedule.json") is None
    assert staged.read_state("schedule-origin.json") is None
    assert any(
        moved_to in line and "cancelled" in line and reason in line
        for line in staged.dispatcher_log_lines()
    )

    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS + 60)

    assert staged.read_state("schedule.json") is None


def test_a_self_armed_schedule_follows_its_channel_back_while_the_checkouts_version_cannot_be_read(
    staged: StagedUpdateWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _tick(staged, feed, _NOW)
    # The stub tools alone, so there is no git to run once the hour's read is out.
    monkeypatch.setenv("PATH", str(staged.bin_dir))

    feed.template_ref = _INSTALLED
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert _armed_target(staged) == _INSTALLED


def test_a_self_armed_schedule_for_a_skipped_version_is_cancelled(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _tick(staged, feed, _NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL
    # A skip whose own cancel came ahead of the arm, so the schedule stands at a skipped version.
    staged.write_state(
        "skipped-target.json",
        {"schema": 1, "target_ref": _ON_THE_CHANNEL, "skipped_at": _NOW},
    )

    _tick(staged, feed, _NOW + 60)

    assert staged.read_state("schedule.json") is None
    assert staged.read_state("schedule-origin.json") is None

    _tick(staged, feed, _NOW + 120)

    assert staged.read_state("schedule.json") is None


def _write_when_git_runs(
    staged: StagedUpdateWorkspace, name: str, content: Mapping[str, Any]
) -> None:
    """Have every run of git first write ``content`` to the state file ``name``.

    The minute reads the checkout's version from git after it has read the workspace's own files and before it
    arms, so that is a write that lands between the two.
    """
    git = shutil.which("git")
    assert git is not None
    written = shlex.quote(json.dumps(dict(content)))
    wrapper = staged.bin_dir / "git"
    wrapper.write_text(
        f"#!/bin/sh\nprintf '%s' {written} > {shlex.quote(str(staged.state_path(name)))}\n"
        f'exec {shlex.quote(git)} "$@"\n'
    )
    wrapper.chmod(0o755)


def test_a_skip_recorded_while_the_minute_decides_leaves_nothing_armed(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _write_when_git_runs(
        staged,
        "skipped-target.json",
        {"schema": 1, "target_ref": _ON_THE_CHANNEL, "skipped_at": _NOW},
    )

    _tick(staged, feed, _NOW)

    assert staged.read_state("skipped-target.json") is not None
    assert staged.read_state("schedule.json") is None
    assert staged.read_state("schedule-origin.json") is None

    _tick(staged, feed, _NOW + 60)

    assert staged.read_state("schedule.json") is None


def test_a_schedule_the_user_arms_while_the_minute_decides_stands_as_they_armed_it(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    armed_by_the_user = armed_schedule(
        _NOW + 1, ceiling="minds-v0.9.5", is_backup_configured=True, is_auto_armed=False
    )
    _write_when_git_runs(staged, "schedule.json", armed_by_the_user)

    _tick(staged, feed, _NOW)

    assert staged.read_state("schedule.json") == armed_by_the_user
    assert staged.read_state("schedule-origin.json") is None
    assert not any(
        "for the workspace itself" in line for line in staged.dispatcher_log_lines()
    )

    _tick(staged, feed, _NOW + 60)

    assert staged.read_state("schedule.json") == armed_by_the_user


def test_a_schedule_the_user_arms_while_the_minute_decides_to_cancel_its_own_stands_as_they_armed_it(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _tick(staged, feed, _NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL
    armed_by_the_user = armed_schedule(
        _NOW + 1, ceiling="minds-v0.9.5", is_backup_configured=True, is_auto_armed=False
    )
    _write_when_git_runs(staged, "schedule.json", armed_by_the_user)

    # A channel taken back to the version the workspace is on, which the minute learns from git.
    feed.template_ref = _INSTALLED
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert staged.read_state("schedule.json") == armed_by_the_user
    assert not any("cancelled" in line for line in staged.dispatcher_log_lines())


def test_a_self_armed_schedule_follows_its_channel_past_a_version_skipped_earlier(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _skip(staged, "minds-v0.9.9")
    _tick(staged, feed, _NOW)

    feed.template_ref = "minds-v0.10.1"
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert _armed_target(staged) == "minds-v0.10.1"


def test_a_schedule_a_client_armed_follows_the_channel_to_a_version_the_workspace_would_not_arm(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    _skip(staged, "minds-v0.10.1")
    arm_schedule_in(staged, feed, now=_NOW)
    assert _armed_target(staged) == _ON_THE_CHANNEL

    feed.template_ref = "minds-v0.10.1"
    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["ceiling"], schedule["is_auto_armed"]) == ("minds-v0.10.1", False)


def _sweep_as_a_client_that_names_its_version(
    staged: StagedUpdateWorkspace, feed: RecordingFeed, now: float
) -> dict[str, Any] | None:
    """The refresh a desktop's sweep sends: its newest version, its window, and its backup flag; the schedule
    as the refresh left it."""
    answer: dict[str, Any] = control.refresh_schedule(
        ceiling="minds-v0.9.5",
        window_start_minute_utc=9 * 60,
        window_length_minutes=3 * 60,
        is_backup_configured=True,
        now=now,
        live_cron_dir=str(staged.live_cron_dir),
        fetch_channel_file=feed,
    )
    return answer["schedule"]


def test_a_client_that_names_its_newest_version_holds_the_workspace_to_it_while_it_keeps_asking(
    staged: StagedUpdateWorkspace,
) -> None:
    """A desktop from before the workspace armed its own updates names its newest version when it refreshes."""
    feed = _stage_a_workspace_behind_its_channel(staged)
    _sweep_as_a_client_that_names_its_version(staged, feed, _NOW)

    _tick(staged, feed, _NOW + 60)

    assert _armed_target(staged) == "minds-v0.9.5"

    # That client's sweep refreshes the schedule with its own values, which the dispatcher then leaves alone.
    swept_at = _NOW + 300
    refreshed = _sweep_as_a_client_that_names_its_version(staged, feed, swept_at)
    _tick(staged, feed, swept_at + 60)

    assert refreshed is not None
    assert staged.read_state("schedule.json") == refreshed
    assert refreshed["window_start_minute_utc"] == 9 * 60

    # Once it stops asking, the workspace follows its channel and its own settings again.
    _tick(staged, feed, swept_at + CLIENT_CEILING_HOLD_SECONDS)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["ceiling"], schedule["window_start_minute_utc"]) == (
        _ON_THE_CHANNEL,
        2 * 60,
    )


def test_a_client_whose_newest_version_is_the_one_installed_holds_the_workspace_where_it_is(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    control.start_update(
        ceiling=_INSTALLED,
        override_ref="",
        is_backup_configured=True,
        now=_NOW,
        live_cron_dir=str(staged.live_cron_dir),
        proc_root=str(staged.proc_root),
        agent_environment=AgentEnvironment(),
        read_agents=staged.read_listed_agents,
        run_in_background=lambda work: None,
        clock=lambda: _NOW,
        fetch_channel_file=feed,
    )
    staged.state_path("last-start.json").unlink()

    _tick(staged, feed, _NOW + CLIENT_CEILING_HOLD_SECONDS - 60)

    assert staged.read_state("schedule.json") is None

    _tick(staged, feed, _NOW + CLIENT_CEILING_HOLD_SECONDS)

    assert _armed_target(staged) == _ON_THE_CHANNEL


def test_a_client_whose_newest_version_the_workspace_is_not_behind_leaves_the_workspaces_own_schedule_at_its_version(
    staged: StagedUpdateWorkspace,
) -> None:
    """A desktop from before the workspace armed its own updates refreshes whatever is armed with its newest
    version, which a workspace a newer client made is already at or past."""
    feed = _stage_a_workspace_behind_its_channel(staged)
    _tick(staged, feed, _OUTSIDE_THE_WINDOW)
    swept_at = _INSIDE_THE_WINDOW - 120

    answer: dict[str, Any] = control.refresh_schedule(
        ceiling=_INSTALLED,
        window_start_minute_utc=60,
        window_length_minutes=4 * 60,
        is_backup_configured=True,
        now=swept_at,
        live_cron_dir=str(staged.live_cron_dir),
        fetch_channel_file=feed,
    )
    _tick(staged, feed, swept_at + 60)

    assert staged.read_state("schedule.json") == answer["schedule"]
    assert (
        answer["schedule"]["ceiling"],
        answer["schedule"]["window_start_minute_utc"],
    ) == (_ON_THE_CHANNEL, 60)

    staged.tick(_INSIDE_THE_WINDOW)

    calls = staged.recurrence_calls()
    assert len(calls) == 1
    assert f"- Target: {_ON_THE_CHANNEL}" in calls[0][-1]


def test_a_client_that_names_no_release_holds_arming_back_altogether(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    control.refresh_schedule(
        ceiling="main",
        window_start_minute_utc=9 * 60,
        window_length_minutes=3 * 60,
        is_backup_configured=True,
        now=_NOW,
        live_cron_dir=str(staged.live_cron_dir),
        fetch_channel_file=feed,
    )

    _tick(staged, feed, _NOW + 60)

    assert staged.read_state("schedule.json") is None


def test_a_workspace_with_no_account_signed_in_arms_nothing_and_reads_git_once(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = _stage_signed_out(tmp_path_factory, monkeypatch)
    feed = _stage_a_workspace_behind_its_channel(staged)

    _tick(staged, feed, _NOW)
    _tick(staged, feed, _NOW + 60)

    assert staged.read_state("schedule.json") is None
    installed = staged.read_state("installed-version.json")
    assert installed is not None
    assert (installed["template_ref"], installed["read_at"]) == (_INSTALLED, _NOW)


def _refused_arm_lines(staged: StagedUpdateWorkspace) -> list[str]:
    return [
        line
        for line in staged.dispatcher_log_lines()
        if "did not arm the update" in line
    ]


def test_a_refused_arm_is_logged_when_the_channel_is_read_and_not_in_every_minute(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = _stage_signed_out(tmp_path_factory, monkeypatch)
    feed = _stage_a_workspace_behind_its_channel(staged)

    _tick(staged, feed, _NOW)
    _tick(staged, feed, _NOW + 60)
    _tick(staged, feed, _NOW + 120)

    lines = _refused_arm_lines(staged)
    assert len(lines) == 1
    assert lines[0].endswith(
        f"did not arm the update to {_ON_THE_CHANNEL} for the workspace itself: "
        "NEEDS_SIGN_IN (No AI account is signed in to this workspace.)"
    )

    _tick(staged, feed, _NOW + CHANNEL_READ_INTERVAL_SECONDS)

    assert len(_refused_arm_lines(staged)) == 2


def _stage_signed_out(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> StagedUpdateWorkspace:
    return stage_update_workspace(
        tmp_path_factory.mktemp("signed-out"), monkeypatch, is_signed_in=False
    )


def test_a_minute_that_arms_nothing_is_due_again_when_the_channel_is_next_read(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    feed.template_ref = _INSTALLED

    assert _tick(staged, feed, _NOW) == _NOW + CHANNEL_READ_INTERVAL_SECONDS
    # A minute between reads reads nothing, and is due at the same time.
    assert _tick(staged, feed, _NOW + 1800) == _NOW + CHANNEL_READ_INTERVAL_SECONDS
    assert feed.asked == [f"{STAGED_FEED_BASE_URL}/stable-workspace.json"]


def test_a_minute_that_arms_nothing_is_due_again_when_the_checkouts_version_is_next_read(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    feed.template_ref = _INSTALLED
    installed_read_at = _NOW - 1800
    assert read_installed_version(installed_read_at) == _INSTALLED

    due_at = _tick(staged, feed, _NOW)

    # The version read half an hour ago goes stale before the channel is read again.
    assert due_at == installed_read_at + 60 * 60
    assert due_at < _NOW + CHANNEL_READ_INTERVAL_SECONDS


def test_a_workspace_with_no_update_settings_is_due_at_no_time(
    staged: StagedUpdateWorkspace,
) -> None:
    assert _tick(staged, RecordingFeed(_ON_THE_CHANNEL), _NOW) == math.inf


def test_a_minute_held_to_a_clients_newest_version_is_due_when_that_client_stops_asking(
    staged: StagedUpdateWorkspace,
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    staged.write_state(
        "client-ceiling.json", {"ceiling": _INSTALLED, "asserted_at": _NOW}
    )

    due_at = _tick(staged, feed, _NOW + 60)

    assert staged.read_state("schedule.json") is None
    assert due_at == _NOW + CLIENT_CEILING_HOLD_SECONDS


@pytest.mark.parametrize(
    "stage",
    [
        pytest.param(lambda staged: None, id="arms-this-minute"),
        pytest.param(
            lambda staged: staged.write_state(
                "schedule.json", armed_schedule(_NOW - 60)
            ),
            id="a-schedule-stands",
        ),
        pytest.param(
            lambda staged: staged.write_state(
                "run.json", {"chat_agent_name": "update-by-hand", "started_at": 1.0}
            ),
            id="a-run-is-in-flight",
        ),
        pytest.param(
            lambda staged: staged.write_state(
                "settings.json", update_settings_document(feed_base_url="")
            ),
            id="no-feed",
        ),
    ],
)
def test_a_minute_with_work_left_for_the_next_is_due_at_once(
    staged: StagedUpdateWorkspace, stage: Callable[[StagedUpdateWorkspace], None]
) -> None:
    feed = _stage_a_workspace_behind_its_channel(staged)
    stage(staged)

    assert _tick(staged, feed, _NOW) == _NOW


def test_an_arm_that_is_refused_is_due_again_in_the_next_minute(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = _stage_signed_out(tmp_path_factory, monkeypatch)
    feed = _stage_a_workspace_behind_its_channel(staged)

    assert _tick(staged, feed, _NOW) == _NOW
    assert _tick(staged, feed, _NOW + 60) == _NOW + 60
