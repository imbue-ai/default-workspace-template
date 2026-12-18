"""Memory-shedding priority bands and the helper that writes them.

Each process is assigned to one band by writing its ``oom_score_adj`` once at
startup. The workspace runs the imbue-ai fork of earlyoom, which picks its
victim by the kernel's badness computed from each process's ``oom_score_adj``
and memory -- ``VmRSS + VmSwap + VmPTE + oom_score_adj * (MemTotal + SwapTotal)
/ 1000``, with the smaps Anonymous total in place of VmRSS under gVisor --
rather than reading ``/proc/<pid>/oom_score``, which gVisor serves as 0 for
every process. So a higher band makes a process more likely to be shed
first, under gVisor and runc alike: one band point is worth MemTotal/1000 of
memory.

Bands are positive-only. A negative ``oom_score_adj`` (true "never kill") would
require ``CAP_SYS_RESOURCE``, which the container's default capability set does
not grant; positive values still establish the relative ordering. The never-kill
infrastructure (sshd, supervisord, earlyoom itself and its log timestamper
earlyoom-stamp, tini, and tmux) keeps the inherited default of 0 -- nothing
needs to tag it -- and is additionally shielded by earlyoom ``--avoid``. The
supervisord services (the UI, the tunnel, the terminal, the backups, ...) are
tagged into the low ``SERVICE_BANDS`` range so they stay well below the agent
bands while remaining strictly ordered among themselves.

Raising a process's own (or a descendant's) ``oom_score_adj`` is unprivileged,
so the tagging hooks need no special capability.

The policy is laid out as its types, then the tables that fill them in, then
the functions that read the tables. Who is shed first changes by editing a
table.

This module is stdlib-only (see ``paths``): it is imported by the agent-tagging
and subprocess-tagging Claude hooks, which run under a plain ``python3``.
"""

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

_HOUR: Final[float] = 3600.0


class ChatStage(NamedTuple):
    """One stage of a chat nobody is engaging with."""

    # How long the chat has gone unengaged when it has fully reached the stage.
    idle_seconds: float
    # The ``oom_score_adj`` it carries there with no engagement to lower it.
    adj: int
    # How much of its engagement bonus still counts there: 1.0 all of it, 0.0 none.
    freshness: float


class ChatEngagement(NamedTuple):
    """What engagement takes off a chat's ``oom_score_adj``, and where that stops."""

    open_bonus: int
    visible_bonus: int
    recency_max_bonus: int
    recency_step: int
    # The most protected a chat gets, however engaged.
    floor: int


class BrowserBand(NamedTuple):
    """The range Chromium's processes are remapped into, and the top of the
    gradation they assign themselves."""

    floor: int
    ceiling: int
    chromium_self_assigned_max: int


# oom_score_adj value per band, most protected first. Tunable. Spaced so the
# ordering is unambiguous and there is room to interpose a band later.
PROTECTED: Final[int] = 0
# The workspace's primary (services) agent. Pinned to the same never-shed band as
# the infrastructure (``PROTECTED``): shedding it would tear down the workspace's
# supervised services and make it report a broken state, so it must outlive every
# other agent and service. Positive-only bands cannot express a true "never kill"
# (that needs ``CAP_SYS_RESOURCE``, which the container lacks), so this is the
# strongest available protection -- shed dead last, tied with sshd/supervisord.
PRIMARY_AGENT: Final[int] = PROTECTED
# A boundary marker, no longer assigned at launch: it equals ``CHAT_AGENT_FLOOR``
# (a maximally-engaged chat is as protected as a "user agent") and is the ceiling
# the service bands sit below. Every user-facing agent is a chat; there is no
# distinct plain-user-agent actor to tag with it.
USER_AGENT: Final[int] = 300
WORKER_AGENT: Final[int] = 600
AGENT_SUBPROCESS: Final[int] = 900
# The Screen's stack (Xorg, XFCE, PulseAudio, neko and the watcher that ends them
# together): the desktop an agent or the user launched, so it is shed before a
# worker or a chat that is still fresh (a chat left for hours climbs past it),
# and after the programs on it (an agent's subprocesses, and Chromium above
# them), since ending the X server takes every program on the Screen with it
# while ending one program may free enough. The Screen service that starts the
# stack is an ordinary service (``SERVICE_BANDS["screen"]``): it holds little
# memory and brings the stack back with Chromium's tabs.
SCREEN_STACK: Final[int] = 850
# The stack's programs: the ``screen-stack`` group in system/supervisord.conf.d/screen.conf, which the Screen
# service starts.
SCREEN_STACK_PROGRAMS: Final[tuple[str, ...]] = (
    "screen-xorg",
    "screen-session",
    "screen-pulse",
    "screen-neko",
)

