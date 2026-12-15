"""Files, driven in a real browser over the Files server on a temporary folder (see conftest.py).

Every change a test makes goes through the app's own controls and is read back off the disk.
"""

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser
from playwright.sync_api import FloatRect
from playwright.sync_api import Locator
from playwright.sync_api import Page
from playwright.sync_api import Request
from playwright.sync_api import expect

pytestmark = [pytest.mark.browser, pytest.mark.timeout(60)]

PHONE = (393, 852)

OpenFilesPage = Callable[..., Page]


def _sync(**fields: object) -> dict[str, object]:
    """A sync as Imbue Studio reports it, up to date unless ``fields`` say otherwise."""
    return {
        "state": "SYNCED",
        "message": None,
        "bytes_done": None,
        "bytes_total": None,
        **fields,
    }


def _entry(page: Page, path: str) -> Locator:
    return page.locator(f'[data-entry-path="{path}"]')


def _wait_for_keybindings(page: Page) -> None:
    """Wait until the page has fetched its keybindings: until they land, Files matches none of its shortcuts (F2,
    Enter on the selection, the history chords), so a key pressed before then does nothing."""
    page.wait_for_function(
        "performance.getEntriesByType('resource').some((entry) => entry.name.includes('/__files/api/keybindings/me'))"
    )


def _shown_paths(page: Page) -> list[str]:
    return page.locator("[data-entry-path]").evaluate_all("els => els.map(el => el.dataset.entryPath)")


def test_a_folder_shows_its_entries_as_icons_folders_first_with_system_files_hidden(
    open_files_page: OpenFilesPage,
) -> None:
    page = open_files_page("/")
    expect(page.locator(".files-tile")).to_have_count(4)
    assert _shown_paths(page) == ["/photos/", "/projects/", "/notes.txt", "/README.md"]

    page.locator('[data-action="options"]').click()
    page.locator('[data-menu-row="show-hidden"]').click()
    expect(page.locator(".files-tile")).to_have_count(5)
    assert "/.env" in _shown_paths(page)


def test_the_list_sorts_by_its_column_headers(open_files_page: OpenFilesPage) -> None:
    page = open_files_page("/")
    page.locator('[data-view-mode="list"]').click()
    expect(page.locator(".files-list-header")).to_be_visible()
    assert _shown_paths(page) == ["/photos/", "/projects/", "/notes.txt", "/README.md"]

    page.locator('[data-sort="name"]').click()
    expect(page.locator('[data-sort="name"]')).to_have_attribute("aria-sort", "descending")
    assert _shown_paths(page) == ["/projects/", "/photos/", "/README.md", "/notes.txt"]

    page.locator('[data-sort="size"]').click()
    assert _shown_paths(page)[2:] == ["/README.md", "/notes.txt"]


def test_columns_open_to_the_right_and_end_in_a_preview_of_the_chosen_file(
    open_files_page: OpenFilesPage,
) -> None:
    page = open_files_page("/")
    page.locator('[data-view-mode="columns"]').click()
    page.locator('.files-column [data-entry-path="/projects/"]').click()
    page.locator('.files-column [data-entry-path="/projects/app/"]').click()
    page.locator('.files-column [data-entry-path="/projects/app/main.py"]').click()

    expect(page.locator(".files-column")).to_have_count(4)
    expect(page.locator(".files-preview-text")).to_have_text('print("hi")\n')
    expect(page).to_have_url(page.url.split("/projects")[0] + "/projects/app/")

    heights = page.locator(".files-column .files-row").evaluate_all(
        "rows => [...new Set(rows.map(row => Math.round(row.getBoundingClientRect().height)))]"
    )
    assert heights == [28]

    page.keyboard.press("ArrowLeft")
    expect(_entry(page, "/projects/app/")).to_have_attribute("aria-selected", "true")
    expect(page.locator(".files-preview")).to_have_count(0)


def test_the_preview_keeps_one_height_whatever_it_shows(open_files_page: OpenFilesPage, files_root: Path) -> None:
    (files_root / "archive.zip").write_bytes(b"PK")
    page = open_files_page("/")
    page.locator('[data-view-mode="columns"]').click()
    picture = page.locator(".files-preview-picture")

    def height_of(path: str, shown: str) -> float:
        _entry(page, path).click()
        expect(page.locator(f".files-preview {shown}")).to_be_visible()
        box = picture.bounding_box()
        assert box is not None
        return box["height"]

    assert height_of("/archive.zip", ".file-icon") == 240
    assert height_of("/README.md", ".files-preview-text") == 240
    _entry(page, "/photos/").click()
    assert height_of("/photos/sunset.png", ".files-preview-image") == 240


def test_double_clicking_a_folder_opens_it_and_the_history_keys_return(
    open_files_page: OpenFilesPage,
) -> None:
    page = open_files_page("/")
    _entry(page, "/projects/").dblclick()
    expect(_entry(page, "/projects/app/")).to_be_visible()
    assert page.url.endswith("/projects/")

    _wait_for_keybindings(page)
    page.keyboard.press("ControlOrMeta+BracketLeft")
    expect(_entry(page, "/projects/")).to_be_visible()
    assert page.url.endswith("/")
    page.keyboard.press("ControlOrMeta+BracketRight")
    expect(_entry(page, "/projects/app/")).to_be_visible()


