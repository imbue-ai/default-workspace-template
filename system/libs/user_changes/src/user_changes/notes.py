"""The note on each commit that says, in plain English, what changed for the user (the Changes spec, section 3),
and reading and writing those notes on the notes ref.

The notes ref is a setting: ``USER_CHANGES_NOTES_REF`` overrides the default ``refs/notes/user-changes``, so a
trial run or a background worker never writes into the live notes. Every function here takes the ref explicitly.
"""

import json
import os
import uuid
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import Field, ValidationError

from user_changes.errors import HumanNoteError, NoteWriteRaceError
from user_changes.git import run_git, run_git_bytes, run_git_status

DEFAULT_NOTES_REF: Final[str] = "refs/notes/user-changes"
NOTES_REF_ENV_VAR: Final[str] = "USER_CHANGES_NOTES_REF"
NOTE_VERSION: Final[int] = 1
OWNER_KEY: Final[str] = "owner"
# Where the workspace keeps the account snapshot the shell writes, holding the owner's account id.
PROFILE_SNAPSHOT_PATH: Final[str] = "data/.state/profile/account.json"
_LOCAL_ACCOUNT_ID: Final[str] = "local"
STUDIO_APP_ID: Final[str] = "studio"
_WRITE_ATTEMPTS: Final[int] = 20
ZERO_OID: Final[str] = "0" * 40


def notes_ref_from_environment(environ: Mapping[str, str] | None = None) -> str:
    """The notes ref this process reads and writes: the setting, else the live default."""
    source = os.environ if environ is None else environ
    return source.get(NOTES_REF_ENV_VAR, "").strip() or DEFAULT_NOTES_REF


class NoteSource(StrEnum):
    AGENT = "agent"
    HUMAN = "human"


class NoteEntry(FrozenModel):
    """What one commit changed under one app, skill, or Studio as a whole."""

    app: str = Field(description="app:<name>, skill:<name>, or studio")
    app_name: str = Field(
        description="The app's display name when the note was written"
    )
    show: bool = Field(
        description="Whether a non-technical user would ever care to read this"
    )
    text: str = Field(
        description="One plain-English sentence; empty for a hidden change nobody described"
    )


class Requester(FrozenModel):
    """Who asked for the change."""

    id: str = Field(
        description="Their participant key: owner, user:<account id>, or agent:<id>"
    )
    name: str = Field(description="Their display name at the time")


class ChangeNote(FrozenModel):
    """The whole note on one commit."""

    version: int = Field(default=NOTE_VERSION)
    entries: tuple[NoteEntry, ...] = Field(
        description="One per app the commit changed; empty for nothing to show"
    )
    requested_by: Requester = Field(description="Who asked for the change")
    source: NoteSource = Field(
        description="Who wrote the note: an agent, or a person through the app"
    )


def owner_requester(name: str = "the owner") -> Requester:
    return Requester(id=OWNER_KEY, name=name)


def primary_checkout_of(repo: Path) -> Path:
    """The workspace's primary checkout, which holds its data folder; the same path from any worktree."""
    return Path(
        run_git(
            repo, ["rev-parse", "--path-format=absolute", "--git-common-dir"]
        ).strip()
    ).parent