# The chat's dynamic band, as the stages of a chat nobody is engaging with.
# Every knob of the chat policy lives in this table and the next. A chat
# launches at the first stage's band and is re-tagged at runtime from live
# activity (see the chat app's ``ChatOomPrioritizer``): idle time carries it
# from one stage to the next, moving linearly between two neighbours in both its
# band and its freshness, and engagement holds it below that band by as much as
# its freshness allows (see ``CHAT_ENGAGEMENT``). Reshape the schedule by
# editing, adding, or removing a stage here -- nothing else encodes it.
#
# The range deliberately runs from below ``WORKER_AGENT`` to above everything
# else. A chat the user has left alone is worth less than the worker their
# current chat just spawned: the chat revives on its next message with its
# transcript intact (only the next message pays a cold start, and history stays
# readable while it is down), whereas shedding a running worker destroys
# in-flight work. The aged stage sits above ``BROWSER`` by the same argument
# taken further: a shed renderer takes the page someone was on, and a shed
# subprocess takes work an agent in use is waiting for.
#
# Starting at the fresh stage rather than the floor means a chat that is never
# re-tagged at all stays middling-expendable rather than pinned to the protected
# floor; only a positive staleness signal pushes one past the worker band.
CHAT_STAGES: Final[dict[str, ChatStage]] = {
    # Idle but fresh; also the chat launch band.
    "fresh": ChatStage(idle_seconds=1 * _HOUR, adj=560, freshness=1.0),
    # Abandoned for the length of a working day: shed before everything else,
    # whatever its engagement. The highest ``oom_score_adj`` the kernel accepts.
    "aged": ChatStage(idle_seconds=8 * _HOUR, adj=1000, freshness=0.0),
}

# A recurring chat while it is idle. The workspace's own programs start a
# recurring chat, never a user directly, so an open or visible window or a recent
# message is no sign that anyone is waiting on it: while it is idle it is shed
# first, earning no protection from any of them, and ties with an ordinary chat
# that has aged.
IDLE_RECURRING_CHAT: Final[int] = 1000

# How much each engagement signal protects a *fresh* chat, subtracted from the
# band idle time has carried it to. The recency bonus starts at its max for the
# most recently messaged chat and decays by one step per rank.
CHAT_ENGAGEMENT: Final[ChatEngagement] = ChatEngagement(
    open_bonus=80,
    visible_bonus=80,
    recency_max_bonus=120,
    recency_step=15,
    floor=300,
)

