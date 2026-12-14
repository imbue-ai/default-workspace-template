"""Putting the workspace's running agents onto what an update installed.

An agent's harness process loads its binary, its extensions and some of its config once, when
it starts, so an update that changes one of them reaches a running agent only when that agent
is restarted. A restart keeps the conversation: each harness resumes its own session.

``restart_idle_agents`` asks the chat app to restart every running chat it lists, or only those
whose agent's mngr-written files the update's mngr would rewrite, other than the pass's own chat,
its worker, the chats the pass's resume started after the update landed, and rooms (whose agent
is the room's reader, not a harness), if that chat has ended its turn, and reports the ones the
chat app left running because they were busy. ``start_self_restart`` detaches a helper
(``restart_self_when_idle``) that restarts the pass's own chat once its last turn ends and sends
it a note to confirm the restart to the user (or, when the restart does not happen, a note
saying so).

Every restart is the chat app's interrupt route with ``only_if_idle``: the chat app knows which
agent a chat runs on and what it is doing, decides at the moment of the restart, and refuses
one during a handoff. The route is posted to directly, never through ``mngr``, which would
check none of that. Unless the update's agent upgrade is off, each restart also asks the route
to upgrade the agent's mngr-written files while it is down. These run only after a successful
apply, so the chat app is the release's.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TypedDict

from update_self_skill.run_in_background import (
    AGENT_ID_ENV,
    messenger_argv,
    wrap_background_task_report,
)
from update_self_skill.update_chat_pause import UPDATE_WORKER_NAME
from update_self_skill.update_probes import registry_app_url
from update_self_skill.update_runtime import HttpClient, Runner

CHAT_APP_NAME = "chat"
CHATS_PATH = "/api/chats"

SELF_RESTART_DIR_REL = Path("data") / ".tasks" / "update-self" / "self-restart"
SELF_RESTART_NOTE_NAME = "note.md"
SELF_RESTART_FAILURE_NOTE_NAME = "failure-note.md"
SELF_RESTART_LOG_NAME = "helper.log"

# Cross-layer contract with the chat app (its chat list's ``ChatStatus``, ``ChatKind`` and active
# agent, and its interrupt route's ``InterruptAgentRequest``, ``AgentFilesInterruptResponse`` and 409
# answers). A ``system/apps/chat`` server test runs ``restart_idle_agents`` against the real app, so
# it fails when these drift from it.
STOPPED_CHAT_STATUS = "stopped"
# A chat whose agent died mid-turn and has not been resumed; a restart would drop its offer to resume.
INTERRUPTED_CHAT_STATUS = "interrupted"
ROOM_CHAT_KIND = "room"
ACTIVE_AGENT_FIELD = "active_agent"
LABELS_FIELD = "labels"
RECURRENCE_ID_LABEL = "recurrence_id"
INTERRUPT_IF_IDLE_REQUEST: Mapping[str, object] = {"only_if_idle": True}
UPGRADE_AGENT_FILES_FIELD = "upgrade_agent_files"
AGENT_FILES_FIELD = "agent_files"
AGENT_FILES_DETAIL_FIELD = "agent_files_detail"
AGENT_FILES_UNSUPPORTED = "unsupported"
AGENT_FILES_FAILED = "failed"
BUSY_WITH_FIELD = "busy_with"
# What the chat app's 409 for a chat mid-handoff carries instead of ``BUSY_WITH_FIELD``.
HANDOFF_PHASE_FIELD = "phase"

# How long the chat list is retried while the chat app is unreachable or not ready: the apply
# has just restarted it.
CHAT_LIST_RETRY_WINDOW_SECONDS = 60.0
CHAT_LIST_RETRY_INTERVAL_SECONDS = 2.0
CHAT_LIST_REQUEST_TIMEOUT_SECONDS = 10.0

# The interrupt route answers once its restart, and the upgrade of the agent's files it was asked
# for, have finished.
INTERRUPT_REQUEST_TIMEOUT_SECONDS = 240.0
MESSAGE_CHAT_TIMEOUT_SECONDS = 180.0

# How long the self-restart helper waits for the pass's last turn to end.
SELF_RESTART_DEADLINE_SECONDS = 30 * 60.0
SELF_RESTART_POLL_SECONDS = 5.0


class ChatListUnavailableError(Exception):
    """The chat app could not give its chat list within the retry window."""


@dataclass(frozen=True)
class ListedChat:
    """One chat from the chat app's list, as much of it as choosing what to restart reads."""

    chat_id: str
    name: str
    title: str
    # The chat app's status for the chat (its ``ChatStatus`` wire value).
    status: str
    # What the chat is (its ``ChatKind`` wire value): an agent chat, or a room.
    kind: str
    # The id of the agent the chat runs on; empty when the list names none.
    agent_id: str
    # The recurrence that agent belongs to (its ``recurrence_id`` label); empty when it carries none.
    recurrence_id: str