@pytest.mark.flaky
def test_going_back_to_a_folder_opened_without_its_slash_lists_it_by_its_own_paths(
    open_files_page: OpenFilesPage,
) -> None:
    # A chat link to a folder opens it at `/projects?view`.
    page = open_files_page("/projects?view")
    expect(_entry(page, "/projects/app/")).to_be_visible()
    assert page.url.endswith("/projects/")
    _entry(page, "/projects/app/").dblclick()
    expect(_entry(page, "/projects/app/main.py")).to_be_visible()

    _wait_for_keybindings(page)
    page.keyboard.press("ControlOrMeta+BracketLeft")
    expect(_entry(page, "/projects/app/")).to_be_visible()
    assert page.url.endswith("/projects/")


def test_the_sidebar_lists_the_shortcuts_and_every_share_with_how_it_reaches_the_workspace(
    open_files_page: OpenFilesPage, files_root: Path, connections: Any
) -> None:
    workspace = files_root / "home" / "user" / "workspace"
    (workspace / "data" / "uploads").mkdir(parents=True)
    notes_copy = files_root / "home/user/synced_folders/host-mac/Users/kim/notes"
    notes_copy.mkdir(parents=True)
    (notes_copy / "todo.md").write_text("- call\n")
    (files_root / "home/user/synced_folders/host-mac/Users/kim/Brand Fonts").mkdir(parents=True)
    (files_root / "home/user/synced_folders/host-mac/Users/kim/Atkinson").mkdir(parents=True)
    (files_root / "home/user/synced_folders/host-mac/Users/kim/Taxes").mkdir(parents=True)
    connections.listed = {
        "devices": [{"id": "host-mac", "name": "Kims-Mac.local", "has_device_paths": True}],
        "shares": [
            {
                "device": "host-mac",
                "path": "/Users/kim/notes",
                "access": "write",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/notes/",
                "sync": _sync(),
            },
            {
                "device": "host-mac",
                "path": "/Users/kim/Brand Fonts",
                "access": "read",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/Brand Fonts/",
                "sync": _sync(state="FAILED", message="Unison exited with code 3."),
            },
            {
                "device": "host-mac",
                "path": "/Users/kim/Atkinson",
                "access": "write",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/Atkinson/",
                "sync": _sync(state="SYNCING", bytes_done=2_000_000, bytes_total=8_000_000),
            },
            {
                "device": "host-mac",
                "path": "/Users/kim/Taxes",
                "access": "write",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/Taxes/",
                # Its computer did not say how the sync stands.
                "sync": None,
            },
            {
                "device": "host-mac",
                "path": "/Users/kim/photo.png",
                "access": "read",
                "kind": "file",
                "is_reachable": True,
                "synced_copy": None,
                "sync": None,
            },
        ],
    }
    page = open_files_page("/home/user/workspace/")

    expect(page.locator("[data-sidebar-row] .files-sidebar-label")).to_have_text(
        ["Workspace", "Uploads", "notes", "Brand Fonts", "Atkinson", "Taxes", "photo.png"]
    )
    expect(page.locator('[data-sidebar-row="shortcut:workspace"]')).to_have_attribute("aria-current", "true")

    def marks(path: str) -> tuple[str | None, list[str]]:
        row = page.locator(f'[data-sidebar-row="share:host-mac:{path}"]')
        badge = row.locator("[data-share-badge]").get_attribute("data-share-badge")
        return badge, row.locator("[data-mark]").evaluate_all("els => els.map(el => el.dataset.mark)")

    assert marks("/Users/kim/notes") == ("synced", [])
    assert marks("/Users/kim/Brand Fonts") == ("synced", ["read-only", "failed"])
    # A sync on its way turns its badge rather than adding a mark.
    assert marks("/Users/kim/Atkinson") == ("syncing", [])
    assert marks("/Users/kim/photo.png") == ("linked", ["read-only"])
    # A computer not answering greys its share out, icon and all, rather than adding a mark.
    assert marks("/Users/kim/Taxes") == ("synced", [])

    def icon_opacity(path: str) -> str:
        icon = page.locator(f'[data-sidebar-row="share:host-mac:{path}"] [data-share-badge]')
        return icon.evaluate("el => getComputedStyle(el).opacity")

    assert icon_opacity("/Users/kim/Taxes") == "0.7"
    assert icon_opacity("/Users/kim/notes") == "1"
    expect(
        page.locator('[data-sidebar-row="share:host-mac:/Users/kim/photo.png"] [data-mark="read-only"]')
    ).to_have_text("Read-only")
    # A shared folder's row takes drops like any folder; a shared file's does not.
    expect(page.locator('[data-sidebar-row="share:host-mac:/Users/kim/notes"]')).to_have_attribute(
        "data-drop-folder", "/home/user/synced_folders/host-mac/Users/kim/notes/"
    )
    assert (
        page.locator('[data-sidebar-row="share:host-mac:/Users/kim/photo.png"]').get_attribute("data-drop-folder")
        is None
    )

    page.locator('[data-sidebar-row="share:host-mac:/Users/kim/Brand Fonts"]').hover()
    tooltip = page.get_by_role("tooltip")
    expect(tooltip.locator(":scope > span").first).to_have_text("Sync with Kims-Mac stopped")
    expect(tooltip.locator(".hover-tooltip-detail")).to_have_text("Unison exited with code 3")

    page.locator('[data-sidebar-row="share:host-mac:/Users/kim/notes"]').click()
    expect(_entry(page, "/home/user/synced_folders/host-mac/Users/kim/notes/todo.md")).to_be_visible()

    expect(page.locator(".files-breadcrumb [data-crumb]")).to_have_text(["Kims-Mac", "notes"])
    expect(page.locator(".files-breadcrumb [aria-current='page']")).to_have_text("notes")

    page.locator('[data-sidebar-row="share:host-mac:/Users/kim/Brand Fonts"]').click()
    expect(page.locator(".files-sync-notice")).to_contain_text("Sync with Kims-Mac stopped")
    expect(page.locator(".files-sync-notice")).to_contain_text("Unison exited with code 3.")
    expect(page.locator(".files-sync-notice")).not_to_contain_text(".local")
    page.locator('[data-sidebar-row="share:host-mac:/Users/kim/Atkinson"]').click()
    expect(page.locator(".files-sync-notice")).to_contain_text("Syncing from Kims-Mac")
    expect(page.locator(".files-sync-notice")).to_contain_text("25% done")
    page.locator('[data-view-mode="columns"]').click()
    expect(page.locator(".files-column .files-sync-notice")).to_contain_text("Syncing from Kims-Mac")

    # Listed in the folder that holds it, a synced copy wears the same badge as its sidebar row.
    page.goto(page.url.split("/home/")[0] + "/home/user/synced_folders/host-mac/Users/kim/")
    expect(
        _entry(page, "/home/user/synced_folders/host-mac/Users/kim/notes/").locator("[data-icon-badge]")
    ).to_have_attribute("data-icon-badge", "synced")