# Supervisord service bands, keyed by the service key passed to
# ``system/services/oom_priority/bin/oom_tag_service.py`` and by the ``priority``
# an app's manifest (``system/apps/<package>/app.toml``) declares. Every value
# sits strictly between PROTECTED (0) and USER_AGENT (300), so a service is
# *less* expendable than any agent (an agent's work revives on the next
# message, so it is shed first) but still steerable relative to the other
# services.
#
# The services are ordered from least- to most-expendable by how much losing one
# hurts: the terminal, the authority path into the workspace, comes first,
# then the UI and the chat app, then the sharing stack,
# then the runtime-state sync (github-sync, opt-in), the host backup and the
# backups' own setup, then the notification outbox, then the job scheduler, then the Screen service (the stack
# it starts sits far above, at SCREEN_STACK), then the Files app, then the two
# single-page apps (Getting Started, then System Monitor), and last the System
# Monitor's resource sampler.
# ``user`` is the single band every *user-created* service shares;
# it sits above every built-in service so a user's own service is shed before any
# built-in one, while staying below USER_AGENT.
#
# Every built-in service must appear here. A service whose command passes its own
# name to ``oom_tag_service.py`` but is missing from this map silently falls back
# to ``USER_SERVICE`` (200) -- which is *above every built-in*, so it would be shed
# before all of them. That is the opposite of what a built-in wants, and the only
# signal is a warning on the service's stderr.
#
# sshd and the other never-kill infrastructure (supervisord, earlyoom,
# earlyoom-stamp, tini, tmux) are deliberately absent: they keep the inherited
# PROTECTED default (0) and are additionally shielded by earlyoom ``--avoid``.
#
# This is a best-effort steer, not a hard guarantee. earlyoom picks the highest
# badness, which adds each process's live memory usage on top of its
# ``oom_score_adj`` (one band point is worth MemTotal/1000 of memory), so a
# large enough memory gap between two services can still reorder adjacent
# bands. The order only decides which service goes when
# earlyoom is forced to shed inside the protected pool -- i.e. once everything
# more expendable (browsers, agent subprocesses, agents, user services) is gone.
USER_SERVICE: Final[int] = 200
SERVICE_BANDS: Final[dict[str, int]] = {
    # The disk ballast: a loop that deletes a reserved file when the disk fills. It holds almost
    # no memory and is what gives the chats room on a full disk, so it is the last service shed.
    "disk_ballast": 5,
    "terminal": 10,
    # ttyd, on its own origin, framed by the terminal app's wrapper page: a shed pty drops
    # every terminal pane's connection (the tmux sessions survive), so it sits right beside
    # the app that frames it.
    "terminal-pty": 12,
    "system_interface": 20,
    # The inbox app: every notification the workspace sends goes through it, and a shed one
    # refuses them until supervisord brings it back. It is small, so it sits just past the shell.
    "inbox": 21,
    # The agent observer ('mngr observe', the writer of the lifecycle event file
    # every chat instance follows): just below the chat, because shedding it
    # blinds every chat's agent view at once until supervisord brings it back
    # while freeing almost nothing (it is a small Python process), whereas a shed
    # chat app comes back to a stream the observer kept writing.
    "agent-observer": 24,
    # The chat app (the agent harness UI): just above the observer it follows,
    # itself just above the shell the chat is embedded in, and below every other
    # service, since a shed chat app costs every open chat its page until it
    # restarts.
    "chat": 25,
    # The sharing stack (gateway + caddy + frpc children inherit its band): a
    # shed share tunnel drops live viewers, so it sits just above the UI.
    "share-gateway": 35,
    # Opt-in runtime/ sync (added by the github-sync skill).
    "github-sync": 40,
    "host-backup": 50,
    # The workspace's own setup of its backups: a small process that is idle but
    # for a setup and an hourly check. A shed loses nothing: what it was asked is
    # on disk, and it takes it up when it comes back.
    "backup_setup": 52,
    # The notification outbox: a small process holding the notifications the owner's
    # inbox has yet to take. A shed loses nothing: the outbox is on disk, senders write
    # to its drop box while it is down, and it delivers both when it comes back.
    "notification_outbox": 53,
    # The cron daemon behind the workspace's scheduled jobs. A shed defers those
    # jobs rather than losing them -- the every-minute checkers fire at the due
    # hour when the container is up, or the first minute it is back up after a
    # missed window -- so it sits below the services whose loss is felt at once.
    # Unlike its neighbours it is not launched through the tagging wrapper (its
    # command is the stock ``/usr/sbin/cron`` binary, not a workspace entry
    # point), so this band reaches it via the backstop listener instead.
    "cron": 55,
    # The Screen service: the lease, the fleet and the CDP proxy of the workspace's
    # one streamed desktop, which launches the browser's Chromium. Its stack (Xorg,
    # XFCE, PulseAudio, neko) is not here: it sits at SCREEN_STACK, shed before any
    # agent (docs/system/specs/screen/spec.md section 9.4). The service itself holds
    # little memory, brings the stack back with Chromium's tabs, and must stay well
    # below SHARED_BROWSER, where the Chromium processes it launched live: ranked
    # above them it would be picked first every time and free nothing.
    "screen": 72,
    # The Files app: a small Flask server over the workspace's files. It
    # holds little memory and supervisord restarts it if shed.
    "files": 75,
    # The Routines app: a small Flask page over the routines library's state. It stores nothing
    # of its own, so a shed costs one reload.
    "routines": 78,
    # The Getting Started page: one static page and a cached catalog. A shed costs
    # one reload of a window that shows nothing of the user's.
    "getting-started": 80,
    # The Onboarding checklist page: one small page over the onboarding markers,
    # which stores nothing, so a shed costs one reload.
    "onboarding-checklist": 82,
    # The Style Guide page: one static page cataloguing the design system, which
    # stores nothing, so a shed costs one reload; shed right before System Monitor
    # and its sampler.
    "style-guide": 84,
    # The System Monitor page: one polling page that writes nothing to disk, so a
    # shed costs a reload. The most expendable built-in service of all, with the
    # sampler that feeds its graphs just below it: a shed sampler costs a gap in
    # the graphs until supervisord brings it back, and it holds almost no memory.
    "system-monitor": 85,
    "resource_sampler": 86,
    "user": USER_SERVICE,
    # The shell of a workspace terminal window (and everything run in it), tagged by the
    # terminal app's session command. Not a supervisord program: the pane is a child of the
    # tmux server, which sits at the protected default, so without this tag a runaway build
    # in a terminal would outlive every service. It shares the user-service level: a user's
    # interactive shell is worth as much as a user's own service, and both are shed before
    # any built-in service but after every agent.
    "terminal-session": USER_SERVICE,
}

