"""Invariants for the memory-shedding priority bands.

These guard the graceful-degradation guarantee against an accidental edit to the
band values: services must stay below agents, user-created services must sit
above every built-in service but below the agent bands, and the built-in
services must keep the documented least- to most-expendable order.
"""

from oom_priority import bands

_HOUR = 3600.0
_DAY = 24 * _HOUR


def _fresh(*, is_open: bool, is_visible: bool, recency_rank: int | None) -> int:
    """The score for a just-engaged chat: the engagement-only behaviour."""
    return bands.chat_agent_oom_score_adj(
        is_open=is_open,
        is_visible=is_visible,
        recency_rank=recency_rank,
        idle_seconds=0.0,
        is_mid_turn=False,
    )


def _aged(
    idle_seconds: float,
    *,
    is_open: bool = False,
    is_visible: bool = False,
    recency_rank: int | None = None,
    is_mid_turn: bool = False,
) -> int:
    """The score for a chat last engaged with ``idle_seconds`` ago."""
    return bands.chat_agent_oom_score_adj(
        is_open=is_open,
        is_visible=is_visible,
        recency_rank=recency_rank,
        idle_seconds=idle_seconds,
        is_mid_turn=is_mid_turn,
    )


# The built-in services in their documented order, least- to most-expendable.
# User-created services (the "user" key) are excluded -- they are asserted
# separately as sitting above every one of these.
_BUILTIN_SERVICE_ORDER = (
    "disk_ballast",
    "terminal",
    "terminal-pty",
    "system_interface",
    "agent-observer",
    "chat",
    "share-gateway",
    "github-sync",
    "host-backup",
    "backup_setup",
    "cron",
    "screen",
    "files",
    "routines",
    "getting-started",
    "onboarding-checklist",
    "style-guide",
    "system-monitor",
    "resource_sampler",
)


def test_builtin_services_are_strictly_ordered_least_to_most_expendable() -> None:
    values = [bands.SERVICE_BANDS[key] for key in _BUILTIN_SERVICE_ORDER]
    assert values == sorted(values), values
    assert len(set(values)) == len(values), "built-in service bands must be distinct"


def test_every_service_band_sits_between_protected_and_the_user_agent() -> None:
    # A service is less expendable than any agent (agents revive on the next
    # message, so they are shed first) but more expendable than the never-kill
    # infrastructure at PROTECTED.
    for key, adj in bands.SERVICE_BANDS.items():
        assert bands.PROTECTED < adj < bands.USER_AGENT, (key, adj)


def test_user_created_services_are_shed_before_every_builtin_service() -> None:
    user_band = bands.SERVICE_BANDS["user"]
    assert user_band == bands.USER_SERVICE
    for key in _BUILTIN_SERVICE_ORDER:
        assert bands.SERVICE_BANDS[key] < user_band, key


def test_the_builtin_key_set_matches_the_documented_order() -> None:
    # Catch a service added to SERVICE_BANDS without being placed in the ordering
    # above (which would leave its rank unasserted).
    assert set(bands.SERVICE_BANDS) == {
        *_BUILTIN_SERVICE_ORDER,
        "user",
        "terminal-session",
    }


def test_terminal_sessions_share_the_user_service_level() -> None:
    # A terminal tab's shell is a user's own process: shed before any built-in service and
    # after every agent, like a user-created service.
    assert bands.SERVICE_BANDS["terminal-session"] == bands.USER_SERVICE


def test_unrecognized_supervisord_program_falls_back_to_the_user_service_band() -> None:
    # The core fail-expendable guarantee: a program the policy does not know
    # (a user-created service that skipped the tagging prefix) must default to
    # the user-service band, never to a protected one.
    assert bands.supervisord_program_band("some-user-service", {}) == bands.USER_SERVICE


