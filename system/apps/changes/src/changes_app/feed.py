"""Turning the history into the rows Changes shows (the Changes spec, sections 3 and 5), relative to the viewer.

A commit with a note gives one row per entry, under the entry's app, hidden when the entry says so. A commit with no
note (or a note that does not read) gives a hidden row under each app its files belong to, showing the commit's
first line. A note with no entries gives no rows. Who asked reads "you" when the request is the viewer's own: the
owner's under either of the owner's keys, anyone else's by their key.
"""

from collections.abc import Sequence

from changes_app.data_types import AppRow
from changes_app.data_types import Asker
from changes_app.data_types import ChangeRow
from user_changes.apps import AppCatalog
from user_changes.history import ListedCommit
from user_changes.notes import NoteSource
from user_changes.notes import OWNER_KEY
from user_changes.notes import Requester
from user_changes.notes import as_owner_when_owner_account
from user_changes.notes import owner_requester

YOU_LABEL = "you"


def asker_for(requester: Requester, viewer_key: str, is_owner: bool, owner_account: str | None = None) -> Asker:
    requester = as_owner_when_owner_account(requester, owner_account)
    is_viewer = requester.id == viewer_key or (is_owner and requester.id == OWNER_KEY)
    if is_viewer:
        return Asker(key=viewer_key, label=YOU_LABEL)
    return Asker(key=requester.id, label=requester.name)


def build_rows(
    listed: Sequence[ListedCommit], viewer_key: str, is_owner: bool, owner_account: str | None = None
) -> list[ChangeRow]:
    rows: list[ChangeRow] = []
    for item in listed:
        facts = item.facts
        note = item.note
        requester = note.requested_by if note is not None else owner_requester()
        asker = asker_for(requester, viewer_key, is_owner, owner_account)
        if note is None:
            for app_id in item.path_app_ids:
                rows.append(
                    ChangeRow(
                        change_id=f"{facts.commit}:{app_id}",
                        commit=facts.commit,
                        app_id=app_id,
                        at=facts.authored_at,
                        text=facts.subject,
                        sentence="",
                        is_hidden=True,
                        asker=asker,
                        is_edited=False,
                    )
                )
            continue
        for entry in note.entries:
            rows.append(
                ChangeRow(
                    change_id=f"{facts.commit}:{entry.app}",
                    commit=facts.commit,
                    app_id=entry.app,
                    at=facts.authored_at,
                    text=entry.text if entry.text else facts.subject,
                    sentence=entry.text,
                    is_hidden=not entry.show,
                    asker=asker,
                    is_edited=note.source == NoteSource.HUMAN,
                )
            )
    return rows


def build_apps(listed: Sequence[ListedCommit], rows: Sequence[ChangeRow], catalog: AppCatalog) -> list[AppRow]:
    """Every app with at least one change, hidden ones included, under its current or recorded name."""
    recorded_names: dict[str, str] = {}
    for item in listed:
        if item.note is not None:
            for entry in item.note.entries:
                recorded_names.setdefault(entry.app, entry.app_name)
    newest: dict[str, int] = {}
    for row in rows:
        shown_at = row.at if not row.is_hidden else 0
        newest[row.app_id] = max(newest.get(row.app_id, 0), shown_at)
    apps: list[AppRow] = []
    for app_id, newest_at in newest.items():
        info = catalog.info(app_id, recorded_names.get(app_id))
        apps.append(
            AppRow(
                app_id=app_id,
                name=info.name,
                group=info.group.value,
                is_removed=info.is_removed,
                newest_at=newest_at,
                has_icon=info.icon_path is not None,
            )
        )
    return apps