# The shared-browser band: one above AGENT_SUBPROCESS, so a browser always
# outranks even an agent's build/test subprocess, and short of the top of the
# scale, which is left to a chat that has aged (see ``CHAT_STAGES``).
#
# Only the processes that actually hold a browser's memory belong here. Nothing
# is tagged into this band at spawn: Chromium's processes arrive by self-writing
# a value that the Screen service's band sweep remaps (see
# ``shared_browser_oom_score_adj``). The service that launches them is tagged
# as a service instead (``SERVICE_BANDS["screen"]``) -- shedding it frees none of
# Chromium's memory, so it must not outrank the renderers it manages.
#
# Chromium deliberately overwrites any inherited ``oom_score_adj`` once per
# process at startup with its own internal gradation (browser/zygote 0,
# gpu/utility 200, renderers 300 -- see ``AdjustLinuxOOMScore`` in chromium's
# chrome_main_delegate.cc), which without correction would leave the
# memory-heavy renderers *more* protected than the agents whose work they serve.
# The kernel offers no way to forbid that lowering without ``CAP_SYS_RESOURCE``,
# so the Screen service instead sweeps the process trees of the Chromium it
# launched and of its session and remaps every self-lowered value into the band
# via ``shared_browser_oom_score_adj``: the whole browser tree stays above
# AGENT_SUBPROCESS, while Chromium's relative ordering (which is worth keeping --
# shedding one renderer kills one tab, not the whole browser) decides where in the
# band each process lands. Chromium only writes each value once, so a remapped
# value sticks.
BROWSER: Final[BrowserBand] = BrowserBand(
    floor=910,
    # Below the aged chat stage, so that of a chat and a tab holding the same
    # memory the chat is shed first.
    ceiling=960,
    # What Chromium self-assigns to a renderer, the most expendable thing it
    # runs -- a value Chromium writes, never one this workspace assigns.
    chromium_self_assigned_max=300,
)

