"""Tests for the workspace memory command, against a fake ``/proc`` and fake chat-app, Screen-service and shell
answers (all injected through ``Sources``)."""

import json
import os
import re
import subprocess
import sys
import urllib.error
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import workspace_memory
from oom_priority import owners
from oom_priority.meminfo import HOST_MEMINFO_MAX_AGE_SECONDS
from oom_priority.stopping import (
    CleanupAction,
    CleanupOutcome,
    StopKind,
    StopNeedsForceError,
    StopRefusedError,
)
from oom_priority.testing import (
    FAKE_BOOT_ID,
    chat_app_agent,
    fake_owner_routes,
    screen_state,
    write_fake_process,
)

_SCRIPT = Path(__file__).parent / "workspace_memory.py"

_NOW = datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc)
_CHAT_URL = "http://chat.test"
_SCREEN_URL = "http://screen.test"
_SHELL_URL = "http://shell.test"
_AGENTS_URL = f"{_CHAT_URL}{owners.AGENTS_ROUTE}"
_SCREEN_STATE_URL = f"{_SCREEN_URL}{owners.SCREEN_STATE_ROUTE}"
_PROFILE_ROOT = "/home/user/.mngr/browser-profiles"
_IN_USE_AGENT = "mid-turn or waiting on a background task"


def _fake_process(
    proc_dir: Path,
    pid: int,
    anonymous_kib: int,
    ppid: int = 1,
    argv: Sequence[str] = ("python3",),
    oom_score_adj: int = 0,
    comm: str | None = None,
) -> None:
    """One process in the fake ``/proc``, started at tick ``pid`` by ``ppid``: its ``smaps`` (two
    mappings whose anonymous memory sums to ``anonymous_kib``), its status (a VmRSS three times
    that, as gVisor inflates it, and no RssAnon, as under gVisor), its band, its argv, and its
    name (the command's, unless ``comm`` gives the one the process set for itself)."""
    comm = comm or Path(argv[0]).name
    write_fake_process(proc_dir, pid, start_ticks=pid, comm=comm)
    entry = proc_dir / str(pid)
    (entry / "status").write_text(
        f"Name:\t{comm}\nTgid:\t{pid}\nPPid:\t{ppid}\nVmRSS:\t   {anonymous_kib * 3} kB\n"
        "VmPTE:\t   4 kB\nVmSwap:\t   0 kB\n"
    )
    first = anonymous_kib // 2
    (entry / "smaps").write_text(
        f"00400000-00500000 r-xp 00000000 00:00 0\nRss:   {anonymous_kib} kB\nAnonymous:   {first} kB\n"
        f"00600000-00700000 rw-p 00000000 00:00 0\nRss:   {anonymous_kib} kB\n"
        f"Anonymous:   {anonymous_kib - first} kB\n"
    )
    (entry / "cmdline").write_bytes("\0".join(argv).encode() + b"\0")
    (entry / "comm").write_text(f"{comm}\n")
    (entry / "oom_score_adj").write_text(f"{oom_score_adj}\n")


def _cells(text: str) -> list[list[str]]:
    """Each line of a printed table as its cells, which two or more spaces separate."""
    return [re.split(r" {2,}", line.strip()) for line in text.splitlines()]


def _write_meminfo(proc_dir: Path, fields: Mapping[str, int]) -> None:
    proc_dir.mkdir(parents=True, exist_ok=True)
    (proc_dir / "meminfo").write_text(
        "".join(f"{key}:{value:>12} kB\n" for key, value in fields.items())
    )


def _register_pid(runtime_dir: Path, pid: int, agent_id: str) -> None:
    """Register ``pid`` for ``agent_id`` as started at tick ``pid`` in this boot, matching ``_fake_process``."""
    directory = runtime_dir / "agent_pids"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{pid}.json").write_text(
        json.dumps(
            {
                "agent_name": "x",
                "is_worker": False,
                "agent_id": agent_id,
                "start_ticks": pid,
                "boot_id": FAKE_BOOT_ID,
            }
        )
    )


def _engaged(ago: timedelta) -> float:
    return (_NOW - ago).timestamp()


def _listing(*agents: Mapping[str, Any]) -> dict[str, object]:
    return {"agents": list(agents)}


class _FakeHttp:
    """Answers each URL with a JSON payload, or raises the exception given for it.

    A URL with no answer behaves as one nothing listens on, which is what a test that does not care
    about that service is saying.
    """

    def __init__(self, answers: Mapping[str, object]) -> None:
        self.answers = answers

    def __call__(self, url: str, timeout_seconds: float) -> object:
        answer = self.answers.get(
            url, urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        )
        if isinstance(answer, Exception):
            raise answer
        return answer


def _http(answers: Mapping[str, object]) -> _FakeHttp:
    """The answers given, over a chat app that lists no agents and a Screen nobody drives."""
    return _FakeHttp(
        {_AGENTS_URL: _listing(), _SCREEN_STATE_URL: screen_state(), **answers}
    )


def _fleet(*browsers: Mapping[str, object]) -> dict[str, object]:
    return {
        "browsers": list(browsers),
        "can_create": True,
        "browser_count": len(browsers),
        "browser_max": 1,
    }


def _browser(
    name: str, lifecycle: str, tabs: Sequence[tuple[str, bool]] = ()
) -> dict[str, object]:
    return {
        "id": name,
        "lifecycle": lifecycle,
        "controller": "nobody",
        "owner_agent_id": None,
        "owner_name": None,
        "human_pinned": False,
        "waiting": [],
        "crashed": False,
        "tabs": [
            {"index": i, "title": "", "url": url, "active": active}
            for i, (url, active) in enumerate(tabs)
        ],
    }


def _browser_process(
    proc: Path, pid: int, name: str, anonymous_kib: int, ppid: int = 1
) -> None:
    _fake_process(
        proc,
        pid,
        anonymous_kib,
        ppid=ppid,
        argv=(
            "tilion",
            f"--user-data-dir={_PROFILE_ROOT}/browser-use-user-data-dir-{name}",
        ),
    )


def _app(
    name: str,
    program: str = "",
    critical: bool = False,
    internal: bool = False,
    stop_when_no_windows: bool = False,
    display_name: str = "",
) -> dict[str, object]:
    """One app as the shell's inventory document carries it (``workspace_layout.answers.InventoryApp``)."""
    return {
        "name": name,
        "display_name": display_name or name,
        "program": program,
        "critical": critical,
        "internal": internal,
        "stop_when_no_windows": stop_when_no_windows,
        "is_running": True,
    }


def _inventory(
    *windows: Mapping[str, object], apps: Sequence[Mapping[str, object]] = ()
) -> dict[str, object]:
    return {
        "desktops": [{"id": "desktop-1", "windows": list(windows)}],
        "apps": list(apps),
        "clients": [],
    }


def _sources(
    proc_dir: Path,
    http: _FakeHttp,
    supervised_pids: Mapping[str, int] | None = None,
    host_meminfo: Path | None = None,
    earlyoom_program_conf: Path | None = None,
    scratch_kib: int | None = None,
    shed_ledger: Path | None = None,
) -> workspace_memory.Sources:
    return workspace_memory.Sources(
        proc_dir=proc_dir,
        host_meminfo=host_meminfo if host_meminfo is not None else proc_dir / "absent",
        earlyoom_program_conf=earlyoom_program_conf
        if earlyoom_program_conf is not None
        else proc_dir / "absent-earlyoom.conf",
        fetch_json=http,
        read_supervised_pids=lambda: dict(supervised_pids or {}),
        read_scratch_kib=lambda: scratch_kib,
        chat_app_url=_CHAT_URL,
        screen_service_url=_SCREEN_URL,
        shell_url=_SHELL_URL,
        shed_ledger=shed_ledger
        if shed_ledger is not None
        else proc_dir / "absent-shed.jsonl",
        now=_NOW,
    )