def test_supervisord_program_bands_preserve_the_shedding_order() -> None:
    # Program names that double as service keys resolve to their service band;
    # the OOM machinery itself stays protected; Chromium's processes stay above
    # even an agent's subprocesses.
    for key in _BUILTIN_SERVICE_ORDER:
        assert bands.supervisord_program_band(key, {}) == bands.SERVICE_BANDS[key]
    assert bands.supervisord_program_band("earlyoom", {}) == bands.PROTECTED
    assert bands.supervisord_program_band("oom-tag-backstop", {}) == bands.PROTECTED
    assert (
        bands.supervisord_program_band("publish_cgroup_meminfo", {}) == bands.PROTECTED
    )
    # The Screen's stack members and watcher resolve to the stack's band, not the service's.
    for member in (
        "screen-xorg",
        "screen-session",
        "screen-pulse",
        "screen-neko",
        "screen-watch",
    ):
        assert bands.supervisord_program_band(member, {}) == bands.SCREEN_STACK, member
    assert bands.SHARED_BROWSER > bands.AGENT_SUBPROCESS
    # The `screen` program launches Chromium but is not Chromium: it resolves to its
    # service band, never to the shared-browser band its children occupy.
    assert bands.supervisord_program_band("screen", {}) == bands.SERVICE_BANDS["screen"]


def test_primary_agent_is_pinned_to_the_never_shed_band() -> None:
    # The primary (services) agent must be at least as protected as the never-kill
    # infrastructure, and strictly below every service and agent band, so it is
    # shed dead last.
    assert bands.PRIMARY_AGENT == bands.PROTECTED
    assert bands.PRIMARY_AGENT < min(bands.SERVICE_BANDS.values())
    assert bands.PRIMARY_AGENT < bands.USER_AGENT


def test_chat_band_range_straddles_the_worker_band() -> None:
    # A fresh chat stays below WORKER_AGENT (workers are shed first) and above the
    # user-service band (a chat revives on its next message, so it is shed before a
    # service). An aged one is past every other band, Chromium's included: a shed
    # costs it one slow message, which is less than a tab, a command or a worker
    # costs.
    assert bands.USER_SERVICE < bands.CHAT_AGENT_FLOOR
    assert bands.CHAT_AGENT_FLOOR < bands.CHAT_AGENT_BASE < bands.WORKER_AGENT
    assert bands.SHARED_BROWSER < bands.CHAT_STAGES["aged"].adj


def test_chat_score_is_most_protected_when_fully_engaged() -> None:
    engaged = _fresh(is_open=True, is_visible=True, recency_rank=0)
    idle = _fresh(is_open=False, is_visible=False, recency_rank=None)
    assert engaged == bands.CHAT_AGENT_FLOOR
    assert idle == bands.CHAT_AGENT_BASE
    # A fully engaged chat is the most protected; a closed, never-messaged one the least.
    assert engaged < idle


def test_never_messaged_chat_gets_no_recency_bonus() -> None:
    # ``None`` (never messaged) must not be treated as the most-recent (rank 0):
    # an open+visible chat that was never messaged is less protected than one that
    # was just messaged.
    never = _fresh(is_open=True, is_visible=True, recency_rank=None)
    just_messaged = _fresh(is_open=True, is_visible=True, recency_rank=0)
    assert just_messaged < never


def test_chat_score_monotonic_in_each_signal() -> None:
    base = _fresh(is_open=False, is_visible=False, recency_rank=5)
    opened = _fresh(is_open=True, is_visible=False, recency_rank=5)
    visible = _fresh(is_open=True, is_visible=True, recency_rank=5)
    more_recent = _fresh(is_open=False, is_visible=False, recency_rank=2)
    never = _fresh(is_open=False, is_visible=False, recency_rank=None)
    # Each engagement signal only ever lowers (more-protects) the score.
    assert opened < base
    assert visible < opened
    assert more_recent < base
    # Any messaged rank is at least as protected as never-messaged.
    assert base <= never


def test_browser_remap_lands_inside_the_band_and_preserves_chromes_order() -> None:
    # Chrome's self-assigned gradation (browser/zygote 0, gpu/utility 200,
    # renderers 300) must map to strictly increasing values that all sit inside
    # the browser band's range -- i.e. above every agent subprocess.
    remapped = [bands.shared_browser_oom_score_adj(v) for v in (0, 200, 300)]
    assert remapped == sorted(remapped)
    assert len(set(remapped)) == len(remapped), (
        "Chrome's gradation must survive the remap"
    )
    for value in remapped:
        assert bands.SHARED_BROWSER_FLOOR <= value <= bands.SHARED_BROWSER
    assert bands.AGENT_SUBPROCESS < bands.SHARED_BROWSER_FLOOR < bands.SHARED_BROWSER