# Expected band per supervisord program whose *program name* is not a
# SERVICE_BANDS key, for the backstop listener (system/services/oom_priority/bin/oom_tag_backstop.py).
# The OOM machinery itself (earlyoom, the listener) must stay PROTECTED -- it is
# what keeps every other band meaningful. The one-shot programs stay PROTECTED
# too: they run with ``autorestart=false``, so shedding one mid-run leaves its
# work half-done with nothing to finish it, and none is holding the memory that
# shedding it would free -- env-converge's cost is a half-provisioned rootfs.
_NON_SERVICE_PROGRAM_BANDS: Final[dict[str, int]] = {
    "earlyoom": PROTECTED,
    "oom-tag-backstop": PROTECTED,
    # Feeds earlyoom the container's cgroup headroom under runc; without it
    # earlyoom cannot see the workspace's cap at all.
    "publish_cgroup_meminfo": PROTECTED,
    "env-converge": PROTECTED,
    # The Screen's stack and its watcher: the group ends together, so every member
    # shares the one band, and it is the stack's own rather than the Screen service's
    # (see SCREEN_STACK). Each program passes its own name to the tagging wrapper.
    **{program: SCREEN_STACK for program in SCREEN_STACK_PROGRAMS},
    "screen-watch": SCREEN_STACK,
}

# The tables' values under the names the rest of the workspace reads them by.
CHAT_AGENT_BASE: Final[int] = CHAT_STAGES["fresh"].adj
CHAT_AGENT_FLOOR: Final[int] = CHAT_ENGAGEMENT.floor
SHARED_BROWSER_FLOOR: Final[int] = BROWSER.floor
SHARED_BROWSER: Final[int] = BROWSER.ceiling
CHROMIUM_SELF_ASSIGNED_MAX: Final[int] = BROWSER.chromium_self_assigned_max


def _interpolate(x: float, points: tuple[tuple[float, float], ...]) -> float:
    """Piecewise-linear lookup of ``x`` over ascending ``(x, y)`` points.

    Flat outside the outermost points: below the first, the first ``y``; above
    the last, the last ``y``.
    """
    if x <= points[0][0]:
        return points[0][1]
    for (left_x, left_y), (right_x, right_y) in zip(points, points[1:]):
        if x <= right_x:
            span = right_x - left_x
            if span <= 0:
                return right_y
            return left_y + (right_y - left_y) * (x - left_x) / span
    return points[-1][1]


def _aging_idle_seconds(idle_seconds: float | None, is_mid_turn: bool) -> float:
    """The idle time a chat ages by.

    Zero for a chat that is mid-turn: it is running work right now, and unlike
    an idle chat's revival that work is not recoverable, so age must not demote
    it however long ago it was last messaged. Zero too for unknown idle time
    (no engagement evidence at all) -- a chat is demoted only on positive
    evidence that it has been abandoned.
    """
    if is_mid_turn or idle_seconds is None:
        return 0.0
    return idle_seconds


def _stages_around(
    stages: Sequence[ChatStage], idle_seconds: float
) -> tuple[ChatStage, ChatStage]:
    """The two neighbouring stages a chat idle for ``idle_seconds`` sits between.

    The first two before it has reached any, the last two once it has passed
    them all, and a lone stage twice.
    """
    neighbours = list(zip(stages, stages[1:])) or [(stages[0], stages[0])]
    for earlier, later in neighbours:
        if idle_seconds <= later.idle_seconds:
            return earlier, later
    return neighbours[-1]