def test_a_long_reason_for_a_stopped_sync_is_cut_to_two_lines_in_the_tooltip_and_read_in_full_in_the_folder(
    open_files_page: OpenFilesPage, files_root: Path, connections: Any
) -> None:
    (files_root / "home/user/workspace").mkdir(parents=True)
    (files_root / "home/user/synced_folders/host-mac/Users/kim/notes").mkdir(parents=True)
    reason = (
        "Unison could not finish: the archive for /Users/kim/notes is locked by another copy of Unison, "
        "which may still be running or may have stopped without letting go of it. Close it and try again."
    )
    connections.listed = {
        "devices": [{"id": "host-mac", "name": "Kims-Mac.local", "has_device_paths": True}],
        "shares": [
            {
                "device": "host-mac",
                "path": "/Users/kim/notes",
                "access": "write",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/notes/",
                "sync": _sync(state="FAILED", message=reason),
            }
        ],
    }
    page = open_files_page("/home/user/workspace/")

    row = page.locator('[data-sidebar-row="share:host-mac:/Users/kim/notes"]')
    row.hover()
    detail = page.get_by_role("tooltip").locator(".hover-tooltip-detail")
    expect(detail).to_be_visible()
    shown_lines, holds_more = detail.evaluate(
        "el => [Math.round(el.clientHeight / parseFloat(getComputedStyle(el).lineHeight)),"
        " el.scrollHeight > el.clientHeight]"
    )
    assert (shown_lines, holds_more) == (2, True)

    row.click()
    expect(page.locator(".files-sync-notice")).to_contain_text(reason)


_FROM_STUDIO = """(message) => window.postMessage(message, "*")"""


def test_manage_connected_files_shows_only_inside_imbue_studio_and_asks_it_for_its_local_files_settings(
    open_files_page: OpenFilesPage, connections: Any
) -> None:
    connections.listed = {
        "devices": [{"id": "host-mac", "name": "Kims-Mac.local", "has_device_paths": True}],
        "shares": [],
    }
    page = open_files_page("/")
    expect(page.locator(".files-connected-empty")).to_contain_text("Share a file or folder from Imbue Studio")
    expect(page.locator('[data-action="manage-connected"]')).to_have_count(0)

    # A page with no frame around it is its own embedder: what it sends lands on itself, and so does Studio's word.
    page.evaluate("window.sent = []; window.addEventListener('message', (event) => window.sent.push(event.data))")
    page.evaluate(_FROM_STUDIO, {"type": "minds:embedder-capabilities", "canPopOut": False, "opensLocalFiles": True})
    manage = page.locator('[data-action="manage-connected"]')
    expect(manage).to_have_text("Manage connected files")
    expect(page.locator(".files-connected-empty")).to_have_count(0)
    manage.click()
    page.wait_for_function("window.sent.some((message) => message.type === 'minds:open-local-files')")

    # The user shares something in Studio's settings, and coming back to the window lists it.
    connections.listed = {
        "devices": [{"id": "host-mac", "name": "Kims-Mac.local", "has_device_paths": True}],
        "shares": [
            {
                "device": "host-mac",
                "path": "/Users/kim/notes",
                "access": "read",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": None,
                "sync": None,
            }
        ],
    }
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page.locator('[data-sidebar-row="share:host-mac:/Users/kim/notes"]')).to_be_visible(timeout=2_000)


def test_the_sidebar_follows_a_share_changed_in_studio_without_the_window_coming_back_to_the_front(
    open_files_page: OpenFilesPage, connections: Any
) -> None:
    notes = {
        "device": "host-mac",
        "path": "/Users/kim/notes",
        "access": "write",
        "kind": "folder",
        "is_reachable": True,
        "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/notes/",
        "sync": _sync(state="SYNCING", bytes_done=1, bytes_total=4),
    }
    fonts = {**notes, "path": "/Users/kim/Brand Fonts", "access": "read", "synced_copy": None, "sync": None}
    device = {"id": "host-mac", "name": "Kims-Mac.local", "has_device_paths": True}
    connections.listed = {"devices": [device], "shares": [notes]}
    page = open_files_page("/")
    row = page.locator('[data-sidebar-row="share:host-mac:/Users/kim/notes"]')
    expect(row.locator('[data-share-badge="syncing"] .files-badge-turning')).to_be_visible()

    connections.listed = {
        "devices": [device],
        "shares": [{**notes, "sync": _sync(state="FAILED", message="Disk full.")}, fonts],
    }
    # Read again within a few seconds while a sync is moving, with nothing from the user.
    expect(row.locator('[data-mark="failed"]')).to_be_visible(timeout=10_000)
    expect(row.locator(".files-badge-turning")).to_have_count(0)
    expect(page.locator('[data-sidebar-row="share:host-mac:/Users/kim/Brand Fonts"]')).to_be_visible()