@dataclass(frozen=True)
class AnotherRecurrence:
    """The chat a self-restart waits on now runs another recurrence than the lead that started it: a later
    update's."""

    recurrence_id: str


class InterruptVerdict(Enum):
    RESTARTED = "restarted"
    BUSY = "busy"
    GONE = "gone"
    FAILED = "failed"


@dataclass(frozen=True)
class InterruptOutcome:
    verdict: InterruptVerdict
    # What a busy chat is doing, or why the restart failed; empty otherwise.
    detail: str
    # What a restart asked to upgrade the agent's files did with them (the route's ``agent_files``); empty otherwise.
    agent_files: str = ""
    # Why it left them as they were; empty otherwise.
    agent_files_detail: str = ""


class RestartReport(TypedDict):
    """What ``restart-agents`` prints: the chats by what happened to each, and whether the pass's own chat is
    out of date."""

    restarted: list[dict[str, str]]
    left_running: list[dict[str, str]]
    failed: list[dict[str, str]]
    # Restarted, but on the files the agent had: the upgrade of its files failed (``detail`` says how).
    not_updated: list[dict[str, str]]
    # Whether the update's mngr would rewrite the files of the agent the pass's own chat runs on.
    own_chat_out_of_date: bool


def parse_chat_list(answer_text: str) -> list[ListedChat]:
    """The chats in a ``GET /api/chats`` answer; raises ``ValueError`` for one of another shape."""
    body = json.loads(answer_text)
    raw_chats = body.get("chats") if isinstance(body, dict) else None
    if not isinstance(raw_chats, list):
        raise ValueError("the chat list answer carries no `chats` list")
    chats: list[ListedChat] = []
    for raw in raw_chats:
        chat_id = raw.get("chat_id") if isinstance(raw, dict) else None
        if not isinstance(chat_id, str) or not chat_id:
            raise ValueError(f"a chat in the list has no id: {raw!r}")
        active_agent = raw.get(ACTIVE_AGENT_FIELD)
        labels = raw.get(LABELS_FIELD)
        chats.append(
            ListedChat(
                chat_id=chat_id,
                name=str(raw.get("name") or ""),
                title=str(raw.get("title") or raw.get("name") or chat_id),
                status=str(raw.get("status") or ""),
                kind=str(raw.get("kind") or ""),
                agent_id=str(active_agent.get("agent_id") or "")
                if isinstance(active_agent, dict)
                else "",
                recurrence_id=str(labels.get(RECURRENCE_ID_LABEL) or "")
                if isinstance(labels, dict)
                else "",
            )
        )
    return chats