def chat_agent_oom_score_adj(
    *,
    is_open: bool,
    is_visible: bool,
    recency_rank: int | None,
    idle_seconds: float | None,
    is_mid_turn: bool,
    is_idle_recurring: bool = False,
    stages: Mapping[str, ChatStage] = CHAT_STAGES,
) -> int:
    """Map a chat agent's live activity to its ``oom_score_adj``.

    Lower is more protected. Two forces move a chat within its band, starting
    from the first of ``stages``. Engagement pulls it down:

    - ``is_open``: the chat has an open window in the workspace UI.
    - ``is_visible``: the chat's window is currently visible (implies open).
    - ``recency_rank``: this chat's position when the chats that have been
      messaged are sorted by last-message time, newest first (0 = most recently
      messaged). The bonus decays with rank, so more-recently-messaged chats are
      more protected than their peers. ``None`` means the chat has not been
      messaged (this session) and so gets no recency bonus -- a never-messaged
      chat must not be treated as if it were the most recent.

    Staleness pushes it up: ``idle_seconds`` (time since the chat was last
    engaged with by any route) carries it from each stage toward the next,
    which lifts the score and scales the engagement bonuses down by the same
    measure. So engagement only ever *delays* the climb -- an abandoned chat
    ends up at the last stage's band even with a visible tab, since a shed
    costs it nothing but a slow next message. ``is_mid_turn`` suspends the climb
    entirely (see ``_aging_idle_seconds``).

    The result is clamped between ``CHAT_ENGAGEMENT.floor`` and the last stage's
    band.

    An idle recurring chat (``is_idle_recurring``) scores ``IDLE_RECURRING_CHAT``
    whatever the other signals say; any other chat is scored as above.
    """
    if is_idle_recurring:
        return IDLE_RECURRING_CHAT
    engagement_bonus = 0
    if is_open:
        engagement_bonus += CHAT_ENGAGEMENT.open_bonus
    if is_visible:
        engagement_bonus += CHAT_ENGAGEMENT.visible_bonus
    if recency_rank is not None:
        engagement_bonus += max(
            0,
            CHAT_ENGAGEMENT.recency_max_bonus
            - CHAT_ENGAGEMENT.recency_step * max(0, recency_rank),
        )
    ordered = tuple(stages.values())
    aging_seconds = _aging_idle_seconds(idle_seconds, is_mid_turn)
    earlier, later = _stages_around(ordered, aging_seconds)
    # How much of the earlier stage is left: 1.0 at it, 0.0 at the later one.
    remaining = _interpolate(
        aging_seconds, ((earlier.idle_seconds, 1.0), (later.idle_seconds, 0.0))
    )
    freshness = later.freshness + remaining * (earlier.freshness - later.freshness)
    adj = round(
        earlier.adj
        + (1.0 - remaining) * (later.adj - earlier.adj)
        - freshness * engagement_bonus
    )
    return max(CHAT_ENGAGEMENT.floor, min(ordered[-1].adj, adj))


def shared_browser_oom_score_adj(self_assigned: int) -> int:
    """Map a value Chromium assigned within its own gradation into the browser
    band's range ``[SHARED_BROWSER_FLOOR, SHARED_BROWSER]``.

    Order-preserving (a more-expendable Chromium process stays more expendable)
    and clamped, so any input lands inside the band range -- in particular at or
    above the floor, which is what makes the Screen service's sweep idempotent
    (it only remaps values *below* the floor).

    The input range is Chromium's own gradation, ``0..CHROMIUM_SELF_ASSIGNED_MAX``,
    rather than the full 0..1000 an ``oom_score_adj`` could span. Scaling against
    1000 would squeeze every Chromium process into the bottom third of the band,
    leaving the top of the band to whatever merely
    *inherited* a high value -- which is never a renderer, because a renderer
    always self-writes. Renderers hold nearly all of a browser's memory and cost
    only one tab to shed, so they belong at the ceiling. Anything Chromium marks
    as even more expendable than a renderer clamps there too.
    """
    clamped = max(0, min(CHROMIUM_SELF_ASSIGNED_MAX, self_assigned))
    span = SHARED_BROWSER - SHARED_BROWSER_FLOOR
    return SHARED_BROWSER_FLOOR + round(clamped * span / CHROMIUM_SELF_ASSIGNED_MAX)


def tag_key_band(service_key: str) -> int | None:
    """The band the tagging wrapper gives a program that names ``service_key``: a service's own key, or the
    program name of a built-in outside the service bands; None for a key neither table knows."""
    if service_key in SERVICE_BANDS:
        return SERVICE_BANDS[service_key]
    return _NON_SERVICE_PROGRAM_BANDS.get(service_key)