def test_a_file_a_sync_brings_into_the_open_folder_shows_with_nothing_from_the_user(
    open_files_page: OpenFilesPage, files_root: Path, connections: Any
) -> None:
    copy = files_root / "home/user/synced_folders/host-mac/Users/kim/Brand Fonts"
    copy.mkdir(parents=True)
    (copy / "Inter.ttf").write_text("font\n")
    connections.listed = {
        "devices": [{"id": "host-mac", "name": "Kims-Mac.local", "has_device_paths": True}],
        "shares": [
            {
                "device": "host-mac",
                "path": "/Users/kim/Brand Fonts",
                "access": "write",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/Brand Fonts/",
                # Settled, so the shares are read again only every 15 s: the folder's own check finds the file.
                "sync": _sync(),
            }
        ],
    }
    folder = "/home/user/synced_folders/host-mac/Users/kim/Brand Fonts/"
    page = open_files_page(folder)
    expect(_entry(page, folder + "Inter.ttf")).to_be_visible()

    (copy / "Atkinson.otf").write_text("font\n")

    expect(_entry(page, folder + "Atkinson.otf")).to_be_visible(timeout=5_000)


def test_enter_on_a_focused_button_presses_it_rather_than_opening_the_selection(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    (files_root / "home/user/workspace/data/uploads").mkdir(parents=True)
    page = open_files_page("/")
    _entry(page, "/projects/").click()
    page.locator('[data-sidebar-row="shortcut:uploads"]').focus()
    _wait_for_keybindings(page)
    page.keyboard.press("Enter")
    expect(page.locator('[data-sidebar-row="shortcut:uploads"]')).to_have_attribute("aria-current", "true")
    assert not page.url.endswith("/projects/")


def test_enter_opens_an_entry_chosen_by_the_arrows_after_a_button_was_pressed(open_files_page: OpenFilesPage) -> None:
    page = open_files_page("/")
    expect(_entry(page, "/photos/")).to_be_visible()
    page.locator('[data-action="add"]').focus()
    page.keyboard.press("ArrowDown")
    expect(_entry(page, "/photos/")).to_have_attribute("aria-selected", "true")
    _wait_for_keybindings(page)
    page.keyboard.press("Enter")
    expect(_entry(page, "/photos/sunset.png")).to_be_visible()


_DROP_FROM_COMPUTER = """([selector, name]) => {
  const transfer = new DataTransfer();
  transfer.items.add(new File(["bytes"], name, { type: "application/pdf" }));
  const target = document.querySelector(selector);
  for (const type of ["dragenter", "dragover", "drop"]) {
    target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: transfer }));
  }
}"""


def test_a_file_dropped_on_a_shared_folder_uploads_into_it(
    open_files_page: OpenFilesPage, files_root: Path, connections: Any
) -> None:
    copy = files_root / "home/user/synced_folders/host-mac/Users/kim/notes"
    copy.mkdir(parents=True)
    connections.listed = {
        "devices": [{"id": "host-mac", "name": "Kims-Mac.local", "has_device_paths": True}],
        "shares": [
            {
                "device": "host-mac",
                "path": "/Users/kim/notes",
                "access": "write",
                "kind": "folder",
                "is_reachable": True,
                "synced_copy": "/home/user/synced_folders/host-mac/Users/kim/notes/",
                "sync": _sync(),
            }
        ],
    }
    page = open_files_page("/")
    expect(page.locator('[data-sidebar-row="share:host-mac:/Users/kim/notes"]')).to_be_visible()
    page.evaluate(_DROP_FROM_COMPUTER, ['[data-sidebar-row="share:host-mac:/Users/kim/notes"]', "brief.pdf"])

    expect(page.locator(".files-uploads-summary")).to_have_text("Uploaded 1 item")
    assert (copy / "brief.pdf").read_bytes() == b"bytes"


def test_the_sidebar_says_when_no_folder_is_connected_and_resizes_by_its_edge(
    open_files_page: OpenFilesPage,
) -> None:
    page = open_files_page("/")
    expect(page.locator(".files-sidebar [data-sidebar-row^='share:']")).to_have_count(0)
    expect(page.locator(".files-connected-empty")).to_have_text(
        "Nothing yet. Share a file or folder from Imbue Studio on your computer."
    )
    sidebar = page.locator(".files-sidebar")
    start = sidebar.bounding_box()
    assert start is not None and round(start["width"]) == 208

    handle = page.locator(".files-sidebar-resize").bounding_box()
    assert handle is not None
    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + 200)
    page.mouse.down()
    page.mouse.move(handle["x"] + handle["width"] / 2 + 60, handle["y"] + 200, steps=4)
    page.mouse.up()
    resized = sidebar.bounding_box()
    assert resized is not None and round(resized["width"]) == 268
    assert page.evaluate("localStorage.getItem('files-sidebar-width')") == "268"


