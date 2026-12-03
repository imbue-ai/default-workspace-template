"""The ``user-changes`` command: what an agent runs right after a commit to describe it for the user.

    user-changes note --show app:articles "You can now hide read articles, because you wanted a shorter list"
    user-changes note --show app:articles "..." --hide skill:article-aggregator
    user-changes note --nothing                 # looked at: nothing a user would notice
    user-changes note --commit abc123 --asked-by Sam --show app:recipes "..."
    user-changes missing                        # this agent's recent commits that still need a note
    user-changes apps                           # the ids a note may name

The notes ref is ``USER_CHANGES_NOTES_REF`` (default ``refs/notes/user-changes``).
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final

import click
from loguru import logger

from user_changes.apps import load_catalog
from user_changes.errors import UserChangesError
from user_changes.git import repo_root_of, resolve_commit, run_git
from user_changes.history import commits_missing_notes, current_host_id
from user_changes.notes import (
    ChangeNote,
    NoteEntry,
    NoteSource,
    as_owner_when_owner_account,
    notes_ref_from_environment,
    owner_account_key,
    primary_checkout_of,
    read_note,
    serialize_note,
    write_note,
)
from user_changes.requester import CHATS_DATA_PATH, look_up_requester

CHATS_DIR_ENV_VAR: Final[str] = "USER_CHANGES_CHATS_DIR"
OWNER_NAME_ENV_VAR: Final[str] = "USER_CHANGES_OWNER_NAME"
DEFAULT_OWNER_NAME: Final[str] = "the owner"
# A message sent within the commit's second still counts as before it (commit times have whole seconds).
_COMMIT_TIME_SLACK: Final[timedelta] = timedelta(seconds=1)
DEFAULT_TURN_WINDOW: Final[str] = "1 day ago"


def chats_dir_of(repo: Path) -> Path:
    """The chat app's per-chat data, in the primary checkout (a worktree has no data of its own)."""
    configured = os.environ.get(CHATS_DIR_ENV_VAR)
    if configured:
        return Path(configured)
    common = Path(
        run_git(
            repo, ["rev-parse", "--path-format=absolute", "--git-common-dir"]
        ).strip()
    )
    return common.parent / CHATS_DATA_PATH


def owner_name() -> str:
    return os.environ.get(OWNER_NAME_ENV_VAR, "").strip() or DEFAULT_OWNER_NAME


@click.group()
def main() -> None:
    """Describe the workspace's changes for the people who use it."""
    logger.remove()
    logger.add(sys.stderr, level=os.environ.get("USER_CHANGES_LOG_LEVEL", "WARNING"))


@main.command("note")
@click.option(
    "--commit",
    "revision",
    default="HEAD",
    show_default=True,
    help="The commit to describe.",
)
@click.option(
    "--show",
    "shown",
    type=(str, str),
    multiple=True,
    metavar="APP SENTENCE",
    help="An app a user would notice the change in, and one plain-English sentence about it (repeatable).",
)
@click.option(
    "--hide",
    "hidden",
    multiple=True,
    metavar="APP",
    help="An app the commit changed behind the scenes.",
)
@click.option(
    "--nothing",
    "is_nothing",
    is_flag=True,
    help="The commit changed nothing a user would notice anywhere.",
)
@click.option(
    "--asked-by",
    "asked_by",
    default=None,
    help="The name of who asked, when it was not the last message.",
)
def note_command(
    revision: str,
    shown: tuple[tuple[str, str], ...],
    hidden: tuple[str, ...],
    is_nothing: bool,
    asked_by: str | None,
) -> None:
    """Write the note on a commit (HEAD by default), replacing any note an agent wrote there before."""
    if is_nothing and (shown or hidden):
        raise click.UsageError("--nothing cannot be combined with --show or --hide.")
    if not (is_nothing or shown or hidden):
        raise click.UsageError(
            "Say what changed: --show APP SENTENCE, --hide APP, or --nothing."
        )
    repo = repo_root_of(Path.cwd())
    notes_ref = notes_ref_from_environment()
    try:
        catalog = load_catalog(repo)
        commit = resolve_commit(repo, revision)
        entries: list[NoteEntry] = []
        for app_id, text in shown:
            if not text.strip():
                raise click.UsageError(
                    f"The sentence for {app_id} is empty; use --hide {app_id} instead."
                )
            entries.append(
                NoteEntry(
                    app=app_id,
                    app_name=catalog.require(app_id).name,
                    show=True,
                    text=text.strip(),
                )
            )
        for app_id in hidden:
            entries.append(
                NoteEntry(
                    app=app_id,
                    app_name=catalog.require(app_id).name,
                    show=False,
                    text="",
                )
            )
        committed_at = datetime.fromtimestamp(
            int(run_git(repo, ["log", "-1", "--format=%ct", commit]).strip()),
            timezone.utc,
        )
        requester = as_owner_when_owner_account(
            look_up_requester(
                os.environ.get("MINDS_CHAT_ID"),
                chats_dir_of(repo),
                committed_at + _COMMIT_TIME_SLACK,
                asked_by,
                owner_name(),
            ),
            owner_account_key(primary_checkout_of(repo)),
        )
        note = ChangeNote(
            entries=tuple(entries), requested_by=requester, source=NoteSource.AGENT
        )
        is_changed = write_note(repo, notes_ref, commit, note)
    except UserChangesError as e:
        raise click.ClickException(str(e)) from e
    verb = "Wrote" if is_changed else "Unchanged:"
    click.echo(
        f"{verb} the note on {commit[:12]} ({notes_ref}), asked for by {requester.name}."
    )