def supervisord_program_band(
    program_name: str, priority_by_program: Mapping[str, str]
) -> int:
    """The band a supervisord program is expected to occupy.

    ``priority_by_program`` is the app registry's view (``app_registry``): the
    ``priority`` band name each registered app's manifest declares, keyed by the
    supervisord program that runs it. A program with a row resolves through that
    name (``user``, or a band name that does not exist, is the user-service
    band). A program without one falls back to the tables: a built-in service's
    program name doubles as its SERVICE_BANDS key, and the handful of programs
    outside that map have explicit expected bands above. Anything else is a
    user-created service and lands at ``USER_SERVICE``: an unknown process must
    default to being expendable, never to the protected default it would
    otherwise inherit.
    """
    priority = priority_by_program.get(program_name)
    if priority is not None:
        return SERVICE_BANDS.get(priority, USER_SERVICE)
    if program_name in SERVICE_BANDS:
        return SERVICE_BANDS[program_name]
    return _NON_SERVICE_PROGRAM_BANDS.get(program_name, USER_SERVICE)


_PROC_DIR: Final[Path] = Path("/proc")


def _oom_score_adj_path(pid: int) -> Path:
    return _PROC_DIR / str(pid) / "oom_score_adj"


def read_oom_score_adj(pid: int) -> int | None:
    """Read ``pid``'s current ``oom_score_adj``, or None when it is unreadable
    (the process exited, or the host has no ``/proc`` -- e.g. macOS)."""
    try:
        return int(_oom_score_adj_path(pid).read_text().strip())
    except (OSError, ValueError):
        return None


def set_oom_score_adj(pid: int, adj: int) -> bool:
    """Write ``pid``'s ``oom_score_adj`` to ``adj``. Returns whether it stuck.

    A failure (the process exited, or the value is rejected) is reported via the
    return value rather than raised: callers are best-effort hooks that must not
    break the thing they are tagging.
    """
    try:
        _oom_score_adj_path(pid).write_text(f"{adj}\n")
    except OSError:
        return False
    return True


# The names (``/proc/<pid>/comm``) Chromium's processes run under, a Fortress build's (``tilion``) included.
CHROMIUM_EXECUTABLE_NAMES: Final[frozenset[str]] = frozenset(
    {"chrome", "chromium", "chromium-browser", "tilion"}
)


def raise_chromium_into_browser_band(
    names_by_pid: Mapping[int, str],
    read_adj: Callable[[int], int | None] = read_oom_score_adj,
    write_adj: Callable[[int, int], bool] = set_oom_score_adj,
) -> list[int]:
    """Remap every Chromium process below the browser band's floor into the band, whoever launched it, and
    return the pids raised. Chromium writes its own gradation over whatever it inherited, so a browser an
    agent or a test launches would otherwise sit more protected than the chats around it. Raise-only, so
    repeating it writes nothing more."""
    raised: list[int] = []
    for pid, name in names_by_pid.items():
        if name not in CHROMIUM_EXECUTABLE_NAMES:
            continue
        current = read_adj(pid)
        if current is None or current >= SHARED_BROWSER_FLOOR:
            continue
        if write_adj(pid, shared_browser_oom_score_adj(current)):
            raised.append(pid)
    return raised


def oom_tag_shell_prefix(adj: int) -> str:
    """A shell statement that bands the running shell into ``adj``, for prefixing.

    For the callers that cannot write ``/proc`` themselves because the process
    they are banding does not exist yet: they hand a shell this statement plus
    their own command, and everything the shell then spawns (or ``exec``s)
    inherits the band.

    The write is gated on ``test -w`` so that on a host without a writable
    ``/proc/self/oom_score_adj`` (e.g. macOS, which has no ``/proc``) the prefix
    is a clean no-op that emits nothing -- a bare ``> /proc/...`` redirect would
    otherwise leak a shell "no such file or directory" error past ``2>/dev/null``.
    It ends with ``;`` rather than ``&&`` so what follows runs whether or not the
    tag applied.
    """
    return f"test -w /proc/self/oom_score_adj && echo {adj} > /proc/self/oom_score_adj 2>/dev/null; "