def test_renderers_land_at_the_very_top_of_the_browser_band() -> None:
    # A renderer holds most of a browser's memory and costs a single tab to shed,
    # so it must be the most expendable process the browser runs -- not merely
    # somewhere inside the band. Scaling Chrome's gradation against 0..1000
    # rather than its real 0..300 range put renderers a third of the way up,
    # leaving the top of the band to processes that had only *inherited* a high
    # value and held almost no memory.
    assert (
        bands.shared_browser_oom_score_adj(bands.CHROMIUM_SELF_ASSIGNED_MAX)
        == bands.SHARED_BROWSER
    )
    assert bands.shared_browser_oom_score_adj(0) == bands.SHARED_BROWSER_FLOOR


def test_the_screen_service_is_shed_after_the_chromium_it_launches() -> None:
    # The Screen service is a service, not a browser: it holds little memory, and
    # ranked inside the browser band it would be picked first under pressure and
    # free none of the memory that matters, so it must sit below the whole band --
    # and, like any service, below the agents and the programs on the Screen.
    service = bands.SERVICE_BANDS["screen"]
    assert service < bands.SHARED_BROWSER_FLOOR
    assert service < bands.shared_browser_oom_score_adj(0)
    assert service < bands.USER_AGENT
    assert service < bands.AGENT_SUBPROCESS


def test_the_screen_stack_is_shed_after_every_agent_and_before_the_programs_on_it() -> (
    None
):
    # The desktop an agent or the user launched goes before a worker and a chat that
    # is still fresh (a chat left for hours climbs past it), and after what runs on
    # it: an agent's subprocesses (the programs `screen run` starts and the sweep
    # raises) and Chromium above them.
    assert bands.CHAT_AGENT_BASE < bands.SCREEN_STACK
    assert bands.WORKER_AGENT < bands.SCREEN_STACK
    assert bands.SCREEN_STACK < bands.AGENT_SUBPROCESS
    assert bands.SCREEN_STACK < bands.SHARED_BROWSER_FLOOR
    assert bands.SERVICE_BANDS["screen"] < bands.SCREEN_STACK


def test_browser_remap_output_is_never_below_the_floor() -> None:
    # The Screen service's sweep only remaps values *below* the floor; the remap
    # emitting values at/above the floor is what makes repeated sweeps idempotent
    # (a remapped process is never remapped again). Out-of-range inputs clamp.
    for value in (-1000, -1, 0, 1, 299, 300, 999, 1000, 2000):
        remapped = bands.shared_browser_oom_score_adj(value)
        assert bands.SHARED_BROWSER_FLOOR <= remapped <= bands.SHARED_BROWSER, value


def test_chat_score_always_within_the_chat_band() -> None:
    for is_open in (True, False):
        for is_visible in (True, False):
            for rank in (0, 1, 3, 10, 100, None):
                for idle in (
                    None,
                    0.0,
                    1 * _HOUR,
                    6 * _HOUR,
                    24 * _HOUR,
                    3650 * 24 * _HOUR,
                ):
                    for mid_turn in (True, False):
                        adj = bands.chat_agent_oom_score_adj(
                            is_open=is_open,
                            is_visible=is_visible,
                            recency_rank=rank,
                            idle_seconds=idle,
                            is_mid_turn=mid_turn,
                        )
                        assert (
                            bands.CHAT_AGENT_FLOOR
                            <= adj
                            <= list(bands.CHAT_STAGES.values())[-1].adj
                        )
                        # However engaged, a chat is shed before a user-created
                        # service.
                        assert bands.USER_SERVICE < adj
                        # While it is fresh, it is never shed before a worker.
                        if (
                            idle is None
                            or idle <= bands.CHAT_STAGES["fresh"].idle_seconds
                        ):
                            assert adj < bands.WORKER_AGENT


