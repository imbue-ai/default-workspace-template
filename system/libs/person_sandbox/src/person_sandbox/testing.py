"""Test helpers every app that keeps per-person data runs: people stay apart, and nothing readable reaches disk.

The template's two required isolation tests are one call each:

    def test_one_person_cannot_read_another(client, data_dir):
        assert_people_isolated(
            save=lambda headers, text: client.put("/api/notes", json={"text": text}, headers=headers),
            load=lambda headers: client.get("/api/notes", headers=headers).get_data(as_text=True),
        )

    def test_nothing_readable_reaches_disk(client, data_dir):
        client.put("/api/notes", json={"text": CANARY}, headers=visitor_headers("user-a", "a@example.com"))
        assert_no_plaintext_on_disk(data_dir, CANARY, "user-a", "a@example.com")

They raise AssertionError with a plain message, so they work under pytest or anywhere else. Messages name
files and people by key, never print the data itself.
"""

import json
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Final

from person_sandbox.errors import SealError
from person_sandbox.identity import IDENTITY_HEADER
from person_sandbox.identity import OWNER_PERSON_KEY
from person_sandbox.identity import person_key
from person_sandbox.store import PersonStore

VISITOR_A_ID: Final[str] = "sandbox-test-user-a"
VISITOR_B_ID: Final[str] = "sandbox-test-user-b"


def identity_header(
    *, owner: bool = False, user_id: str | None = None, email: str | None = None, agent_id: str | None = None
) -> str:
    """An ``X-Imbue-Identity`` value as the share gateway renders it."""
    document: dict[str, object] = {"owner": owner}
    if user_id is not None:
        document["user_id"] = user_id
    if email is not None:
        document["email"] = email
    if agent_id is not None:
        document.update({"agent_id": agent_id, "agent_name": "test agent", "granter": "owner"})
    return json.dumps(document, separators=(",", ":"))


def visitor_headers(user_id: str, email: str | None = None) -> dict[str, str]:
    """Request headers for a signed-in visitor (not the owner)."""
    return {IDENTITY_HEADER: identity_header(owner=False, user_id=user_id, email=email)}


def owner_headers(user_id: str = "sandbox-test-owner") -> dict[str, str]:
    """Request headers for the workspace's owner arriving through the share gateway."""
    return {IDENTITY_HEADER: identity_header(owner=True, user_id=user_id)}


def _canary(tag: str) -> str:
    return f"sandbox-canary-{tag}-7f3e9c2a"


def assert_people_isolated(
    save: Callable[[dict[str, str], str], object],
    load: Callable[[dict[str, str]], str],
    *,
    owner_sees_visitors: bool = False,
) -> None:
    """Prove, through the app's own routes, that one person cannot see another's data.

    ``save(headers, text)`` stores ``text`` as the person the headers name; ``load(headers)`` answers everything
    that person can see, as text (a response body). Two visitors and the owner each save a distinct canary;
    each must see their own (else the test proves nothing) and nobody else's. The owner does not see visitors'
    data unless the app deliberately shows it (``owner_sees_visitors``).
    """
    people = {
        "visitor A": visitor_headers(VISITOR_A_ID, "a@example.com"),
        "visitor B": visitor_headers(VISITOR_B_ID, "b@example.com"),
        "owner": owner_headers(),
    }
    canaries = {name: _canary(name.replace(" ", "-")) for name in people}
    for name, headers in people.items():
        save(headers, canaries[name])
    for reader, headers in people.items():
        seen = load(headers)
        assert canaries[reader] in seen, f"{reader} cannot read back their own data, so isolation is unproven"
        for owner_of_data, canary in canaries.items():
            if owner_of_data == reader:
                continue
            if reader == "owner" and owner_sees_visitors:
                continue
            assert canary not in seen, f"{reader} can see {owner_of_data}'s data"


def assert_store_isolated(store_factory: Callable[[Path], PersonStore]) -> None:
    """Prove that the app's ``PersonStore`` keeps people apart on disk, in a throwaway data dir.

    ``store_factory(data_dir)`` builds the store exactly as the app does. Checks: a person reads their own
    document back; another person and the owner find nothing; a sealed file copied into another person's folder
    does not open there; a store with another app label over the same dir cannot open it; no canary is readable
    on disk.
    """
    with tempfile.TemporaryDirectory(prefix="person-sandbox-") as raw_dir:
        data_dir = Path(raw_dir)
        store = store_factory(data_dir)
        a, b = person_key(VISITOR_A_ID), person_key(VISITOR_B_ID)
        canary = _canary("store")
        store.write(a, "isolation-check", {"text": canary})
        assert store.read(a, "isolation-check") == {"text": canary}, "a person cannot read back their own document"
        for other, who in ((b, "another person"), (OWNER_PERSON_KEY, "the owner")):
            try:
                found = store.read(other, "isolation-check")
            except SealError as error:
                raise AssertionError(f"{who}'s reads reach the same file as the writer's") from error
            assert found is None, f"{who} can read a visitor's document"
        assert store.documents(b) == [], "another person can list the document"
        copied = store.path_of(b, "isolation-check")
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(store.path_of(a, "isolation-check"), copied)
        try:
            store.read(b, "isolation-check")
        except SealError:
            pass
        else:
            raise AssertionError("a sealed file copied into another person's folder opened there")
        other_app = PersonStore(data_dir, store.app_label + " other")
        try:
            other_app.read(a, "isolation-check")
        except SealError:
            pass
        else:
            raise AssertionError("another app label over the same data dir opened the document")
        assert_no_plaintext_on_disk(data_dir, canary)


def _forms(text: str) -> list[tuple[str, bytes]]:
    escaped = json.dumps(text)[1:-1]
    forms = [("utf-8", text.encode("utf-8")), ("utf-16", text.encode("utf-16-le"))]
    if escaped != text:
        forms.append(("JSON-escaped", escaped.encode("ascii")))
    return forms


def assert_no_plaintext_on_disk(data_dir: Path, *canaries: str, require_files: bool = True) -> None:
    """No file under ``data_dir`` (nor any file or folder name) holds any canary in a readable form.

    Pass the text a test saved and the identity it saved under (user id, email), since neither may be stored.
    Checks UTF-8, UTF-16 and JSON-escaped forms, including SQLite's -wal and -journal files. With
    ``require_files`` (the default) an empty data dir fails, so a test that wrote nowhere cannot pass.
    """
    assert canaries, "give at least one canary"
    files = [p for p in data_dir.rglob("*") if p.is_file()]
    assert files or not require_files, f"nothing was written under {data_dir}, so the check proves nothing"
    leaks: list[str] = []
    for path in data_dir.rglob("*"):
        relative = str(path.relative_to(data_dir))
        content = path.read_bytes() if path.is_file() else b""
        for canary in canaries:
            if canary in relative:
                leaks.append(f"{relative} (in its name)")
            for form, needle in _forms(canary):
                if needle in content:
                    leaks.append(f"{relative} ({form})")
    assert not leaks, "readable data reached disk in: " + ", ".join(sorted(set(leaks)))