@main.command("show")
@click.argument("revision", default="HEAD")
def show_command(revision: str) -> None:
    """Print the note on a commit."""
    repo = repo_root_of(Path.cwd())
    note = read_note(repo, notes_ref_from_environment(), resolve_commit(repo, revision))
    if note is None:
        click.echo("No note.")
        sys.exit(1)
    click.echo(serialize_note(note), nl=False)


@main.command("missing")
@click.option(
    "--since",
    default=DEFAULT_TURN_WINDOW,
    show_default=True,
    help="How far back to look.",
)
@click.option(
    "--agent", "agent_id", default=None, help="Whose commits (default: this agent's)."
)
def missing_command(since: str, agent_id: str | None) -> None:
    """List this agent's recent commits (and the ones its merges brought in) that need a note and have none."""
    repo = repo_root_of(Path.cwd())
    agent = agent_id or os.environ.get("MNGR_AGENT_ID", "")
    if not agent:
        raise click.UsageError("No agent: set MNGR_AGENT_ID or pass --agent.")
    missing = commits_missing_notes(
        repo,
        notes_ref_from_environment(),
        load_catalog(repo),
        agent,
        current_host_id(),
        since,
    )
    for facts in missing:
        click.echo(f"{facts.commit[:12]} {facts.subject}")


@main.command("apps")
def apps_command() -> None:
    """List the ids a note may name, with their display names."""
    catalog = load_catalog(repo_root_of(Path.cwd()))
    for app_id, info in sorted(catalog.apps.items()):
        click.echo(
            json.dumps({"app": app_id, "name": info.name, "group": info.group.value})
        )


NUDGE_WORKERS_ENV_VAR: Final[str] = "USER_CHANGES_NUDGE_WORKERS"
_NUDGED_FILENAME: Final[str] = "user_changes_nudged.json"


def nudge_text(missing: list[str]) -> str:
    """What the agent is told when it stops with commits that need a note."""
    listed = "\n".join(f"  {line}" for line in missing)
    return (
        "[changes] Before you stop: these commits change an app, a skill or Studio and have no note for the "
        "Changes app yet:\n"
        f"{listed}\n"
        'Write one for each with `uv run --no-sync user-changes note --commit <id> --show <app> "<sentence>"` '
        '(or --hide <app>, or --nothing), as AGENTS.md > "Describing each change for the user" says. '
        "Do not mention this to the user."
    )


def _nudged_path() -> Path:
    state_dir = os.environ.get("MNGR_AGENT_STATE_DIR")
    return (
        Path(state_dir) / _NUDGED_FILENAME
        if state_dir
        else Path("/tmp") / f"{_NUDGED_FILENAME}.{os.getuid()}"
    )


@main.command("stop-check")
@click.option("--harness", type=click.Choice(["claude", "codex", "pi"]), required=True)
def stop_check_command(harness: str) -> None:
    """The end-of-turn check every harness runs: name the commits of this turn that still need a note.

    Silent when nothing is missing, for a worker (workers write no notes), when the harness says this stop is
    already a continuation of a nudge, and when the same commits were already named once (so it never loops). It
    never fails the stop: any error is swallowed. Claude and Codex get a ``decision: block`` asking the agent to
    continue; Pi gets the text on stdout, which its extension hands back to the agent.
    """
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        event = json.loads(raw) if raw.strip() else {}
        if isinstance(event, dict) and event.get("stop_hook_active"):
            return
        if (
            os.environ.get("MNGR_AGENT_ROLE") == "worker"
            and os.environ.get(NUDGE_WORKERS_ENV_VAR) != "1"
        ):
            return
        agent = os.environ.get("MNGR_AGENT_ID", "")
        if not agent:
            return
        repo = repo_root_of(Path.cwd())
        missing = commits_missing_notes(
            repo,
            notes_ref_from_environment(),
            load_catalog(repo),
            agent,
            current_host_id(),
            DEFAULT_TURN_WINDOW,
        )
        lines = sorted(f"{facts.commit[:12]} {facts.subject}" for facts in missing)
        nudged_path = _nudged_path()
        try:
            already = json.loads(nudged_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            already = None
        if not lines or lines == already:
            return
        nudged_path.parent.mkdir(parents=True, exist_ok=True)
        nudged_path.write_text(json.dumps(lines), encoding="utf-8")
        text = nudge_text(lines)
    except (UserChangesError, OSError, ValueError) as e:
        logger.debug("The change-note stop check could not run: {}", e)
        return
    if harness == "pi":
        click.echo(text)
    else:
        click.echo(json.dumps({"decision": "block", "reason": text}))
