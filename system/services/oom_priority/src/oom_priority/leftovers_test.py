"""Tests for finding the processes left behind, over a fake ``/proc`` laid out like a workspace's: the container's
own processes and each agent's activity loop under pid 1, as they were seen on live workspaces."""

from pathlib import Path

from oom_priority.leftovers import (
    Leftover,
    Zombie,
    find_leftovers,
    find_zombies,
    read_process_facts,
)
from oom_priority.testing import write_fake_process


def _activity_loop(agent_id: str, name: str) -> list[str]:
    """mngr's per-agent activity loop, which runs under pid 1 for as long as the agent's terminal does."""
    return [
        "bash",
        "-c",
        f"PANE_PID=$(tmux list-panes -t =minds-{name}:agent -F '#{{pane_pid}}'); "
        f"ACTIVITY_PATH=/home/user/.mngr/agents/{agent_id}/activity/process; sleep 5",
    ]


def _write_workspace(proc: Path) -> None:
    write_fake_process(
        proc, 1, 1, comm="sh", argv=["sh", "-c", "tail -f /dev/null & wait"]
    )
    write_fake_process(
        proc, 2, 2, comm="tail", ppid=1, argv=["tail", "-f", "/dev/null"]
    )
    write_fake_process(
        proc,
        27,
        27,
        comm="sshd",
        ppid=1,
        argv=["sshd: /usr/sbin/sshd -D -o MaxSessions=100"],
    )
    write_fake_process(
        proc,
        57,
        57,
        comm="bash",
        ppid=1,
        argv=[
            "bash",
            "/home/user/.mngr/commands/activity_watcher.sh",
            "/home/user/.mngr",
        ],
    )
    write_fake_process(
        proc, 9124, 9124, comm="ssh-agent", ppid=1, argv=["/usr/bin/ssh-agent", "-s"]
    )
    write_fake_process(
        proc, 300, 300, comm="bash", ppid=1, argv=_activity_loop("agent-main", "Main")
    )
    write_fake_process(
        proc, 301, 301, comm="bash", ppid=1, argv=_activity_loop("agent-shed", "trip")
    )
    write_fake_process(
        proc, 302, 302, comm="bash", ppid=1, argv=_activity_loop("agent-gone", "old")
    )
    # The tmux server every session runs in, whose command line is the start of the agent that forked it.
    write_fake_process(
        proc,
        303,
        303,
        comm="tmux: server",
        ppid=1,
        argv=[
            "tmux",
            "new-session",
            "-d",
            "-s",
            "minds-old",
            "bash -c 'source /home/user/.mngr/agents/agent-gone/env; exec bash'",
        ],
    )


def test_only_what_outlived_its_agent_or_nothing_accounts_for_is_left_behind(
    tmp_path: Path,
) -> None:
    proc = tmp_path / "proc"
    _write_workspace(proc)
    # A dev server an agent started and that was handed to pid 1, carrying the agent's id in its environment.
    write_fake_process(
        proc,
        400,
        400,
        comm="node",
        ppid=1,
        argv=["node", "server.js"],
        environ={"MNGR_AGENT_ID": "agent-gone"},
    )
    write_fake_process(
        proc,
        401,
        401,
        comm="mngr",
        ppid=1,
        argv=["/usr/bin/python3", "-m", "mngr", "observe"],
    )

    leftovers = find_leftovers(
        read_process_facts(proc),
        running_agent_ids={"agent-main"},
        ended_agent_ids={"agent-shed"},
        listed_chat_ids=set(),
    )

    # The running agent's loop is its own, and the ended agent's goes when it is cleaned up.
    assert leftovers == [
        # A long command line is cut to fit a summary line.
        Leftover(
            302,
            " ".join(_activity_loop("agent-gone", "old"))[:97] + "...",
            "agent-gone",
        ),
        Leftover(400, "node server.js", "agent-gone"),
        Leftover(401, "/usr/bin/python3 -m mngr observe", None),
    ]


def test_without_knowing_which_agents_run_a_process_that_names_one_is_not_judged(
    tmp_path: Path,
) -> None:
    proc = tmp_path / "proc"
    _write_workspace(proc)

    assert (
        find_leftovers(
            read_process_facts(proc),
            running_agent_ids=None,
            ended_agent_ids=set(),
            listed_chat_ids=set(),
        )
        == []
    )


def test_a_zombie_is_named_with_the_parent_that_never_collected_it(
    tmp_path: Path,
) -> None:
    proc = tmp_path / "proc"
    _write_workspace(proc)
    write_fake_process(
        proc,
        500,
        500,
        comm="python3",
        ppid=1,
        argv=["python3", "-m", "browser.service"],
    )
    write_fake_process(proc, 501, 501, comm="pulseaudio", ppid=500, state="Z", argv=[])
    # A zombie is never counted as a process left running.
    write_fake_process(proc, 502, 502, comm="Xvfb", ppid=1, state="Z", argv=[])

    facts = read_process_facts(proc)

    assert find_zombies(facts) == [
        Zombie(501, "pulseaudio", 500, "python3 -m browser.service"),
        Zombie(502, "Xvfb", 1, "sh -c tail -f /dev/null & wait"),
    ]
    assert [
        leftover.pid
        for leftover in find_leftovers(facts, {"agent-main"}, {"agent-shed"}, set())
    ] == [302, 500]


def _runner_argv(chat_id: str, agent_id: str) -> list[str]:
    return [
        "/var/cache/user/venvs/w/bin/python3",
        "/mngr-vol/home/workspace/system/scripts/workspace_bare_scripts/run_in_background.py",
        "--foreground",
        "--chat-id",
        chat_id,
        "--description",
        "Wait 30 minutes",
        "--agent-id",
        agent_id,
        "--",
        "sleep",
        "1800",
    ]


def test_a_background_commands_runner_is_left_behind_only_once_its_chat_is_gone(
    tmp_path: Path,
) -> None:
    proc = tmp_path / "proc"
    _write_workspace(proc)
    # Its chat runs, its chat is stopped (its runner holding the report until the chat runs again), and its chat
    # was destroyed. The runner carries the chat's id in its environment but not the agent's.
    for pid, chat in (
        (600, "chat-running"),
        (601, "chat-stopped"),
        (602, "chat-destroyed"),
    ):
        write_fake_process(
            proc,
            pid,
            pid,
            comm="python3",
            ppid=1,
            argv=_runner_argv(chat, f"agent-of-{chat}"),
            environ={"MINDS_CHAT_ID": chat},
        )
    facts = read_process_facts(proc)

    leftovers = find_leftovers(
        facts,
        running_agent_ids={"agent-main", "agent-of-chat-running"},
        ended_agent_ids=set(),
        listed_chat_ids={"chat-running", "chat-stopped"},
    )
    unknown = find_leftovers(
        facts, running_agent_ids=None, ended_agent_ids=set(), listed_chat_ids=set()
    )

    assert [
        (leftover.pid, leftover.agent_id)
        for leftover in leftovers
        if leftover.pid >= 600
    ] == [(602, "agent-of-chat-destroyed")]
    assert [leftover.pid for leftover in unknown if leftover.pid >= 600] == []


def test_a_command_line_spread_over_lines_is_named_on_one(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    _write_workspace(proc)
    write_fake_process(
        proc,
        700,
        700,
        comm="python3",
        ppid=1,
        argv=["python3", "-c", "\nimport os\nos.pause()"],
    )

    [leftover] = [
        leftover
        for leftover in find_leftovers(
            read_process_facts(proc), {"agent-main"}, set(), set()
        )
        if leftover.pid == 700
    ]

    assert leftover.command == "python3 -c import os os.pause()"