def fetch_chat_list(
    repo_root: Path,
    http: HttpClient,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> list[ListedChat]:
    """The chat app's chat list, retried while the app is unregistered, unreachable or not ready."""
    started_at = monotonic()
    last_problem = "the chat app has no row in the app registry"
    while True:
        base_url = registry_app_url(repo_root, CHAT_APP_NAME)
        if base_url is not None:
            page = http.get_page(
                f"{base_url.rstrip('/')}{CHATS_PATH}", CHAT_LIST_REQUEST_TIMEOUT_SECONDS
            )
            if page is not None and page.status == 200:
                try:
                    return parse_chat_list(page.body)
                except ValueError as exc:
                    raise ChatListUnavailableError(
                        f"the chat app's chat list did not parse: {exc}"
                    ) from exc
            last_problem = (
                f"the chat app at {base_url} did not answer"
                if page is None
                else f"the chat app answered HTTP {page.status}"
            )
        if monotonic() - started_at >= CHAT_LIST_RETRY_WINDOW_SECONDS:
            raise ChatListUnavailableError(last_problem)
        sleep(CHAT_LIST_RETRY_INTERVAL_SECONDS)


def interrupt_if_idle(
    repo_root: Path, chat_id: str, http: HttpClient, is_agent_files_upgrade_asked: bool
) -> InterruptOutcome:
    """Ask the chat app to restart ``chat_id`` only if it has ended its turn, upgrading its agent's files
    while it is down when ``is_agent_files_upgrade_asked``, and report what it did."""
    base_url = registry_app_url(repo_root, CHAT_APP_NAME)
    if base_url is None:
        return InterruptOutcome(
            InterruptVerdict.FAILED, "the chat app has no row in the app registry"
        )
    page = http.post_json(
        f"{base_url.rstrip('/')}{CHATS_PATH}/{chat_id}/interrupt",
        {**INTERRUPT_IF_IDLE_REQUEST, UPGRADE_AGENT_FILES_FIELD: True}
        if is_agent_files_upgrade_asked
        else INTERRUPT_IF_IDLE_REQUEST,
        INTERRUPT_REQUEST_TIMEOUT_SECONDS,
    )
    if page is None:
        return InterruptOutcome(
            InterruptVerdict.FAILED, f"the chat app at {base_url} did not answer"
        )
    if page.status == 404:
        return InterruptOutcome(InterruptVerdict.GONE, "")
    try:
        body = json.loads(page.body)
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    if 200 <= page.status < 300:
        return InterruptOutcome(
            InterruptVerdict.RESTARTED,
            "",
            agent_files=str(body.get(AGENT_FILES_FIELD) or ""),
            agent_files_detail=str(body.get(AGENT_FILES_DETAIL_FIELD) or ""),
        )
    if page.status == 409:
        if HANDOFF_PHASE_FIELD in body:
            return InterruptOutcome(InterruptVerdict.BUSY, "switching to another agent")
        return InterruptOutcome(
            InterruptVerdict.BUSY, str(body.get(BUSY_WITH_FIELD) or "working")
        )
    return InterruptOutcome(
        InterruptVerdict.FAILED,
        str(body.get("detail") or f"the chat app answered HTTP {page.status}"),
    )


def restart_idle_agents(
    repo_root: Path,
    own_chat_id: str,
    started_after_landing: Collection[str],
    http: HttpClient,
    is_only_out_of_date: bool,
    # Which of the agent ids it is given are out of date; None when the update's agent upgrade is off.
    out_of_date_agents: Callable[[Sequence[str]], Collection[str]] | None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> RestartReport:
    """Restart each idle chat but the pass's, its worker's, rooms and interrupted ones, with ``is_only_out_of_date`` only out-of-date ones; the report."""
    report: RestartReport = {
        "restarted": [],
        "left_running": [],
        "failed": [],
        "not_updated": [],
        "own_chat_out_of_date": False,
    }
    if is_only_out_of_date and out_of_date_agents is None:
        return report
    chats = fetch_chat_list(repo_root, http, monotonic, sleep)
    candidates = [
        chat
        for chat in chats
        if chat.chat_id != own_chat_id
        and chat.name != UPDATE_WORKER_NAME
        and chat.status not in (STOPPED_CHAT_STATUS, INTERRUPTED_CHAT_STATUS)
        and chat.kind != ROOM_CHAT_KIND
        and chat.chat_id not in started_after_landing
    ]
    own_agent_ids = [
        chat.agent_id for chat in chats if chat.chat_id == own_chat_id and chat.agent_id
    ]
    asked_agent_ids = [
        *own_agent_ids,
        *(
            chat.agent_id
            for chat in candidates
            if is_only_out_of_date and chat.agent_id
        ),
    ]
    out_of_date = (
        set(out_of_date_agents(asked_agent_ids))
        if out_of_date_agents is not None and asked_agent_ids
        else set()
    )
    report["own_chat_out_of_date"] = any(
        agent_id in out_of_date for agent_id in own_agent_ids
    )
    for chat in candidates:
        if is_only_out_of_date and chat.agent_id not in out_of_date:
            continue
        outcome = interrupt_if_idle(
            repo_root, chat.chat_id, http, out_of_date_agents is not None
        )
        entry = {"chat_id": chat.chat_id, "title": chat.title}
        match outcome.verdict:
            case InterruptVerdict.RESTARTED:
                report["restarted"].append(entry)
                _note_agent_files(report, entry, outcome)
            case InterruptVerdict.BUSY:
                report["left_running"].append({**entry, "busy_with": outcome.detail})
            case InterruptVerdict.FAILED:
                report["failed"].append({**entry, "detail": outcome.detail})
            case InterruptVerdict.GONE:
                pass
    return report


def _note_agent_files(
    report: RestartReport, entry: Mapping[str, str], outcome: InterruptOutcome
) -> None:
    """Put a restarted chat whose agent's files were not upgraded under ``not_updated``; one whose agent mngr
    cannot upgrade is only told on stderr."""
    if outcome.agent_files == AGENT_FILES_FAILED:
        report["not_updated"].append({**entry, "detail": outcome.agent_files_detail})
    elif outcome.agent_files == AGENT_FILES_UNSUPPORTED:
        print(
            f"agent upgrade: skipped {entry['title']}: {outcome.agent_files_detail}",
            file=sys.stderr,
        )


def read_restart_report(path: Path) -> RestartReport | None:
    """What ``restart-agents`` printed into ``path``; None when it printed no report (it failed)."""
    try:
        report = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return None
    return report if isinstance(report, dict) else None


def compose_self_restart_note(reason: str, restart_report: RestartReport | None) -> str:
    """The note the pass's own chat gets once it is back: all of it for the agent, one line for the user.

    It stands on its own, because a harness that cannot resume the old session starts a new
    one, and then the note is all the agent knows about the update.
    """
    lines = [
        "The update of this workspace has finished, and this chat was restarted so it runs on "
        f"what the update installed: {' '.join(reason.split()).rstrip('.')}.",
        "Check that the restart took, with the harness's own version command where it has one "
        "(for example `claude --version`), then tell the user in one or two plain sentences that "
        "the update is complete and this chat is running on the new version.",
        "If you do not remember the update, the earlier conversation could not be resumed: say "
        "so plainly, and do not guess at what was said before.",
    ]
    restart_command = "`python3 system/scripts/message_chat.py <chat-id> --interrupt`"
    if restart_report is None:
        lines.append(
            "Restarting the workspace's other chats did not run, so they may all still be on the "
            "previous version. Tell the user, and offer to restart the idle ones now (`python3 "
            "data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py "
            "restart-agents`, the staged copy the pass ran from); do not run it without a yes."
        )
    else:
        not_restarted = [
            *restart_report.get("left_running", []),
            *restart_report.get("failed", []),
        ]
        if not_restarted:
            names = ", ".join(
                f'"{chat["title"]}" ({chat["chat_id"]})' for chat in not_restarted
            )
            lines.append(
                f"These were not restarted and are still running the previous version: {names}. "
                f"Ask the user whether to interrupt and restart them now ({restart_command}); "
                "do not restart them without a yes."
            )
    return wrap_background_task_report(
        "Restarted to finish the update", "\n\n".join(lines)
    )


def compose_self_restart_failure_note(problem: str) -> str:
    """The note the pass's own chat gets when its restart did not happen, so the user is not
    left believing the results message's promise that it would."""
    body = "\n\n".join(
        [
            "This chat was to restart after the update of this workspace, but it was not "
            f"restarted: {problem}.",
            "Tell the user in one or two plain sentences that the update is complete but this chat "
            "is still running the previous version, and that choosing Stop agent in this chat's "
            "model menu, then sending it any message, brings it back on the new one (its "
            "conversation carries over).",
        ]
    )
    return wrap_background_task_report(
        "The restart after the update did not happen", body
    )


def start_self_restart(
    repo_root: Path,
    note: str,
    environ: Mapping[str, str],
    helper_argv: Sequence[str],
) -> Path:
    """Write the note and detach the helper, run as ``helper_argv``, that restarts the chat it names
    once its turn ends; the note's path.

    The helper leads a session of its own with no stdio shared with the caller, and has no
    agent id in its environment: the restart it performs kills every process carrying the
    chat's agent id, and the helper has to outlive that to send the note.
    """
    work_dir = repo_root / SELF_RESTART_DIR_REL
    work_dir.mkdir(parents=True, exist_ok=True)
    note_path = work_dir / SELF_RESTART_NOTE_NAME
    note_path.write_text(note)
    with (work_dir / SELF_RESTART_LOG_NAME).open("ab") as helper_log:
        subprocess.Popen(
            list(helper_argv),
            cwd=repo_root,
            env={key: value for key, value in environ.items() if key != AGENT_ID_ENV},
            stdin=subprocess.DEVNULL,
            stdout=helper_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return note_path


def _send_note(
    repo_root: Path, chat_id: str, note_path: Path, runner: Runner
) -> str | None:
    """Send one note through the chat messenger; None when it was sent, else what went wrong."""
    try:
        result = runner.run(
            messenger_argv(repo_root, chat_id, note_path),
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=MESSAGE_CHAT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return f"it did not finish within {MESSAGE_CHAT_TIMEOUT_SECONDS:g}s"
    except OSError as exc:
        return f"it could not be run: {exc}"
    if result.returncode != 0:
        return (result.stderr or "").strip() or f"exit code {result.returncode}"
    return None


def restart_when_idle(
    repo_root: Path,
    chat_id: str,
    http: HttpClient,
    is_agent_files_upgrade_asked: bool,
    recurrence_id: str | None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> InterruptOutcome | AnotherRecurrence | str:
    """Keep asking the chat app to restart ``chat_id`` if idle until it does; its answer once it has,
    the recurrence it runs once that is not ``recurrence_id``, else why it never did.

    A busy chat and a chat app that cannot answer right now are both asked again; only a chat
    that no longer exists, another recurrence, or the deadline, ends the wait.
    """
    started_at = monotonic()
    while True:
        outcome = _interrupt_if_idle_in_recurrence(
            repo_root,
            chat_id,
            http,
            is_agent_files_upgrade_asked,
            recurrence_id,
            monotonic,
            sleep,
        )
        if isinstance(outcome, AnotherRecurrence):
            return outcome
        match outcome.verdict:
            case InterruptVerdict.RESTARTED:
                return outcome
            case InterruptVerdict.GONE:
                return "the chat no longer exists"
            case InterruptVerdict.BUSY | InterruptVerdict.FAILED:
                pass
        if monotonic() - started_at >= SELF_RESTART_DEADLINE_SECONDS:
            return (
                f"it was still {outcome.detail} after {SELF_RESTART_DEADLINE_SECONDS / 60:g} minutes"
                if outcome.verdict is InterruptVerdict.BUSY
                else f"the restart kept failing ({outcome.detail})"
            )
        sleep(SELF_RESTART_POLL_SECONDS)


def _interrupt_if_idle_in_recurrence(
    repo_root: Path,
    chat_id: str,
    http: HttpClient,
    is_agent_files_upgrade_asked: bool,
    recurrence_id: str | None,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> InterruptOutcome | AnotherRecurrence:
    """``interrupt_if_idle``, unless ``chat_id``'s active agent carries another recurrence id than
    ``recurrence_id``: then that recurrence, and the chat app is asked nothing."""
    if recurrence_id:
        try:
            chats = fetch_chat_list(repo_root, http, monotonic, sleep)
        except ChatListUnavailableError as exc:
            return InterruptOutcome(InterruptVerdict.FAILED, str(exc))
        reported = next(
            (chat.recurrence_id for chat in chats if chat.chat_id == chat_id), ""
        )
        if reported and reported != recurrence_id:
            return AnotherRecurrence(reported)
    # CLEANUP: once the oldest release the app updates in place starts every agent of a recurring chat with
    # its recurrence id, an id on one side alone means another recurrence, and the chat is restarted
    # unmatched only when neither side has one (a pass outside a recurring chat).
    return interrupt_if_idle(repo_root, chat_id, http, is_agent_files_upgrade_asked)


def restart_self_when_idle(
    repo_root: Path,
    chat_id: str,
    http: HttpClient,
    runner: Runner,
    is_agent_files_upgrade_asked: bool,
    recurrence_id: str | None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """The detached helper's work: restart the chat once its turn has ended, then send it the note.

    A restart that does not happen is told to the chat instead, in a note of its own. Agent files
    the restart did not upgrade are only logged. A chat that runs another recurrence than
    ``recurrence_id``, the one the lead that started the helper belongs to, is a later update's,
    and is left alone, told nothing.
    """
    _log(f"Waiting for chat {chat_id} to end its turn")
    work_dir = repo_root / SELF_RESTART_DIR_REL
    restart = restart_when_idle(
        repo_root,
        chat_id,
        http,
        is_agent_files_upgrade_asked,
        recurrence_id,
        monotonic,
        sleep,
    )
    if isinstance(restart, AnotherRecurrence):
        _log(
            f"Chat {chat_id} now runs {restart.recurrence_id}, not {recurrence_id}; left it alone"
        )
        return 0
    if isinstance(restart, InterruptOutcome):
        if restart.agent_files in (AGENT_FILES_FAILED, AGENT_FILES_UNSUPPORTED):
            _log(
                f"Chat {chat_id}'s agent files were not upgraded ({restart.agent_files}): "
                f"{restart.agent_files_detail}"
            )
        note_problem = _send_note(
            repo_root, chat_id, work_dir / SELF_RESTART_NOTE_NAME, runner
        )
        if note_problem is not None:
            _log(
                f"Restarted chat {chat_id}, but sending it the note failed: {note_problem}"
            )
            return 1
        _log(f"Restarted chat {chat_id} and sent it the note")
        return 0
    _log(f"Chat {chat_id} was not restarted: {restart}")
    failure_note_path = work_dir / SELF_RESTART_FAILURE_NOTE_NAME
    work_dir.mkdir(parents=True, exist_ok=True)
    failure_note_path.write_text(compose_self_restart_failure_note(restart))
    send_problem = _send_note(repo_root, chat_id, failure_note_path, runner)
    if send_problem is not None:
        _log(
            f"Telling chat {chat_id} its restart did not happen failed too: {send_problem}"
        )
    return 1


def _log(message: str) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    print(f"{stamp} {message}", flush=True)