def _rows_by_group(printed: str) -> dict[str, list[list[str]]]:
    """The rows ``list --stoppable`` prints under each of its three headings, by the heading's first words."""
    groups: dict[str, list[list[str]]] = {}
    current: list[list[str]] | None = None
    for line in printed.splitlines():
        for heading in ("Can be stopped", "On screen now", "In use"):
            if line.startswith(heading):
                current = groups.setdefault(heading, [])
                break
        else:
            if (
                current is not None
                and line.startswith("  ")
                and not line.startswith("  KIND")
            ):
                cells = re.split(r" {2,}", line.strip())
                if cells != ["none"]:
                    current.append(cells)
            elif not line.strip():
                current = None
    return groups


@pytest.fixture
def runtime_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(runtime))
    return runtime


def test_lists_chats_and_workers_with_their_last_engagement_and_the_memory_of_their_process_trees(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _write_meminfo(
        proc,
        {
            "MemTotal": 4 * 1024 * 1024,
            "MemFree": 300 * 1024,
            "MemAvailable": 300 * 1024,
        },
    )
    # The chat's harness runs two registered processes (codex and its app-server), one with a child.
    _fake_process(proc, 100, 1000)
    _fake_process(proc, 101, 500, ppid=100)
    _fake_process(proc, 150, 700)
    _register_pid(runtime_dir, 100, "agent-chat")
    _register_pid(runtime_dir, 150, "agent-chat")
    _register_pid(runtime_dir, 151, "agent-chat")  # exited: no /proc entry
    _fake_process(proc, 200, 300)
    _register_pid(runtime_dir, 200, "agent-worker")
    listing = _listing(
        chat_app_agent(
            "agent-chat",
            name="chat-a",
            title="Trip plan",
            last_engaged_at=_engaged(timedelta(hours=2, minutes=5)),
        ),
        chat_app_agent(
            "agent-worker",
            name="fix-login",
            kind="worker",
            last_engaged_at=_engaged(timedelta(minutes=30)),
        ),
    )

    report = workspace_memory.collect_report(
        _sources(
            proc, _http({_AGENTS_URL: listing, f"{_SCREEN_URL}/browsers": _fleet()})
        )
    )

    agents = report.agents.candidates
    assert agents is not None
    assert [(a.kind, a.name, a.title) for a in agents] == [
        ("chat", "chat-a", "Trip plan"),
        ("worker", "fix-login", None),
    ]
    assert agents[0].last_engaged_at == _NOW - timedelta(hours=2, minutes=5)
    assert agents[0].pids == (100, 150)
    assert agents[0].anonymous_kib == 2200
    assert agents[1].anonymous_kib == 300
    assert report.agents.notes == ()
    printed = workspace_memory.render_stoppable(report)
    assert printed.splitlines()[0] == (
        f"Free memory: 300 MiB (MemAvailable from {proc / 'meminfo'}; MemTotal 4096 MiB)"
    )
    assert _rows_by_group(printed)["Can be stopped"] == [
        ["chat", "chat-a", "Trip plan", "2 MiB", "last engaged 2h 05m ago"],
        ["worker", "fix-login", "-", "0 MiB", "last engaged 30m ago"],
    ]


def test_a_busy_agent_is_offered_only_with_force_and_the_main_chat_services_agent_and_a_room_never(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _write_meminfo(proc, {"MemTotal": 4 * 1024 * 1024, "MemAvailable": 100 * 1024})
    # The never-kill infrastructure and a service, each holding plenty of memory.
    for pid, argv in (
        (1, ("/usr/sbin/sshd",)),
        (2, ("/usr/bin/python3", "/usr/bin/supervisord")),
        (3, ("earlyoom",)),
        (4, ("tmux",)),
        (5, ("python3", "-m", "imbue.chat.server")),
    ):
        _fake_process(proc, pid, 900_000, argv=argv)
    agents = [
        chat_app_agent("agent-busy", name="busy-chat", is_busy=True),
        # Engaged a moment ago, yet idle: how recently is shown, and never decides.
        chat_app_agent(
            "agent-fresh",
            name="just-answered",
            last_engaged_at=_engaged(timedelta(minutes=5)),
        ),
        chat_app_agent("agent-services", name="services", kind="primary"),
        chat_app_agent("agent-room", name="lounge", kind="room"),
        chat_app_agent("agent-main", name="main", is_main_chat=True),
        chat_app_agent("agent-stopped", name="stopped-chat", state="STOPPED"),
        chat_app_agent("agent-done", name="done-worker", kind="worker", state="DONE"),
        # No process of it runs here (another provider's, or one that never started).
        chat_app_agent("agent-remote", name="remote-chat"),
        chat_app_agent("agent-worker", name="fix-login", kind="worker", is_busy=True),
        chat_app_agent("agent-new", name="never-engaged"),
    ]
    for pid, agent_id in (
        (10, "agent-busy"),
        (11, "agent-fresh"),
        (12, "agent-services"),
        (13, "agent-room"),
        (14, "agent-main"),
        (15, "agent-stopped"),
        (16, "agent-worker"),
        (17, "agent-new"),
    ):
        _fake_process(proc, pid, 100 + pid)
        _register_pid(runtime_dir, pid, agent_id)

    report = workspace_memory.collect_report(
        _sources(
            proc,
            _http(
                {_AGENTS_URL: _listing(*agents), f"{_SCREEN_URL}/browsers": _fleet()}
            ),
        )
    )

    assert report.agents.candidates is not None
    assert [(a.name, a.verdict.allowance.value) for a in report.agents.candidates] == [
        ("never-engaged", "yes"),
        ("fix-login", "in use"),
        ("just-answered", "yes"),
        ("busy-chat", "in use"),
    ]
    assert [(e.kind, e.name, e.why) for e in report.agents.others] == [
        (
            "chat",
            "stopped-chat",
            "the chat app reports it STOPPED, yet its processes are running",
        ),
        (
            "chat",
            "main",
            "the main chat: the chat app starts it again as soon as it stops",
        ),
        ("room", "lounge", "a room's reader, not an agent's chat"),
        ("services agent", "services", "the workspace's own services agent"),
    ]
    # What nothing above started is counted by its command, so the list still adds up.
    assert {e.name: e.anonymous_kib for e in report.unowned} == {
        "SSH access": 900_000,
        "Internal system": 1_800_000,
        "Other": 1_800_000,
    }
    groups = _rows_by_group(workspace_memory.render_stoppable(report))
    assert groups["Can be stopped"] == [
        ["chat", "never-engaged", "-", "0 MiB", "never engaged with"],
        ["chat", "just-answered", "-", "0 MiB", "last engaged 5m ago"],
    ]
    assert groups["In use"] == [
        ["worker", "fix-login", "-", "0 MiB", f"{_IN_USE_AGENT}; never engaged with"],
        ["chat", "busy-chat", "-", "0 MiB", f"{_IN_USE_AGENT}; never engaged with"],
    ]
    assert groups.get("On screen now", []) == []


def test_an_unreadable_chat_app_leaves_agents_unknown_and_still_lists_browsers(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _fake_process(proc, 100, 300)
    _register_pid(runtime_dir, 100, "agent-chat")
    http = _http(
        {
            _AGENTS_URL: urllib.error.URLError(
                ConnectionRefusedError(61, "Connection refused")
            ),
            f"{_SCREEN_URL}/browsers": _fleet(_browser("browser-1", "running")),
            f"{_SHELL_URL}/api/inventory": _inventory(),
        }
    )

    report = workspace_memory.collect_report(_sources(proc, http))

    assert report.agents.candidates is None
    assert report.agents.notes[0].startswith(
        f"could not read the chat app's agents at {_AGENTS_URL}:"
    )
    assert [(e.name, e.why) for e in report.agents.others] == [
        (
            "agent-chat",
            "the chat app could not be read, so whether it may be stopped is unknown",
        )
    ]
    assert report.browsers.candidates is not None
    assert [b.name for b in report.browsers.candidates] == ["browser-1"]
    printed = workspace_memory.render_stoppable(report)
    assert (
        "unknown: which chats and workers could be stopped (see the note below); unknown is not none\n"
        "unknown: which apps could be stopped (see the note below); unknown is not none\n"
        "note: could not read the chat app's agents at " in printed
    )


def test_lists_running_browsers_with_their_chromium_memory_whether_or_not_a_window_shows_the_screen(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    # browser-1's Chromium (a renderer beneath it); browser-10's must not leak into browser-1's by prefix.
    _browser_process(proc, 300, "browser-1", 400)
    _fake_process(proc, 301, 600, ppid=300, argv=("tilion", "--type=renderer"))
    _browser_process(proc, 310, "browser-10", 900)
    fleet = _fleet(
        _browser(
            "browser-1",
            "running",
            tabs=[("https://a.test/", False), ("https://b.test/", True)],
        ),
        _browser("browser-10", "running", tabs=[("https://c.test/", True)]),
        _browser("browser-2", "stopped"),
        _browser("browser-3", "init"),
    )

    for windows, is_on_screen in (
        ((), False),
        (({"app": "screen", "path": "/"},), True),
    ):
        report = workspace_memory.collect_report(
            _sources(
                proc,
                _http(
                    {
                        f"{_SCREEN_URL}/browsers": fleet,
                        f"{_SHELL_URL}/api/inventory": _inventory(
                            {"app": "chat", "path": "/?chat=chat-a"}, *windows
                        ),
                    }
                ),
            )
        )

        browsers = report.browsers.candidates
        assert browsers is not None
        assert [
            (
                b.name,
                b.is_on_screen,
                b.tab_count,
                b.active_url,
                b.verdict.allowance.value,
            )
            for b in browsers
        ] == [
            ("browser-1", is_on_screen, 2, "https://b.test/", "yes"),
            ("browser-10", is_on_screen, 1, "https://c.test/", "yes"),
        ]
        assert [(b.pids, b.anonymous_kib) for b in browsers] == [
            ((300,), 1000),
            ((310,), 900),
        ]


def test_the_screens_row_holds_its_stack_and_with_its_browser_is_in_use_while_an_agent_drives_it(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    # The Screen's service starts the browser's Chromium as its child; its stack is supervisord's own programs.
    _fake_process(proc, 200, 30 * 1024, argv=("screen",))
    _fake_process(proc, 210, 10 * 1024, ppid=200)
    _browser_process(proc, 300, "browser-1", 500 * 1024, ppid=200)
    _fake_process(proc, 301, 200 * 1024, ppid=300, argv=("tilion", "--type=renderer"))
    _fake_process(proc, 240, 60 * 1024, argv=("Xorg", ":99"))
    _fake_process(proc, 241, 40 * 1024, ppid=240, argv=("xfce4-session",))
    answers: dict[str, object] = {
        f"{_SCREEN_URL}/browsers": _fleet(
            _browser("browser-1", "running", tabs=[("https://a.test/", True)])
        ),
        f"{_SHELL_URL}/api/inventory": _inventory(
            {"app": "screen", "path": "/"},
            apps=[_app("screen", program="screen", display_name="Screen")],
        ),
    }

    def collect() -> workspace_memory.Report:
        return workspace_memory.collect_report(
            _sources(
                proc,
                _http(answers),
                supervised_pids={"screen": 200, "screen-xorg": 240},
            )
        )

    report = collect()

    # The Screen's row is what quitting it frees: its service and its stack, not the browser, which is its own row.
    rows = {(row.kind, row.name): row for row in workspace_memory.report_rows(report)}
    screen, browser = rows[("app", "screen")], rows[("browser", "browser-1")]
    assert (screen.anonymous_kib, screen.can_stop.value) == (140 * 1024, "on screen")
    assert screen.detail == (
        "1 window shows it; keeps running when none does; quitting it ends the browser and every program on the Screen"
    )
    assert (browser.anonymous_kib, browser.can_stop.value) == (700 * 1024, "on screen")
    assert ("service", "screen-xorg") not in rows
    assert report.apps.others == ()

    answers[_SCREEN_STATE_URL] = screen_state("agent", "researcher")
    report = collect()

    groups = _rows_by_group(workspace_memory.render_stoppable(report))
    assert groups["In use"] == [
        [
            "browser",
            "browser-1",
            "https://a.test/",
            "700 MiB",
            "agent researcher is using the Screen; a window shows the Screen; 1 tab, kept when it stops",
        ],
        [
            "app",
            "screen",
            "Screen",
            "140 MiB",
            "agent researcher is using the Screen; 1 window shows it; keeps running when none does; "
            "quitting it ends the browser and every program on the Screen",
        ],
    ]


def test_lists_the_apps_the_workspace_may_stop_with_how_many_windows_show_them(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _fake_process(proc, 400, 1024)
    _fake_process(proc, 401, 2048, ppid=400)
    _fake_process(proc, 410, 512)
    _fake_process(proc, 420, 4096)
    _fake_process(proc, 430, 8192)
    _fake_process(proc, 440, 128)
    _fake_process(proc, 450, 256)
    inventory = _inventory(
        {"app": "daily-digest", "path": "/"},
        {"app": "daily-digest", "path": "/archive"},
        {"app": "chat", "path": "/"},
        apps=[
            _app("daily-digest", program="daily-digest", display_name="Daily Digest"),
            _app("lineup-scout", program="lineup-scout", stop_when_no_windows=True),
            _app("screen", program="screen"),
            # Never offered: the workspace is reached and talked to through its critical apps, an
            # internal app has no window to lose and no user who asked for it, and an app with no
            # program cannot be started again.
            _app("chat", program="chat", critical=True),
            _app("system-monitor", program="system-monitor", internal=True),
            _app("docs", program=""),
            # Registered but not running, so stopping it frees nothing.
            _app("setlist-playlists", program="setlist-playlists"),
        ],
    )
    http = _http(
        {
            f"{_SCREEN_URL}/browsers": _fleet(),
            f"{_SHELL_URL}/api/inventory": inventory,
        }
    )

    report = workspace_memory.collect_report(
        _sources(
            proc,
            http,
            supervised_pids={
                "daily-digest": 400,
                "lineup-scout": 410,
                "chat": 420,
                "system-monitor": 430,
                "screen": 440,
                "earlyoom": 450,
            },
        )
    )

    apps = report.apps.candidates
    assert apps is not None
    assert [
        (a.name, a.display_name, a.window_count, a.anonymous_kib) for a in apps
    ] == [
        ("daily-digest", "Daily Digest", 2, 3072),
        ("lineup-scout", "lineup-scout", 0, 512),
        ("screen", "screen", 0, 128),
    ]
    assert [a.stops_when_no_windows for a in apps] == [False, True, False]
    # The running programs that are not candidates, with why: the critical and internal apps, and a
    # workspace service no app names.
    assert [(e.kind, e.name, e.title, e.why) for e in report.apps.others] == [
        ("app", "system-monitor", "system-monitor", "an internal app"),
        (
            "app",
            "chat",
            "chat",
            "a critical app: the workspace is reached and talked to through it",
        ),
        ("service", "earlyoom", None, "a workspace service, not the user's to stop"),
    ]
    # An app a window shows is offered apart from the rest, and after it: stopping it takes something
    # off the user's screen. Each row says whether the shell stops the app by itself, since one it
    # does not may be doing work between requests.
    groups = _rows_by_group(workspace_memory.render_stoppable(report))
    assert [
        "app",
        "lineup-scout",
        "lineup-scout",
        "0 MiB",
        "no window shows it; stops by itself once none does",
    ] in groups["Can be stopped"]
    assert groups["On screen now"] == [
        [
            "app",
            "daily-digest",
            "Daily Digest",
            "3 MiB",
            "2 windows show it; keeps running when none does",
        ]
    ]
    everything = _cells(workspace_memory.render_everything(report))
    assert [row[4] for row in everything if row[:2] == ["app", "daily-digest"]] == [
        "on screen"
    ]


def test_an_app_sharing_a_critical_apps_program_is_never_offered(
    tmp_path: Path, runtime_dir: Path
) -> None:
    """The shell's own `stoppable_program_of` refuses these, because `supervisorctl stop <program>`
    would take the critical app down with the row that merely shares its program."""
    proc = tmp_path / "proc"
    _fake_process(proc, 500, 4096)
    inventory = _inventory(
        apps=[
            _app("terminal", program="terminal", critical=True),
            _app("terminal-extras", program="terminal"),
        ],
    )
    http = _http(
        {
            f"{_SCREEN_URL}/browsers": _fleet(),
            f"{_SHELL_URL}/api/inventory": inventory,
        }
    )

    report = workspace_memory.collect_report(
        _sources(proc, http, supervised_pids={"terminal": 500})
    )

    assert report.apps.candidates == ()


def test_a_program_several_apps_share_takes_its_most_binding_reason_whatever_their_order(
    tmp_path: Path,
) -> None:
    proc = tmp_path / "proc"
    _fake_process(proc, 600, 1024)
    _fake_process(proc, 610, 2048)
    apps = [
        _app("notes-tools", program="notes", internal=True),
        _app("notes", program="notes", critical=True),
        _app("terminal", program="terminal", critical=True),
        _app("terminal-extras", program="terminal", internal=True),
    ]

    programs = {"notes": 600, "terminal": 610}
    held = workspace_memory.held_programs(
        apps, (), programs, workspace_memory.read_process_table(proc, {}, programs)
    )

    critical = "a critical app: the workspace is reached and talked to through it"
    assert [(e.name, e.title, e.why) for e in held] == [
        ("terminal", "terminal, terminal-extras", critical),
        ("notes", "notes-tools, notes", critical),
    ]


def test_apps_are_unknown_rather_than_none_when_supervisord_cannot_be_asked(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    http = _http(
        {
            f"{_SCREEN_URL}/browsers": _fleet(),
            f"{_SHELL_URL}/api/inventory": _inventory(
                apps=[_app("daily-digest", program="daily-digest")]
            ),
        }
    )

    report = workspace_memory.collect_report(_sources(proc, http, supervised_pids={}))

    assert report.apps.candidates is None
    assert report.apps.notes[0].startswith("could not ask supervisord")


def test_an_unreachable_browser_service_reports_browsers_as_unknown_and_still_lists_agents(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _fake_process(proc, 100, 300)
    _register_pid(runtime_dir, 100, "agent-chat")
    http = _http(
        {
            _AGENTS_URL: _listing(chat_app_agent("agent-chat", name="chat-a")),
            f"{_SCREEN_URL}/browsers": urllib.error.URLError(
                ConnectionRefusedError(61, "Connection refused")
            ),
        }
    )

    report = workspace_memory.collect_report(_sources(proc, http))

    assert report.browsers.candidates is None
    assert report.browsers.notes[0].startswith(
        f"could not reach the Screen service at {_SCREEN_URL}/browsers:"
    )
    assert report.agents.candidates is not None
    assert [a.name for a in report.agents.candidates] == ["chat-a"]


def test_an_unreadable_shell_leaves_browsers_unknown_rather_than_calling_them_unviewed(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _browser_process(proc, 300, "browser-1", 256)
    _browser_process(proc, 310, "browser-2", 256)
    fleet = _fleet(_browser("browser-1", "running"), _browser("browser-2", "stopped"))
    for inventory_answer in (
        urllib.error.URLError("timed out"),
        {"unexpected": "shape"},
    ):
        http = _http(
            {
                f"{_SCREEN_URL}/browsers": fleet,
                f"{_SHELL_URL}/api/inventory": inventory_answer,
            }
        )

        report = workspace_memory.collect_report(_sources(proc, http))

        assert report.apps.candidates is None
        assert (
            "so which apps run and which windows show them is unknown"
            in report.apps.notes[0]
        )
        assert report.browsers.candidates is None
        assert (
            "so whether a window shows the Screen is unknown"
            in report.browsers.notes[0]
        )
        # Only the running browser waits on the windows; the other was never the service's to stop.
        assert {entry.name: entry.why for entry in report.browsers.others} == {
            "browser-1": "whether a window shows the Screen it runs on is unknown",
            "browser-2": "the Screen service does not list it as running",
        }


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {"MemTotal": 8192, "MemFree": 1024, "MemAvailable": 2048},
            ("MemAvailable", 2048, 8192),
        ),
        ({"MemTotal": 8192, "MemFree": 1024}, ("MemFree", 1024, 8192)),
    ],
)
def test_free_memory_names_the_meminfo_field_it_read(
    tmp_path: Path, fields: Mapping[str, int], expected: tuple[str, int, int]
) -> None:
    _write_meminfo(tmp_path, fields)
    free = workspace_memory.read_free_memory(
        tmp_path / "meminfo", tmp_path / "absent-host-meminfo", _NOW, shed_percent=None
    )
    assert free is not None
    assert (free.field, free.free_kib, free.total_kib) == expected
    assert free.source == str(tmp_path / "meminfo")


def test_free_memory_comes_from_the_headroom_file_the_memory_guard_acts_on(
    tmp_path: Path,
) -> None:
    """The container's own /proc/meminfo is several times more optimistic than the capped figure
    earlyoom acts on, and reading it is what makes a lead rerun a command that goes on being shed."""
    proc = tmp_path / "proc"
    _write_meminfo(proc, {"MemTotal": 8192, "MemAvailable": 6000})
    host = tmp_path / ".host-meminfo"
    host.write_text("MemTotal:         8192 kB\nMemAvailable:     1000 kB\n")
    os.utime(host, (_NOW.timestamp(), _NOW.timestamp()))

    fresh = workspace_memory.read_free_memory(
        proc / "meminfo", host, _NOW, shed_percent=None
    )
    assert fresh is not None
    assert (fresh.source, fresh.free_kib) == (str(host), 1000)

    # earlyoom ignores the file once it is stale, and so must this: a publisher that died would
    # otherwise freeze the reported headroom at whatever it last wrote.
    stale = _NOW + timedelta(seconds=HOST_MEMINFO_MAX_AGE_SECONDS + 1)
    fallen_back = workspace_memory.read_free_memory(
        proc / "meminfo", host, stale, shed_percent=None
    )
    assert fallen_back is not None
    assert (fallen_back.source, fallen_back.free_kib) == (str(proc / "meminfo"), 6000)


def _write_earlyoom_program(path: Path, command: str) -> Path:
    path.write_text(f"[program:earlyoom]\ncommand={command}\nautostart=true\n")
    return path


def test_free_memory_says_how_much_of_it_is_left_before_the_memory_guard_acts(
    tmp_path: Path,
) -> None:
    """The guard stops processes at a share of the total, not at zero: 1 GiB free on a 6.4 GiB
    workspace is about 400 MiB of room."""
    _write_meminfo(tmp_path, {"MemTotal": 6568960, "MemAvailable": 1076224})
    program = _write_earlyoom_program(
        tmp_path / "earlyoom.conf",
        "/home/user/workspace/run.sh /usr/local/bin/earlyoom -m 10,5 -s 100,100 -r 0",
    )

    free = workspace_memory.read_free_memory(
        tmp_path / "meminfo",
        tmp_path / "absent-host-meminfo",
        _NOW,
        shed_percent=workspace_memory.read_shed_percent(program),
    )

    assert workspace_memory.render_free_memory(free) == (
        f"Free memory: 1051 MiB (MemAvailable from {tmp_path / 'meminfo'}; MemTotal 6415 MiB); "
        "409 MiB of it before the memory guard starts stopping processes at 10% of MemTotal"
    )


@pytest.mark.parametrize(
    "command",
    [
        "/usr/local/bin/earlyoom -s 100,100 -r 0",
        "/usr/local/bin/earlyoom -m nope",
        '/usr/local/bin/earlyoom -m 10,5 --avoid "^(sshd',
    ],
    ids=["no-threshold", "unparseable-threshold", "unbalanced-quote"],
)
def test_free_memory_without_a_readable_guard_threshold_says_only_the_free_memory(
    tmp_path: Path, command: str
) -> None:
    _write_meminfo(tmp_path, {"MemTotal": 8192, "MemAvailable": 2048})
    program = _write_earlyoom_program(tmp_path / "earlyoom.conf", command)

    free = workspace_memory.read_free_memory(
        tmp_path / "meminfo",
        tmp_path / "absent-host-meminfo",
        _NOW,
        shed_percent=workspace_memory.read_shed_percent(program),
    )

    assert "memory guard" not in workspace_memory.render_free_memory(free)


def test_the_guard_threshold_is_read_off_the_workspaces_own_earlyoom_program() -> None:
    assert (
        workspace_memory.read_shed_percent(workspace_memory.EARLYOOM_PROGRAM_CONF)
        is not None
    )


def test_json_report_shape(tmp_path: Path, runtime_dir: Path) -> None:
    proc = tmp_path / "proc"
    _write_meminfo(proc, {"MemTotal": 4096, "MemAvailable": 1024})
    _fake_process(proc, 100, 2048)
    _register_pid(runtime_dir, 100, "agent-a")
    _browser_process(proc, 300, "browser-1", 512)
    _fake_process(proc, 400, 256)
    http = _http(
        {
            _AGENTS_URL: _listing(
                chat_app_agent(
                    "agent-a",
                    name="chat-a",
                    last_engaged_at=_engaged(timedelta(hours=1)),
                )
            ),
            _SCREEN_STATE_URL: screen_state("agent", "chat-b"),
            f"{_SCREEN_URL}/browsers": _fleet(
                _browser("browser-1", "running", tabs=[("https://a.test/", True)])
            ),
            f"{_SHELL_URL}/api/inventory": _inventory(
                {"app": "daily-digest", "path": "/"},
                apps=[_app("daily-digest", program="daily-digest")],
            ),
        }
    )

    report = workspace_memory.collect_report(
        _sources(
            proc,
            http,
            supervised_pids={"daily-digest": 400},
            earlyoom_program_conf=_write_earlyoom_program(
                tmp_path / "earlyoom.conf", "/usr/local/bin/earlyoom -m 10,5"
            ),
        )
    )
    document = json.loads(json.dumps(workspace_memory.report_to_json(report)))

    assert document == {
        "generated_at": "2026-09-24T12:00:00Z",
        "free_memory": {
            "field": "MemAvailable",
            "free_kib": 1024,
            "total_kib": 4096,
            "source": str(proc / "meminfo"),
            "shed_line_kib": 409,
            "room_kib": 615,
        },
        "agents": {
            "candidates": [
                {
                    "name": "chat-a",
                    "id": "agent-a",
                    "chat_id": "agent-a",
                    "title": None,
                    "kind": "chat",
                    "last_engaged_at": "2026-09-24T11:00:00Z",
                    "stop": {"allowance": "yes", "reason": None},
                    "pids": [100],
                    "anonymous_kib": 2048,
                }
            ],
            "roles": [],
            "notes": [],
            "others": [],
        },
        "apps": {
            "candidates": [
                {
                    "name": "daily-digest",
                    "display_name": "daily-digest",
                    "program": "daily-digest",
                    "window_count": 1,
                    "stop_when_no_windows": False,
                    "stop": {"allowance": "yes", "reason": None},
                    "pids": [400],
                    "anonymous_kib": 256,
                }
            ],
            "notes": [],
            "others": [],
        },
        "browsers": {
            "candidates": [
                {
                    "name": "browser-1",
                    "is_on_screen": False,
                    "tab_count": 1,
                    "active_url": "https://a.test/",
                    "stop": {
                        "allowance": "in use",
                        "reason": "agent chat-b is using the Screen",
                    },
                    "pids": [300],
                    "anonymous_kib": 512,
                }
            ],
            "notes": [],
            "others": [],
        },
        "unowned": [],
        "recent_sheds": [],
        "totals": {
            "in_use_kib": 3072,
            "shared_kib": 0,
            "temporary_files_kib": None,
            "system_kib": 256,
        },
    }


def test_the_script_runs_under_a_plain_python3_and_reads_the_chat_apps_agents(
    tmp_path: Path,
) -> None:
    """End to end through the real wiring: the chat app found through the app registry the env names, and a
    Screen service and shell nothing listens on."""
    listing = _listing(chat_app_agent("agent-a", name="chat-a"))
    with fake_owner_routes(documents={owners.AGENTS_ROUTE: listing}) as chat_app:
        registry = tmp_path / "apps.toml"
        registry.write_text(
            f'[[apps]]\nname = "chat"\nprogram = "chat"\ncritical = true\nurl = "{chat_app.url}"\n'
        )
        env = {
            **os.environ,
            "OOM_PRIORITY_RUNTIME_DIR": str(tmp_path / "runtime"),
            "MINDS_APPS_FILE": str(registry),
            "MINDS_SCREEN_SERVICE_URL": "http://127.0.0.1:9",
            "MINDS_WORKSPACE_SERVER_URL": "http://127.0.0.1:9",
        }

        result = subprocess.run(
            # -S keeps site-packages off the path, so a non-stdlib import fails here as it would under python3.
            [sys.executable, "-S", str(_SCRIPT), "list", "--json"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    assert result.returncode == 0, result.stderr
    document = json.loads(result.stdout)
    # The chat app was read: no process of its one agent runs here, so it offers nothing, and says nothing failed.
    assert (document["agents"]["candidates"], document["agents"]["notes"]) == ([], [])
    assert document["browsers"]["candidates"] is None
    assert document["browsers"]["notes"][0].startswith(
        "could not reach the Screen service at http://127.0.0.1:9/browsers"
    )


def test_the_free_command_prints_only_the_free_memory_line() -> None:
    # The worker polls this while memory is short, so it must not call the services.
    completed = subprocess.run(
        [sys.executable, str(_SCRIPT), "free"],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "PATH": "/nonexistent"},
        check=True,
    )
    lines = completed.stdout.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("Free memory: ")


def _whole_workspace(
    tmp_path: Path, runtime_dir: Path
) -> tuple[Path, workspace_memory.Sources]:
    """A workspace with one of everything that holds memory: an idle chat running a test and a language
    server, a chat mid-turn, the services agent, an agent the chat app does not list, an app a window
    shows and one none does, the chat app, the Screen's service and its stack with a browser nobody is
    looking at, and an SSH session."""
    proc = tmp_path / "proc"
    _write_meminfo(
        proc, {"MemTotal": 4000 * 1024, "MemAvailable": 1000 * 1024, "SwapTotal": 0}
    )
    _fake_process(proc, 1, 1 * 1024, ppid=0, argv=("tini",))
    _fake_process(proc, 2, 20 * 1024, argv=("supervisord",))
    _fake_process(proc, 100, 300 * 1024, argv=("claude",), oom_score_adj=560)
    _fake_process(proc, 101, 100 * 1024, ppid=100, argv=("pytest",), oom_score_adj=900)
    _fake_process(
        proc,
        102,
        30 * 1024,
        ppid=100,
        argv=("node", "pyright-langserver", "--stdio"),
        oom_score_adj=900,
    )
    _fake_process(proc, 110, 250 * 1024, argv=("claude",), oom_score_adj=300)
    _fake_process(proc, 120, 40 * 1024, argv=("claude",))
    _fake_process(proc, 130, 60 * 1024, argv=("codex",), oom_score_adj=600)
    for pid, agent_id in (
        (100, "agent-trip"),
        (110, "agent-budget"),
        (120, "agent-services"),
        (130, "agent-gone-from-the-listing"),
    ):
        _register_pid(runtime_dir, pid, agent_id)
    _fake_process(proc, 200, 150 * 1024, ppid=2, argv=("notes-app",), oom_score_adj=200)
    _fake_process(proc, 210, 90 * 1024, ppid=2, argv=("digest-app",), oom_score_adj=200)
    _fake_process(proc, 220, 200 * 1024, ppid=2, argv=("chat",), oom_score_adj=25)
    _fake_process(proc, 230, 10 * 1024, ppid=2, argv=("screen",), oom_score_adj=850)
    _browser_process(proc, 231, "browser-1", 400 * 1024, ppid=230)
    (proc / "231" / "oom_score_adj").write_text("910\n")
    _fake_process(proc, 232, 70 * 1024, ppid=2, argv=("Xorg", ":99"), oom_score_adj=850)
    _fake_process(proc, 300, 5 * 1024, argv=("sshd: user@pts/0",), comm="sshd")
    inventory = _inventory(
        {"app": "notes", "path": "/"},
        {"app": "chat", "path": "/"},
        apps=[
            _app("notes", program="notes-app", display_name="Notes"),
            _app("digest", program="digest-app", display_name="Daily Digest"),
            _app("chat", program="chat", critical=True, display_name="Chat"),
            _app("screen", program="screen", display_name="Screen"),
        ],
    )
    three_hours = _engaged(timedelta(hours=3))
    listing = _listing(
        chat_app_agent(
            "agent-trip",
            name="trip-plan",
            title="Trip plan",
            last_engaged_at=three_hours,
        ),
        chat_app_agent(
            "agent-budget", name="budget", is_busy=True, last_engaged_at=three_hours
        ),
        chat_app_agent(
            "agent-services", name="system-services", kind="primary", state="RUNNING"
        ),
    )
    return proc, _sources(
        proc,
        _http(
            {
                _AGENTS_URL: listing,
                f"{_SCREEN_URL}/browsers": _fleet(
                    _browser("browser-1", "running", tabs=[("https://a.test/", True)])
                ),
                f"{_SHELL_URL}/api/inventory": inventory,
            }
        ),
        supervised_pids={
            "notes-app": 200,
            "digest-app": 210,
            "chat": 220,
            "screen": 230,
            "screen-xorg": 232,
        },
        scratch_kib=50 * 1024,
        earlyoom_program_conf=_write_earlyoom_program(
            tmp_path / "earlyoom.conf",
            '/usr/local/bin/earlyoom -m 10,5 --avoid "^(sshd|supervisord|tini)$|^tmux"',
        ),
    )


def test_the_list_holds_everything_using_memory_and_adds_up_to_what_is_in_use(
    tmp_path: Path, runtime_dir: Path
) -> None:
    _, sources = _whole_workspace(tmp_path, runtime_dir)

    report = workspace_memory.collect_report(sources)

    rows = workspace_memory.report_rows(report)
    assert [
        (row.kind, row.name, row.anonymous_kib // 1024, row.can_stop.value)
        for row in rows
        if row.anonymous_kib is not None
    ] == [
        ("browser", "browser-1", 400, "yes"),
        ("chat", "trip-plan", 300, "yes"),
        ("chat", "budget", 250, "with --force"),
        ("app", "chat", 200, "no"),
        ("app", "notes-app", 150, "on screen"),
        ("checks", "trip-plan", 100, "with --force"),
        ("app", "digest-app", 90, "yes"),
        ("app", "screen", 80, "yes"),
        ("agent", "agent-gone-from-the-listing", 60, "no"),
        ("services agent", "system-services", 40, "no"),
        ("code-helpers", "trip-plan", 30, "yes"),
        ("unowned", "Internal system", 21, "no"),
        ("unowned", "SSH access", 5, "no"),
    ]
    by_kind_and_name = {(row.kind, row.name): row.detail for row in rows}
    assert (
        by_kind_and_name[("services agent", "system-services")]
        == "the workspace's own services agent"
    )
    assert (
        by_kind_and_name[("agent", "agent-gone-from-the-listing")]
        == "not in the chat app's list of this workspace's agents"
    )
    assert by_kind_and_name[("checks", "trip-plan")] == (
        "a test or check in progress: the agent sees it fail; "
        "test runs and code checks it started"
    )
    # 3000 MiB in use: 1726 held by processes, none shared, 50 in /tmp, and the rest the system's.
    assert report.totals == workspace_memory.Totals(
        in_use_kib=3000 * 1024,
        shared_kib=0,
        temporary_files_kib=50 * 1024,
        system_kib=1224 * 1024,
    )
    printed = _cells(workspace_memory.render_everything(report))
    assert [
        "-",
        "System",
        "-",
        "1224 MiB",
        "-",
        "the rest of what is in use: the kernel, and what cannot be read",
    ] in printed
    assert ["In use: 3000 MiB"] in printed


def test_the_stoppable_listing_keeps_the_arguments_update_self_runs_it_with() -> None:
    """update-self's prose, from a later release, runs ``list --stoppable`` on whatever release
    the workspace is on, so those arguments must keep meaning the listing of what could be stopped."""
    args = workspace_memory.build_parser().parse_args(["list", "--stoppable"])

    assert args.list_format is workspace_memory.ListFormat.STOPPABLE


def test_show_prints_one_row_with_its_processes_or_one_process_with_its_row(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc, sources = _whole_workspace(tmp_path, runtime_dir)
    report = workspace_memory.collect_report(sources)

    by_title, is_found = workspace_memory.render_show(report, "Chat", proc)

    assert is_found
    assert by_title.splitlines()[:3] == [
        "app chat (Chat)",
        "  Memory: 200 MiB",
        "  Can stop: no (a critical app: the workspace is reached and talked to through it)",
    ]

    # A chat's name is its own row and its code helpers' and test runs', each printed.
    by_chat, is_found = workspace_memory.render_show(report, "trip plan", proc)

    assert is_found
    headed = [line for line in by_chat.splitlines() if not line.startswith(" ")]
    assert headed == [
        "chat trip-plan (Trip plan)",
        "checks trip-plan (Trip plan)",
        "code-helpers trip-plan (Trip plan)",
    ]
    assert "  Can stop: yes (last engaged 3h 00m ago)" in by_chat
    assert ["100", "300 MiB", "claude"] in _cells(by_chat)

    by_pid, is_found = workspace_memory.render_show(report, "101", proc)

    assert is_found
    assert by_pid.splitlines() == [
        "Process 101: pytest",
        "  Memory: 100 MiB (its own anonymous memory; resident size 300 MiB)",
        "  Band: 900 (oom_score_adj; a higher band is stopped sooner)",
        "  Belongs to: checks trip-plan (Trip plan); can stop: with --force (a test or check in progress: "
        "the agent sees it fail; test runs and code checks it started)",
    ]

    # An agent's command line carries its whole prompt, so a command is printed on one line, cut short.
    report.processes[100].argv = [
        "claude",
        "--append-system-prompt",
        "Line one.\n\nLine two. " * 40,
    ]
    prompted, _ = workspace_memory.render_show(report, "agent-trip", proc)
    (claude_line,) = [cells for cells in _cells(prompted) if cells[0] == "100"]
    pid, memory, command = claude_line
    assert (pid, memory, len(command)) == ("100", "300 MiB", 100)
    assert command.startswith(
        "claude --append-system-prompt Line one. Line two. Line one."
    )
    assert command.endswith("...")


def test_show_asks_for_one_name_when_several_rows_match_and_says_when_none_does(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc, sources = _whole_workspace(tmp_path, runtime_dir)
    report = workspace_memory.collect_report(sources)

    # An agent's id finds its rows whether or not it could be stopped: "budget" is mid-turn.
    rows = workspace_memory.report_rows(report)
    for agent_id, name in (
        ("agent-trip", "trip-plan"),
        ("agent-budget", "budget"),
        ("agent-services", "system-services"),
    ):
        assert {row.name for row in workspace_memory.find_rows(rows, agent_id)} == {
            name
        }

    several, is_found = workspace_memory.render_show(report, "app", proc)
    assert not is_found
    assert {tuple(row[:2]) for row in _cells(several)[2:]} == {
        ("app", "notes-app"),
        ("app", "digest-app"),
    }

    for missing in ("no-such-thing", "99999"):
        _, is_found = workspace_memory.render_show(report, missing, proc)
        assert not is_found


def test_stop_stops_only_a_row_the_list_offers_and_one_in_use_only_when_forced(
    tmp_path: Path, runtime_dir: Path
) -> None:
    _, sources = _whole_workspace(tmp_path, runtime_dir)
    report = workspace_memory.collect_report(sources)
    stopped: list[tuple[StopKind, str, bool]] = []

    def stop(kind: StopKind, target: str, repo_root: Path, is_forced: bool) -> None:
        assert repo_root == tmp_path
        if target == "browser-1":
            raise StopRefusedError(409, "the browser is being driven")
        if target == "agent-budget" and not is_forced:
            raise StopNeedsForceError(f"In use: {_IN_USE_AGENT}")
        stopped.append((kind, target, is_forced))

    outcomes = {
        (kind, target): workspace_memory.run_stop(
            report, kind, target, tmp_path, False, stop
        )
        for kind, target in (
            (StopKind.CHAT, "Trip plan"),
            (StopKind.APP, "notes-app"),
            (StopKind.APP, "Daily Digest"),
            (StopKind.APP, "Screen"),
            (StopKind.CHECKS, "trip-plan"),
            (StopKind.CODE_HELPERS, "Trip plan"),
            (StopKind.BROWSER, "browser-1"),
            (StopKind.CHAT, "budget"),
            (StopKind.APP, "chat"),
            (StopKind.WORKER, "trip-plan"),
            (StopKind.CHAT, "trip"),
        )
    }
    forced = workspace_memory.run_stop(
        report, StopKind.CHAT, "budget", tmp_path, True, stop
    )

    # A chat by its chat id, an agent's test runs and code helpers by its agent id, an app by its program.
    assert stopped == [
        (StopKind.CHAT, "agent-trip", False),
        (StopKind.APP, "notes-app", False),
        (StopKind.APP, "digest-app", False),
        (StopKind.APP, "screen", False),
        (StopKind.CHECKS, "agent-trip", False),
        (StopKind.CODE_HELPERS, "agent-trip", False),
        (StopKind.CHAT, "agent-budget", True),
    ]
    finish = (
        "Its processes are ended and their memory is free. Once you have stopped what the user approved, "
        "run `cleanup` to finish its stop.\n"
    )
    assert outcomes[(StopKind.CHAT, "Trip plan")] == (
        "Stopped chat trip-plan (Trip plan).\n" + finish,
        True,
    )
    assert outcomes[(StopKind.APP, "notes-app")][0].startswith("Stopped app notes-app")
    assert finish not in outcomes[(StopKind.APP, "notes-app")][0]
    assert outcomes[(StopKind.BROWSER, "browser-1")] == (
        "Not stopped: the browser is being driven\n",
        False,
    )
    assert outcomes[(StopKind.CHAT, "budget")] == (
        f"Not stopped: In use: {_IN_USE_AGENT}. `stop --force` stops it anyway, once the user has approved "
        "interrupting it.\n",
        False,
    )
    assert forced == ("Stopped chat budget.\n" + finish, True)
    # What the list does not offer is refused with its reason, and nothing is asked of its owner.
    assert outcomes[(StopKind.APP, "chat")][0].startswith(
        "Not stopped: chat cannot be stopped: a critical app"
    )
    assert outcomes[(StopKind.WORKER, "trip-plan")] == (
        "Not stopped: no worker is called 'trip-plan'.\n",
        False,
    )
    # Only an exact name stops anything, never a partial match.
    assert outcomes[(StopKind.CHAT, "trip")] == (
        "Not stopped: no chat is called 'trip'.\n",
        False,
    )
    # A row without a title is not named by an empty name.
    untitled = workspace_memory.Row(
        kind="chat",
        name="chat-a",
        title=None,
        anonymous_kib=None,
        can_stop=workspace_memory.CanStop.YES,
        detail="never engaged with",
        process_pids=(),
        aliases=(),
    )
    assert workspace_memory.exact_rows([untitled], "") == []


def test_a_program_two_apps_share_is_one_stop_by_its_program_rather_than_asking_which(
    tmp_path: Path, runtime_dir: Path
) -> None:
    _, sources = _whole_workspace(tmp_path, runtime_dir)
    report = workspace_memory.collect_report(sources)
    (notes,) = [
        app for app in report.apps.candidates or () if app.program == "notes-app"
    ]
    # A second app served by the same program is a second row with the same NAME.
    shared = report._replace(
        apps=report.apps._replace(
            candidates=(
                *(report.apps.candidates or ()),
                notes._replace(name="notes-archive", display_name="Notes archive"),
            )
        )
    )
    stopped: list[tuple[StopKind, str]] = []

    def stop(kind: StopKind, target: str, _: Path, is_forced: bool) -> None:
        stopped.append((kind, target))

    printed, is_stopped = workspace_memory.run_stop(
        shared, StopKind.APP, "Notes archive", tmp_path, False, stop
    )

    assert is_stopped, printed
    assert stopped == [(StopKind.APP, "notes-app")]


def test_the_guard_order_is_the_memory_guards_own_score(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc, sources = _whole_workspace(tmp_path, runtime_dir)
    report = workspace_memory.collect_report(sources)
    avoid = workspace_memory.read_avoid_pattern(sources.earlyoom_program_conf)

    order = workspace_memory.read_guard_order(proc, report.processes, avoid)

    # One band point is a thousandth of the 4000 MiB total. No status here carries RssAnon, as
    # under gVisor, so each process counts its anonymous memory, not the VmRSS three times it.
    point_kib = 4000 * 1024 // 1000
    assert (order.band_point_kib, order.counts_anonymous, order.error) == (
        point_kib,
        True,
        None,
    )
    expected = {
        231: 400 * 1024 + 4 + 910 * point_kib,
        101: 100 * 1024 + 4 + 900 * point_kib,
        102: 30 * 1024 + 4 + 900 * point_kib,
        232: 70 * 1024 + 4 + 850 * point_kib,
        230: 10 * 1024 + 4 + 850 * point_kib,
        # The idle chat goes before the agent a band above it: its memory outweighs 40 band points.
        100: 300 * 1024 + 4 + 560 * point_kib,
        130: 60 * 1024 + 4 + 600 * point_kib,
        110: 250 * 1024 + 4 + 300 * point_kib,
        200: 150 * 1024 + 4 + 200 * point_kib,
        210: 90 * 1024 + 4 + 200 * point_kib,
        220: 200 * 1024 + 4 + 25 * point_kib,
        120: 40 * 1024 + 4,
        # Names --avoid shields score 300 band points lower; pid 1 is never scored at all.
        2: 20 * 1024 + 4 - 300 * point_kib,
        300: 5 * 1024 + 4 - 300 * point_kib,
    }
    assert [(score.pid, score.score_kib) for score in order.scores] == list(
        expected.items()
    )
    printed = _cells(
        workspace_memory.render_guard_order(
            order, workspace_memory.report_rows(report), limit=2
        )
    )
    assert printed[2:4] == [
        ["231", "tilion", "browser https://a.test/", "910", "400 MiB", "4040 MiB"],
        ["101", "pytest", "checks Trip plan", "900", "100 MiB", "3700 MiB"],
    ]
    assert printed[4] == ["... and 12 more; `guard-order --all` prints every one."]


def test_on_a_linux_kernel_the_guard_counts_resident_size_and_skips_what_it_never_stops(
    tmp_path: Path,
) -> None:
    proc = tmp_path / "proc"
    _write_meminfo(proc, {"MemTotal": 1000 * 1000, "SwapTotal": 1000 * 1000})
    _fake_process(proc, 10, 100, oom_score_adj=10)
    _fake_process(proc, 11, 100, oom_score_adj=-1000)
    _fake_process(proc, 12, 50, oom_score_adj=10)
    for pid in (10, 12):
        with (proc / str(pid) / "status").open("a") as status:
            status.write("RssAnon:\t   1 kB\n")
    # A kernel thread has no memory of its own, and so no VmRSS line.
    write_fake_process(proc, 13, start_ticks=13, comm="kthreadd")
    (proc / "13" / "cmdline").write_bytes(b"")

    order = workspace_memory.read_guard_order(
        proc, workspace_memory.read_process_table(proc, {}, {}).processes, None
    )

    # VmRSS (three times the anonymous memory here) plus the page tables, and ten band points of
    # memory and swap together.
    assert not order.counts_anonymous
    assert [(score.pid, score.score_kib) for score in order.scores] == [
        (10, 300 + 4 + 10 * 2000),
        (12, 150 + 4 + 10 * 2000),
    ]


def test_the_guards_avoided_names_are_read_off_the_workspaces_own_earlyoom_program() -> (
    None
):
    avoid = workspace_memory.read_avoid_pattern(workspace_memory.EARLYOOM_PROGRAM_CONF)

    assert avoid is not None
    assert [
        bool(avoid.search(name)) for name in ("sshd", "tmux: server", "claude")
    ] == [
        True,
        True,
        False,
    ]


def test_what_a_source_would_have_decided_is_unknown_while_its_memory_is_still_listed(
    tmp_path: Path, runtime_dir: Path
) -> None:
    _, sources = _whole_workspace(tmp_path, runtime_dir)
    unreachable = urllib.error.URLError("timed out")

    report = workspace_memory.collect_report(
        sources._replace(
            fetch_json=_FakeHttp(
                {
                    _AGENTS_URL: unreachable,
                    _SCREEN_STATE_URL: unreachable,
                    f"{_SCREEN_URL}/browsers": unreachable,
                    f"{_SHELL_URL}/api/inventory": unreachable,
                }
            ),
        )
    )

    assert (
        report.agents.candidates,
        report.apps.candidates,
        report.browsers.candidates,
    ) == (None, None, None)
    rows = workspace_memory.report_rows(report)
    assert {
        (row.kind, row.name, row.can_stop.value)
        for row in rows
        if row.kind != "unowned"
    } == {
        # Without the chat app every registered agent is still known to be one, by its id.
        ("agent", "agent-trip", "unknown"),
        ("agent", "agent-budget", "unknown"),
        ("agent", "agent-services", "unknown"),
        ("agent", "agent-gone-from-the-listing", "unknown"),
        # Its code helpers and test runs are decided by what they are, which no owner is asked.
        ("checks", "agent-trip", "with --force"),
        ("code-helpers", "agent-trip", "yes"),
        ("service", "notes-app", "unknown"),
        ("service", "digest-app", "unknown"),
        ("service", "chat", "unknown"),
        ("service", "screen", "unknown"),
        ("browser", "browser-1", "unknown"),
    }
    assert sum(row.anonymous_kib or 0 for row in rows) == 1726 * 1024


def test_cleanup_says_what_it_did_for_each_agent_and_fails_while_one_is_left() -> None:
    outcomes = [
        CleanupOutcome("chat", "trip", CleanupAction.STOPPED, True, None),
        CleanupOutcome("worker", "fix-login", CleanupAction.ARCHIVED, True, None),
        CleanupOutcome("chat", "budget", CleanupAction.RUNNING_AGAIN, True, None),
        CleanupOutcome("chat", "news", CleanupAction.STOPPED, False, None),
        CleanupOutcome(
            "chat",
            "notes",
            CleanupAction.FAILED,
            True,
            "This chat is switching to codex",
        ),
    ]

    assert workspace_memory.render_cleanup(outcomes) == (
        "Stopped chat trip (stopped to free memory).\n"
        "Archived worker fix-login (stopped to free memory), so its lead does not restart it.\n"
        "Left chat budget alone: it is running again.\n"
        "Stopped chat news (its process had ended).\n"
        "Could not clean up chat notes (stopped to free memory): This chat is switching to codex\n",
        False,
    )
    assert workspace_memory.render_cleanup(outcomes[:4])[1] is True
    assert workspace_memory.render_cleanup([]) == ("Nothing to clean up.\n", True)


def test_the_stoppable_listing_offers_the_chat_unused_longest_first_and_names_the_largest_it_cannot_offer(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _write_meminfo(proc, {"MemTotal": 4 * 1024 * 1024, "MemAvailable": 900 * 1024})
    for pid, kib, agent_id in (
        (10, 300_000, "agent-recent"),
        (11, 200_000, "agent-old"),
        (12, 250_000, "agent-main"),
    ):
        _fake_process(proc, pid, kib)
        _register_pid(runtime_dir, pid, agent_id)
    # A big process nothing started: what is using the memory, though nothing here can stop it.
    _fake_process(proc, 50, 1_700_000, argv=("python3", "/var/tmp/hog.py"))
    listing = _listing(
        chat_app_agent(
            "agent-recent",
            name="recent",
            last_engaged_at=_engaged(timedelta(minutes=7)),
        ),
        chat_app_agent(
            "agent-old", name="old", last_engaged_at=_engaged(timedelta(minutes=9))
        ),
        chat_app_agent("agent-main", name="Main", is_main_chat=True),
    )

    printed = workspace_memory.render_stoppable(
        workspace_memory.collect_report(
            _sources(
                proc, _http({_AGENTS_URL: listing, f"{_SCREEN_URL}/browsers": _fleet()})
            )
        )
    )

    assert [row[1] for row in _rows_by_group(printed)["Can be stopped"]] == [
        "old",
        "recent",
    ]
    not_offered = printed.split("Also holding memory, not offered above")[
        1
    ].splitlines()[2:4]
    assert [re.split(r" {2,}", line.strip())[:4] for line in not_offered] == [
        ["unowned", "Other", "-", "1660 MiB"],
        ["chat", "Main", "-", "244 MiB"],
    ]


def test_the_listing_says_what_the_memory_guard_stopped_in_the_last_hour(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _write_meminfo(proc, {"MemTotal": 4 * 1024 * 1024, "MemAvailable": 900 * 1024})
    shed_ledger = tmp_path / "shed.jsonl"

    def shed(ago: timedelta, comm: str, agent_name: str | None = None) -> str:
        at = (_NOW - ago).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return json.dumps(
            {
                "timestamp": at,
                "type": "process_shed",
                "pid": 1,
                "comm": comm,
                "agent_name": agent_name,
            }
        )

    shed_ledger.write_text(
        "\n".join(
            [
                shed(timedelta(hours=2), "python3"),
                shed(timedelta(minutes=20), "chrome"),
                shed(timedelta(minutes=19), "chrome"),
                shed(timedelta(minutes=18), "claude", agent_name="Trip plan"),
                json.dumps(
                    {"timestamp": "not a time", "type": "process_shed", "comm": "x"}
                ),
                shed(timedelta(minutes=3), "chrome"),
            ]
        )
        + "\n"
    )
    report = workspace_memory.collect_report(
        _sources(
            proc, _http({f"{_SCREEN_URL}/browsers": _fleet()}), shed_ledger=shed_ledger
        )
    )

    expected = (
        "The memory guard stopped 4 processes in the last hour, the last 3m ago: chrome (3 times), "
        "the Trip plan agent (once)"
    )
    assert workspace_memory.render_stoppable(report).splitlines()[1] == expected
    assert expected in workspace_memory.render_everything(report)
    sheds = workspace_memory.report_to_json(report)["recent_sheds"]
    assert isinstance(sheds, list)
    assert sheds[-1] == {"at": "2026-09-24T11:57:00Z", "what": "chrome"}


def test_a_stop_of_a_chat_worker_or_browser_that_runs_nothing_says_so_rather_than_that_it_is_unknown(
    tmp_path: Path, runtime_dir: Path
) -> None:
    proc = tmp_path / "proc"
    _write_meminfo(proc, {"MemTotal": 4 * 1024 * 1024, "MemAvailable": 900 * 1024})
    listing = _listing(
        chat_app_agent("agent-w", name="memworker", kind="worker", state="STOPPED"),
        chat_app_agent(
            "agent-z", name="zeta", chat_id="chat-zeta", title="Trip plan", state="DONE"
        ),
        # Its processes were killed before the chat app saw it stop, so it is still listed running.
        chat_app_agent("agent-k", name="killed", state="RUNNING"),
    )
    report = workspace_memory.collect_report(
        _sources(
            proc,
            _http(
                {
                    _AGENTS_URL: listing,
                    f"{_SCREEN_URL}/browsers": _fleet(_browser("browser-1", "crashed")),
                }
            ),
        )
    )

    def stop(kind: StopKind, target: str, repo_root: Path, is_forced: bool) -> None:
        raise AssertionError(f"nothing that runs nothing is stopped, but {target} was")

    refusals = [
        workspace_memory.run_stop(report, kind, target, tmp_path, False, stop)
        for kind, target in (
            (StopKind.WORKER, "memworker"),
            (StopKind.CHAT, "chat-zeta"),
            (StopKind.CHAT, "trip plan"),
            (StopKind.CHAT, "killed"),
            (StopKind.BROWSER, "browser-1"),
            (StopKind.BROWSER, "browser-2"),
        )
    ]

    assert refusals == [
        (
            "Not stopped: memworker is not running (STOPPED), so it holds no memory to free.\n",
            False,
        ),
        (
            "Not stopped: zeta is not running (DONE), so it holds no memory to free.\n",
            False,
        ),
        (
            "Not stopped: zeta is not running (DONE), so it holds no memory to free.\n",
            False,
        ),
        (
            "Not stopped: killed runs no process here, so it holds no memory to free.\n",
            False,
        ),
        (
            "Not stopped: browser-1 is not running (crashed), so it holds no memory to free.\n",
            False,
        ),
        ("Not stopped: no browser is called 'browser-2'.\n", False),
    ]