@pytest.mark.flaky
def test_f2_renames_an_entry_in_place_and_refuses_a_slash(open_files_page: OpenFilesPage, files_root: Path) -> None:
    page = open_files_page("/")
    _entry(page, "/notes.txt").click()
    _wait_for_keybindings(page)
    page.keyboard.press("F2")
    field = page.locator(".files-rename-field")
    expect(field).to_be_focused()
    page.keyboard.type("a/b")
    page.keyboard.press("Enter")
    expect(page.locator(".files-rename-error")).to_have_text('A name can\'t contain "/".')

    field.fill("journal.txt")
    page.keyboard.press("Enter")
    expect(_entry(page, "/journal.txt")).to_be_visible()
    assert (files_root / "journal.txt").read_text() == "first line\nsecond line\n"
    assert not (files_root / "notes.txt").exists()


def test_delete_from_the_entry_menu_asks_first_and_removes_the_file(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    page = open_files_page("/")
    _entry(page, "/README.md").click(button="right")
    page.locator('[data-menu-row="delete"]').click()
    expect(page.locator('[data-dialog="delete"]')).to_contain_text('Delete "README.md"?')
    page.locator('[data-dialog-action="confirm"]').click()

    expect(_entry(page, "/README.md")).to_have_count(0)
    assert not (files_root / "README.md").exists()


def test_download_loads_in_a_frame_and_saves_a_folder_as_a_zip_and_a_file_under_its_name(
    open_files_page: OpenFilesPage,
) -> None:
    """A download is a frame's load, whose request carries the workspace's session when Imbue Studio frames Files from
    another site (a ``download`` link's request goes without it), and the server names the file."""
    page = open_files_page("/")
    download_requests: list[Request] = []

    def record_download_request(request: Request) -> None:
        if "?zip" in request.url or "?download" in request.url:
            download_requests.append(request)

    page.on("request", record_download_request)
    _entry(page, "/projects/").click(button="right")
    with page.expect_download() as folder:
        page.locator('[data-menu-row="download"]').click()
    assert folder.value.suggested_filename == "projects.zip"

    _entry(page, "/notes.txt").click(button="right")
    with page.expect_download() as file:
        page.locator('[data-menu-row="download"]').click()
    assert file.value.suggested_filename == "notes.txt"
    assert file.value.path().read_text() == "first line\nsecond line\n"

    file_page = open_files_page("/README.md?view")
    file_page.on("request", record_download_request)
    with file_page.expect_download() as from_its_page:
        file_page.locator('[data-action="download"]').click()
    assert from_its_page.value.suggested_filename == "README.md"
    assert [request.all_headers()["sec-fetch-dest"] for request in download_requests] == ["iframe", "iframe", "iframe"]


def test_a_download_of_a_file_that_is_gone_says_so_in_a_toast_and_drops_it_from_the_listing(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    page = open_files_page("/")
    expect(_entry(page, "/notes.txt")).to_be_visible()
    (files_root / "notes.txt").unlink()
    _entry(page, "/notes.txt").click(button="right")
    page.locator('[data-menu-row="download"]').click()
    expect(page.locator("[data-toast] .toast-message")).to_have_text(
        '"notes.txt" isn\'t there anymore. It may have been moved or deleted.'
    )
    expect(_entry(page, "/notes.txt")).to_have_count(0)


def test_a_download_the_server_refuses_stays_as_a_toast_with_what_was_tried(
    open_files_page: OpenFilesPage, unreadable_paths: set[str]
) -> None:
    unreadable_paths.add("/notes.txt")
    page = open_files_page("/")
    _entry(page, "/notes.txt").click(button="right")
    page.locator('[data-menu-row="download"]').click()

    # The frame reads only the refusal's words; the page asks again for it in full, which owes help.
    toast = page.locator(".toast--lasting")
    expect(toast.locator(".toast-message")).to_have_text(
        "Couldn't download \"notes.txt\". You don't have permission to open this."
    )
    toast.get_by_text("See details").click()
    expect(toast.locator(".see-details pre")).to_contain_text("Tried to download /notes.txt\nHTTP 403")


# The page kit and app contract the shell's build writes, which a workspace serves from its own files at this path.
_SHELL_STATIC = Path(__file__).resolve().parents[1] / "system_interface/imbue/system_interface/static/_static"
_SHELL_STATIC_IN_WORKSPACE = "home/user/workspace/system/apps/system_interface/imbue/system_interface/static/_static"


def test_a_window_on_a_folder_it_cannot_read_is_a_failure_page_that_fills_the_window(
    open_files_page: OpenFilesPage, files_root: Path, unreadable_paths: set[str]
) -> None:
    if not (_SHELL_STATIC / "app_contract.js").is_file():
        pytest.fail("The shell is not built: run `npm run build` at system/ first")
    (files_root / _SHELL_STATIC_IN_WORKSPACE).parent.mkdir(parents=True)
    (files_root / _SHELL_STATIC_IN_WORKSPACE).symlink_to(_SHELL_STATIC)
    (files_root / "private").mkdir()
    unreadable_paths.add("/private/")

    page = open_files_page("/private/", height=760)

    expect(page.locator(".failure-state-message")).to_have_text(
        "Couldn't open this folder. You don't have permission to open this."
    )
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
    # The state is the whole page: centred in the window, with nothing to scroll.
    state = page.locator(".failure-state").bounding_box()
    assert state is not None
    assert abs(state["y"] + state["height"] / 2 - 380) < 2
    assert page.evaluate("document.scrollingElement.scrollHeight <= window.innerHeight")


def test_add_makes_a_new_folder_and_names_it(open_files_page: OpenFilesPage, files_root: Path) -> None:
    page = open_files_page("/")
    page.locator('[data-action="add"]').click()
    page.locator('[data-menu-row="new-folder"]').click()
    expect(page.locator(".files-rename-field")).to_be_focused()
    page.keyboard.type("Drafts")
    page.keyboard.press("Enter")

    expect(_entry(page, "/Drafts/")).to_be_visible()
    assert (files_root / "Drafts").is_dir()
    assert not (files_root / "untitled folder").exists()


def test_a_new_folder_in_a_folder_that_cannot_be_written_says_what_failed_and_why(
    open_files_page: OpenFilesPage, files_root: Path, unwritable_folders: set[str]
) -> None:
    unwritable_folders.add("/photos/")
    page = open_files_page("/photos/")
    expect(_entry(page, "/photos/sunset.png")).to_be_visible()
    page.locator('[data-action="add"]').click()
    page.locator('[data-menu-row="new-folder"]').click()

    toast = page.locator("[data-toast]")
    expect(
        toast.get_by_text(
            "Couldn't create \"untitled folder\". You don't have permission to change things in this folder.",
            exact=True,
        )
    ).to_be_visible()
    toast.get_by_text("See details").click()
    expect(toast.locator(".see-details pre")).to_contain_text("HTTP 403")
    assert not (files_root / "photos" / "untitled folder").exists()


def test_uploads_land_in_the_folder_and_a_taken_name_can_keep_both(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    page = open_files_page("/photos/")
    with page.expect_file_chooser() as chooser:
        page.locator('[data-action="add"]').click()
        page.locator('[data-menu-row="upload-files"]').click()
    chooser.value.set_files([{"name": "notes.txt", "mimeType": "text/plain", "buffer": b"uploaded"}])
    expect(_entry(page, "/photos/notes.txt")).to_be_visible()
    expect(page.locator(".files-uploads-summary")).to_have_text("Uploaded 1 item")
    assert (files_root / "photos" / "notes.txt").read_text() == "uploaded"

    with page.expect_file_chooser() as chooser:
        page.locator('[data-action="add"]').click()
        page.locator('[data-menu-row="upload-files"]').click()
    chooser.value.set_files([{"name": "notes.txt", "mimeType": "text/plain", "buffer": b"again"}])
    page.locator('[data-dialog-action="keep-both"]').click()
    expect(_entry(page, "/photos/notes 2.txt")).to_be_visible()
    assert (files_root / "photos" / "notes.txt").read_text() == "uploaded"
    assert (files_root / "photos" / "notes 2.txt").read_text() == "again"


def test_files_dropped_on_a_folder_upload_into_it(open_files_page: OpenFilesPage, files_root: Path) -> None:
    page = open_files_page("/")
    page.evaluate(
        """() => {
          const transfer = new DataTransfer();
          transfer.items.add(new File(["dropped"], "dropped.txt", { type: "text/plain" }));
          const folder = document.querySelector('[data-entry-path="/projects/"]');
          for (const type of ["dragenter", "dragover", "drop"]) {
            folder.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: transfer }));
          }
        }"""
    )
    expect(page.locator(".files-uploads-summary")).to_have_text("Uploaded 1 item")
    assert (files_root / "projects" / "dropped.txt").read_text() == "dropped"
    expect(page.locator(".files-uploads")).to_have_count(0)


@pytest.mark.flaky
def test_an_entry_dragged_onto_a_folder_moves_into_it(open_files_page: OpenFilesPage, files_root: Path) -> None:
    page = open_files_page("/")
    _entry(page, "/README.md").drag_to(_entry(page, "/projects/"))
    expect(_entry(page, "/README.md")).to_have_count(0)
    assert (files_root / "projects" / "README.md").read_text() == "# hello\n"


def test_a_path_param_opens_that_folder(open_files_page: OpenFilesPage) -> None:
    page = open_files_page("/?path=/projects/app/")
    expect(_entry(page, "/projects/app/main.py")).to_be_visible()
    assert page.url.endswith("/projects/app/")
    assert page.title() == "app"


def test_a_path_param_naming_a_file_opens_its_page(open_files_page: OpenFilesPage) -> None:
    page = open_files_page("/?path=/projects/app/main.py")
    expect(page.locator(".files-file-name")).to_have_text("main.py")
    assert page.url.endswith("/projects/app/main.py?view")


def test_a_phone_lists_entries_and_opens_one_with_a_tap(
    open_files_page: OpenFilesPage,
) -> None:
    page = open_files_page("/", *PHONE)
    expect(page.locator(".files-sidebar")).to_have_count(0)
    page.locator('[data-action="sidebar"]').click()
    expect(page.locator(".files-sidebar")).to_be_visible()
    page.locator(".files-sidebar-scrim").click(position={"x": 380, "y": 400})
    expect(page.locator(".files-sidebar")).to_have_count(0)
    expect(page.locator('[data-view-mode="columns"]')).to_have_count(0)
    page.locator('[data-view-mode="list"]').click()
    expect(page.locator(".files-entry-menu-button")).to_have_count(4)

    _entry(page, "/projects/").click()
    expect(_entry(page, "/projects/app/")).to_be_visible()
    _entry(page, "/projects/app/").click()
    _entry(page, "/projects/app/main.py").click()
    expect(page).to_have_url(page.url.split("/projects")[0] + "/projects/app/main.py?view")


def test_a_narrow_desktop_window_keeps_its_sidebar_beside_the_folder_without_the_column_view(
    open_files_page: OpenFilesPage,
) -> None:
    page = open_files_page("/", 600, 600)
    expect(page.locator(".files-sidebar")).to_be_visible()
    expect(page.locator('[data-action="sidebar"]')).to_have_count(0)
    page.locator('[data-view-mode="list"]').click()
    # A desktop window: no "..." button on every entry, as on a phone.
    expect(page.locator(".files-entry-menu-button")).to_have_count(0)
    expect(page.locator('[data-view-mode="columns"]')).to_have_count(0)


def test_a_text_file_is_edited_and_saved_from_its_page(open_files_page: OpenFilesPage, files_root: Path) -> None:
    page = open_files_page("/notes.txt?view")
    editor = page.locator(".files-editor")
    expect(editor).to_have_value("first line\nsecond line\n")
    expect(editor).to_have_attribute("readonly", "")
    expect(page.locator(".files-file-folder")).to_have_count(0)

    page.locator(".edit-file").click()
    expect(page.locator('[data-action="save"]')).to_be_disabled()
    page.locator(".files-editor").fill("rewritten\n")
    expect(page.locator(".files-file-dirty")).to_have_text("Edited")
    page.locator('[data-action="save"]').click()
    expect(page.locator(".files-file-dirty")).to_have_count(0)
    assert (files_root / "notes.txt").read_text() == "rewritten\n"


def test_a_files_page_shows_its_size_on_first_open_without_asking_the_server_for_it_again(
    module_browser: Browser, files_origin: str
) -> None:
    """The size comes with the page: a HEAD for the file reads a length of 0 through mngr forward, which a first
    open then shows."""
    context = module_browser.new_context(viewport={"width": 1200, "height": 760})
    try:
        page = context.new_page()
        asked: list[str] = []
        page.on("request", lambda request: asked.append(request.method))
        page.goto(f"{files_origin}/notes.txt?edit")
        expect(page.locator(".files-editor")).to_have_value("first line\nsecond line\n")
        expect(page.locator(".files-file-size")).to_have_text("23 bytes")
        assert "HEAD" not in asked

        page.locator(".files-editor").fill("rewritten\n")
        page.locator('[data-action="save"]').click()
        expect(page.locator(".files-file-size")).to_have_text("10 bytes")
    finally:
        context.close()


def test_an_image_page_draws_the_image(open_files_page: OpenFilesPage) -> None:
    page = open_files_page("/photos/sunset.png?view")
    image = page.locator(".files-file-image")
    expect(image).to_be_visible()
    assert image.evaluate("img => img.naturalWidth") == 1
    expect(page.locator(".edit-file")).to_have_count(0)


_WIDE_PICTURE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900">'
    '<rect width="1600" height="900" fill="white"/><circle cx="1200" cy="600" r="100" fill="red"/></svg>'
)

# Whether the stage is drawn fitted: at a zoom of 1 and no offset, within rounding.
_IS_FITTED_JS = """() => {
    const m = new DOMMatrix(getComputedStyle(document.querySelector('.files-image-stage')).transform);
    return Math.abs(m.a - 1) < 0.001 && Math.abs(m.e) < 0.5 && Math.abs(m.f) < 0.5;
}"""


def _wide_picture_page(open_files_page: OpenFilesPage, files_root: Path) -> Page:
    (files_root / "wide.svg").write_text(_WIDE_PICTURE_SVG)
    page = open_files_page("/wide.svg?view")
    expect(page.locator(".files-file-image")).to_be_visible()
    return page


def _image_box(page: Page) -> FloatRect:
    box = page.locator(".files-file-image").bounding_box()
    assert box is not None
    return box


def _is_fitted(page: Page) -> bool:
    return page.evaluate(_IS_FITTED_JS)


def _wait_for_stage_transform(page: Page, is_fitted: bool) -> None:
    page.wait_for_function(f"() => ({_IS_FITTED_JS})() === {'true' if is_fitted else 'false'}")


def _wait_for_stage_scale(page: Page, scale: float) -> None:
    """Wait until the stage is drawn at ``scale``, within a hundredth of it."""
    page.wait_for_function(
        """scale => {
            const transform = getComputedStyle(document.querySelector('.files-image-stage')).transform;
            return Math.abs(new DOMMatrix(transform).a - scale) < scale / 100;
        }""",
        arg=scale,
    )


def _point_at(page: Page, x_fraction: float, y_fraction: float) -> tuple[float, float]:
    """Rest the pointer on the picture at the given fractions of its size, and return that point. A hover, because
    Fortress glides the cursor to a point after a plain move returns, so input sent at once lands along the way."""
    box = _image_box(page)
    page.locator(".files-file-image").hover(position={"x": box["width"] * x_fraction, "y": box["height"] * y_fraction})
    return (box["x"] + box["width"] * x_fraction, box["y"] + box["height"] * y_fraction)


def _wheel(page: Page, point: tuple[float, float], deltas_y: list[float], is_ctrl: bool) -> None:
    """Send wheel events at `point`, held with Ctrl as a trackpad pinch reaches the page or plain as a scroll does, one
    per animation frame as the browser hands wheel input on. Dispatched in the page, since Fortress (CI's browser) does
    not hand Playwright's wheel input on as sent."""
    page.evaluate(
        """async ([x, y, deltas, ctrlKey]) => {
            for (const deltaY of deltas) {
                document.elementFromPoint(x, y).dispatchEvent(
                    new WheelEvent('wheel', {clientX: x, clientY: y, deltaY, ctrlKey, bubbles: true, cancelable: true})
                );
                await new Promise((resolve) => requestAnimationFrame(resolve));
            }
        }""",
        [point[0], point[1], deltas_y, is_ctrl],
    )


def test_a_pinch_zooms_an_image_around_the_pointer_and_pinching_back_fits_it_again(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    page = _wide_picture_page(open_files_page, files_root)
    fitted = _image_box(page)
    pointer = _point_at(page, 0.75, 0.7)

    # A plain scroll leaves the picture alone (read as a pinch, it would carry the zoom below past e); a trackpad
    # pinch reaches the page as Ctrl+wheel events, each one Panzoom's zoom step.
    _wheel(page, pointer, [-120], is_ctrl=False)
    _wheel(page, pointer, [-10] * 10, is_ctrl=True)
    _wait_for_stage_scale(page, math.e)

    zoomed = _image_box(page)
    assert zoomed["width"] / fitted["width"] == pytest.approx(math.e, rel=0.01)
    assert (pointer[0] - zoomed["x"]) / zoomed["width"] == pytest.approx(0.75, abs=0.005)
    assert (pointer[1] - zoomed["y"]) / zoomed["height"] == pytest.approx(0.7, abs=0.005)

    _wheel(page, pointer, [10] * 10, is_ctrl=True)
    _wait_for_stage_transform(page, is_fitted=True)
    assert _image_box(page) == pytest.approx(fitted, abs=1)


def test_a_drag_moves_an_image_only_while_it_is_zoomed(open_files_page: OpenFilesPage, files_root: Path) -> None:
    page = _wide_picture_page(open_files_page, files_root)
    centre = _point_at(page, 0.5, 0.5)

    page.mouse.down()
    page.mouse.move(centre[0] - 100, centre[1] - 50, steps=5)
    page.mouse.up()
    assert _is_fitted(page)

    _wheel(page, centre, [-10] * 10, is_ctrl=True)
    _wait_for_stage_scale(page, math.e)
    zoomed = _image_box(page)
    _point_at(page, 0.5, 0.5)
    page.mouse.down()
    page.mouse.move(centre[0] - 100, centre[1] - 50, steps=5)
    page.mouse.up()
    moved = _image_box(page)
    assert (moved["x"] - zoomed["x"], moved["y"] - zoomed["y"]) == pytest.approx((-100, -50), abs=1)


def test_a_zoomed_image_dragged_far_still_covers_its_frame(open_files_page: OpenFilesPage, files_root: Path) -> None:
    page = _wide_picture_page(open_files_page, files_root)
    centre = _point_at(page, 0.5, 0.5)
    _wheel(page, centre, [-10] * 10, is_ctrl=True)
    _wait_for_stage_scale(page, math.e)

    # Three times from the middle towards the bottom right: further than the zoomed picture reaches past its frame.
    for _ in range(3):
        page.mouse.move(*centre)
        page.mouse.down()
        page.mouse.move(centre[0] + 500, centre[1] + 300, steps=10)
        page.mouse.up()

    stage = page.locator(".files-image-stage").bounding_box()
    frame = page.locator(".files-image-frame").bounding_box()
    assert stage is not None and frame is not None
    assert stage["x"] <= frame["x"] + 1 and stage["y"] <= frame["y"] + 1


def test_a_touch_pinch_out_past_the_fit_around_another_point_leaves_the_image_fitted(
    module_browser: Browser, files_origin: str, files_root: Path
) -> None:
    (files_root / "wide.svg").write_text(_WIDE_PICTURE_SVG)
    context = module_browser.new_context(viewport={"width": 390, "height": 760}, has_touch=True, is_mobile=True)
    try:
        page = context.new_page()
        page.goto(f"{files_origin}/wide.svg?view")
        expect(page.locator(".files-file-image")).to_be_visible()
        fitted = _image_box(page)
        touch = context.new_cdp_session(page)

        def fingers(kind: str, centre_x: float, spread: float) -> None:
            points = [{"x": centre_x - spread, "y": 380, "id": 1}, {"x": centre_x + spread, "y": 380, "id": 2}]
            touch.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [] if kind == "touchEnd" else points})

        # Pinch in around the middle, then lift and pinch out past the fit around a point to its left.
        fingers("touchStart", 195, 30)
        for spread in range(35, 160, 5):
            fingers("touchMove", 195, spread)
        fingers("touchEnd", 195, 0)
        _wait_for_stage_transform(page, is_fitted=False)
        fingers("touchStart", 160, 130)
        for spread in range(125, 0, -5):
            fingers("touchMove", 160, spread)
        fingers("touchEnd", 160, 0)

        _wait_for_stage_transform(page, is_fitted=True)
        assert _image_box(page) == pytest.approx(fitted, abs=1)
    finally:
        context.close()


def test_a_press_on_an_image_keeps_its_default_so_it_focuses_the_page(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    """The shell raises a window behind others when a press puts the focus in its page."""
    page = _wide_picture_page(open_files_page, files_root)
    page.evaluate(
        """() => {
            window.pressDefaults = [];
            window.addEventListener('pointerdown', (event) => window.pressDefaults.push(event.defaultPrevented));
        }"""
    )

    _point_at(page, 0.5, 0.5)
    page.mouse.down()
    page.mouse.up()

    assert page.evaluate("window.pressDefaults") == [False]


def test_deleting_a_file_from_its_page_leaves_the_window_saying_so(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    page = open_files_page("/README.md?view")
    page.locator('[data-action="more"]').click()
    page.locator('[data-menu-row="delete"]').click()
    page.locator('[data-dialog-action="confirm"]').click()
    expect(page.locator(".files-file-deleted")).to_contain_text('"README.md" was deleted')
    assert page.url.endswith("/README.md?view")
    assert not (files_root / "README.md").exists()