def test_an_abandoned_chat_is_shed_before_a_worker() -> None:
    # A chat left long enough to count as aged is worth less than the worker a live
    # chat just spawned. It revives on its next message with its transcript intact;
    # the worker's in-flight work does not.
    assert _aged(bands.CHAT_STAGES["aged"].idle_seconds) > bands.WORKER_AGENT


def test_a_chat_left_long_enough_reaches_the_aged_band() -> None:
    # The point of the aged stage: a chat nobody has touched for that long costs
    # less to shed than a browser tab, so it goes first, and stays there.
    fresh, aged = bands.CHAT_STAGES["fresh"], bands.CHAT_STAGES["aged"]
    assert _aged(aged.idle_seconds) == aged.adj
    assert _aged(10 * aged.idle_seconds) == aged.adj
    assert aged.adj > bands.SHARED_BROWSER
    # On the way there it is past the fresh band and still climbing.
    halfway = (fresh.idle_seconds + aged.idle_seconds) / 2
    assert fresh.adj < _aged(halfway) < aged.adj


def test_staleness_crosses_the_worker_band_on_the_way_to_aged() -> None:
    # A chat with no engagement at all is unchanged while it is fresh, and worth
    # less than a worker well before it counts as aged.
    fresh, aged = bands.CHAT_STAGES["fresh"], bands.CHAT_STAGES["aged"]
    assert _aged(0.5 * fresh.idle_seconds) == bands.CHAT_AGENT_BASE
    assert _aged(fresh.idle_seconds) == bands.CHAT_AGENT_BASE
    assert _aged((fresh.idle_seconds + aged.idle_seconds) / 2) > bands.WORKER_AGENT


def test_engagement_delays_the_climb_but_never_prevents_it() -> None:
    # A visible, recently-ranked tab is still protected part of the way up -- but
    # a tab left open and untouched until the chat has aged is not protection, so
    # it ends at the top like any other abandoned chat. Age wins over presence.
    def engaged(idle_seconds: float) -> int:
        return _aged(idle_seconds, is_open=True, is_visible=True, recency_rank=0)

    fresh, aged = bands.CHAT_STAGES["fresh"], bands.CHAT_STAGES["aged"]
    a_quarter_in = fresh.idle_seconds + (aged.idle_seconds - fresh.idle_seconds) / 4
    assert engaged(a_quarter_in) < bands.WORKER_AGENT
    assert engaged(a_quarter_in) < _aged(a_quarter_in)
    assert engaged(a_quarter_in) > engaged(0.0)
    assert engaged(aged.idle_seconds) == aged.adj


def test_chat_score_rises_monotonically_with_idle_time() -> None:
    # Whatever the engagement, more idle time is never *more* protective.
    for is_open, is_visible, rank in (
        (False, False, None),
        (True, False, None),
        (True, True, 0),
    ):
        scores = [
            _aged(idle, is_open=is_open, is_visible=is_visible, recency_rank=rank)
            for idle in (0.0, 1 * _HOUR, 4 * _HOUR, 12 * _HOUR, 24 * _HOUR)
        ]
        assert scores == sorted(scores), (is_open, is_visible, rank, scores)


def test_mid_turn_chat_is_never_demoted_past_a_worker() -> None:
    # A chat mid-turn is doing work that a shed would destroy outright (unlike an
    # idle chat, whose transcript survives and resumes), so age must not move it.
    assert _aged(30 * 24 * _HOUR, is_mid_turn=True) == bands.CHAT_AGENT_BASE
    assert _aged(30 * 24 * _HOUR, is_mid_turn=True) < bands.WORKER_AGENT
    assert _aged(
        30 * 24 * _HOUR, is_open=True, is_visible=True, recency_rank=0, is_mid_turn=True
    ) == (bands.CHAT_AGENT_FLOOR)


def test_unknown_idle_time_is_treated_as_fresh() -> None:
    # No engagement evidence at all (no reported activity, no process-start marker)
    # must not read as "abandoned": a chat is demoted only on positive evidence.
    assert _aged(0.0) == bands.chat_agent_oom_score_adj(
        is_open=False,
        is_visible=False,
        recency_rank=None,
        idle_seconds=None,
        is_mid_turn=False,
    )