def owner_account_key(workspace_root: Path) -> str | None:
    """The owner's account as a participant key (``user:<id>``), or None before the shell has recorded one.

    The chat records the owner's messages under this key once they are signed in, and a request through the
    sharing gateway names it too, so it is the same person as ``owner``.
    """
    try:
        data = json.loads(
            (workspace_root / PROFILE_SNAPSHOT_PATH).read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return None
    owner_id = data.get("owner_user_id") if isinstance(data, dict) else None
    if not isinstance(owner_id, str) or owner_id in ("", _LOCAL_ACCOUNT_ID):
        return None
    return f"user:{owner_id}"


def as_owner_when_owner_account(
    requester: Requester, owner_account: str | None
) -> Requester:
    """The requester, keyed ``owner`` when it is the owner under their account key."""
    if owner_account is not None and requester.id == owner_account:
        return Requester(id=OWNER_KEY, name=requester.name)
    return requester


def parse_note(raw: str) -> ChangeNote | None:
    """The note a blob holds; None, with a logged warning, for one that is malformed or of an unknown version."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.warning("Skipped a change note that is not JSON: {}", e)
        return None
    if not isinstance(data, dict) or data.get("version") != NOTE_VERSION:
        logger.warning("Skipped a change note of an unknown version: {!r}", raw[:200])
        return None
    try:
        return ChangeNote.model_validate(data)
    except ValidationError as e:
        logger.warning("Skipped a malformed change note: {}", e)
        return None


def serialize_note(note: ChangeNote) -> str:
    return json.dumps(note.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"


def read_all_notes(repo: Path, notes_ref: str) -> dict[str, ChangeNote | None]:
    """Every note on the ref, by commit id, read in one pass; a malformed note maps to None."""
    code, listing, _err = run_git_status(repo, ["notes", "--ref", notes_ref, "list"])
    if code != 0 or not listing.strip():
        return {}
    pairs = [line.split() for line in listing.splitlines() if line.strip()]
    output = run_git_bytes(
        repo,
        ["cat-file", "--batch"],
        "".join(f"{blob}\n" for blob, _commit in pairs).encode(),
    )
    notes: dict[str, ChangeNote | None] = {}
    position = 0
    for _blob, commit in pairs:
        header_end = output.index(b"\n", position)
        size = int(output[position:header_end].split()[2])
        body = output[header_end + 1 : header_end + 1 + size]
        notes[commit] = parse_note(body.decode("utf-8", errors="replace"))
        position = header_end + 1 + size + 1
    return notes


def read_note(repo: Path, notes_ref: str, commit: str) -> ChangeNote | None:
    """The note on one commit; None when it has none or it does not parse."""
    code, raw, _err = run_git_status(
        repo, ["notes", "--ref", notes_ref, "show", commit]
    )
    if code != 0:
        return None
    return parse_note(raw)


def has_note(repo: Path, notes_ref: str, commit: str) -> bool:
    code, _out, _err = run_git_status(
        repo, ["notes", "--ref", notes_ref, "show", commit]
    )
    return code == 0


def write_note(repo: Path, notes_ref: str, commit: str, note: ChangeNote) -> bool:
    """Write ``note`` on ``commit``, replacing any note there; answers whether anything changed.

    Idempotent: the same note written twice changes nothing. An agent's note never replaces a person's
    (HumanNoteError). Two writers at once race only on the notes ref; the loser retries.
    """
    existing_raw_code, existing_raw, _err = run_git_status(
        repo, ["notes", "--ref", notes_ref, "show", commit]
    )
    serialized = serialize_note(note)
    if existing_raw_code == 0:
        if existing_raw == serialized:
            return False
        existing = parse_note(existing_raw)
        if (
            note.source == NoteSource.AGENT
            and existing is not None
            and existing.source == NoteSource.HUMAN
        ):
            raise HumanNoteError(
                f"The note on {commit[:12]} was edited by a person; an agent may not replace it."
            )
    # ``git notes add`` replaces the ref without checking what it was, so two writers at once would lose a note.
    # Each attempt writes on a private copy of the ref and moves the real ref only if nobody moved it meanwhile.
    for _attempt in range(_WRITE_ATTEMPTS):
        code, old_tip, _err = run_git_status(
            repo, ["rev-parse", "--verify", "--quiet", notes_ref]
        )
        old_tip = old_tip.strip() if code == 0 else ZERO_OID
        scratch_ref = f"refs/notes/user-changes-write-{uuid.uuid4().hex}"
        try:
            if old_tip != ZERO_OID:
                run_git(repo, ["update-ref", scratch_ref, old_tip])
            run_git(
                repo,
                ["notes", "--ref", scratch_ref, "add", "-f", "-F", "-", commit],
                stdin=serialized,
            )
            new_tip = run_git(repo, ["rev-parse", scratch_ref]).strip()
            swap_code, _out, swap_err = run_git_status(
                repo, ["update-ref", notes_ref, new_tip, old_tip]
            )
        finally:
            run_git_status(repo, ["update-ref", "-d", scratch_ref])
        if swap_code == 0:
            return True
        logger.debug(
            "The notes ref moved while writing {} ({}); retrying",
            commit[:12],
            swap_err.strip(),
        )
    raise NoteWriteRaceError(
        f"Writing the note on {commit[:12]} kept racing another writer."
    )