def test_an_idle_recurring_chat_is_shed_first_however_engaged_it_looks() -> None:
    adj = bands.chat_agent_oom_score_adj(
        is_open=True,
        is_visible=True,
        recency_rank=0,
        idle_seconds=0.0,
        is_mid_turn=False,
        is_idle_recurring=True,
    )
    assert adj == bands.IDLE_RECURRING_CHAT


def test_an_idle_recurring_chat_ties_with_an_aged_ordinary_chat() -> None:
    assert bands.IDLE_RECURRING_CHAT == list(bands.CHAT_STAGES.values())[-1].adj == 1000


def test_a_registered_apps_priority_resolves_its_program_through_the_band_table() -> (
    None
):
    # The manifest's ``priority`` is the band name; the program name itself
    # need not be a key. A row that says ``user`` (every scaffolded app) or
    # names a band that does not exist lands at USER_SERVICE.
    registry = {
        "news-dashboard": "files",
        "my-tool": "user",
        "odd": "no-such-band",
        "screen": "system_interface",
    }
    assert (
        bands.supervisord_program_band("news-dashboard", registry)
        == bands.SERVICE_BANDS["files"]
    )
    assert bands.supervisord_program_band("my-tool", registry) == bands.USER_SERVICE
    assert bands.supervisord_program_band("odd", registry) == bands.USER_SERVICE
    # A row wins over the by-name table for the same program.
    assert (
        bands.supervisord_program_band("screen", registry)
        == bands.SERVICE_BANDS["system_interface"]
    )


def test_a_program_without_a_registry_row_keeps_its_by_name_band() -> None:
    # The services that never register (share-gateway, cron, ...) and the
    # non-service programs resolve by name.
    registry = {"files": "files"}
    assert (
        bands.supervisord_program_band("share-gateway", registry)
        == bands.SERVICE_BANDS["share-gateway"]
    )
    assert bands.supervisord_program_band("env-converge", registry) == bands.PROTECTED
    assert (
        bands.supervisord_program_band("something-else", registry) == bands.USER_SERVICE
    )


def test_the_chat_app_sits_between_the_shell_and_the_sharing_stack() -> None:
    assert (
        bands.SERVICE_BANDS["system_interface"]
        < bands.SERVICE_BANDS["chat"]
        < bands.SERVICE_BANDS["share-gateway"]
    )


def test_chat_stages_are_declared_in_the_order_a_chat_reaches_them() -> None:
    # The stages are read in order: each later one takes longer to reach and is
    # more expendable.
    stages = list(bands.CHAT_STAGES.values())
    assert stages == sorted(stages, key=lambda stage: stage.idle_seconds)
    assert stages == sorted(stages, key=lambda stage: stage.adj)


def test_a_table_of_one_stage_keeps_a_chat_there() -> None:
    # Removing a stage is an edit the table invites; with only the first left, a
    # chat never ages.
    only_fresh = {"fresh": bands.CHAT_STAGES["fresh"]}
    assert (
        bands.chat_agent_oom_score_adj(
            is_open=False,
            is_visible=False,
            recency_rank=None,
            idle_seconds=3650 * _DAY,
            is_mid_turn=False,
            stages=only_fresh,
        )
        == bands.CHAT_AGENT_BASE
    )


def test_every_chromium_below_the_browser_band_is_raised_into_it_and_nothing_else_is() -> (
    None
):
    # A worker's test browser writes Chromium's own gradation (renderer 300, browser 0), which would leave
    # it more protected than an idle chat (560 and up); a process already in the band, or no Chromium at all,
    # is left as it is.
    adj = {10: 300, 11: 0, 12: bands.SHARED_BROWSER, 13: 300}
    written: dict[int, int] = {}

    def write(pid: int, value: int) -> bool:
        written[pid] = value
        return True

    raised = bands.raise_chromium_into_browser_band(
        {10: "tilion", 11: "chrome", 12: "tilion", 13: "node", 14: "tilion"},
        read_adj=adj.get,
        write_adj=write,
    )

    assert raised == [10, 11]
    assert written == {
        10: bands.SHARED_BROWSER,
        11: bands.SHARED_BROWSER_FLOOR,
    }
    assert all(value > bands.CHAT_AGENT_BASE for value in written.values())
