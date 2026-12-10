"""A gateway that answers in memory, and the workspace's files with folders that refuse, for the Files server's tests."""

import errno
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from typing import Final

import httpx
from flask import Response
from werkzeug.datastructures import Headers
from werkzeug.test import TestResponse

from files_app.gateway import Gateway
from files_app.local_files import LocalFiles
from files_app.sources import PageData

DEVICE: Final[str] = "host-mac"

_RANGE: Final[re.Pattern[str]] = re.compile(r"bytes=(\d+)-(\d+)")


def _propfind_response(href: str, is_folder: bool, size: int) -> str:
    kind = "<ns0:resourcetype><ns0:collection /></ns0:resourcetype>" if is_folder else "<ns0:resourcetype />"
    length = "" if is_folder else f"<ns0:getcontentlength>{size}</ns0:getcontentlength>"
    content_type = "" if is_folder else "<ns0:getcontenttype>text/plain</ns0:getcontenttype>"
    return (
        f"<ns0:response><ns0:href>{href}</ns0:href><ns0:propstat><ns0:prop>{kind}{length}{content_type}"
        "<ns0:getlastmodified>Thu, 23 Jan 2025 00:40:34 GMT</ns0:getlastmodified></ns0:prop>"
        "<ns0:status>HTTP/1.1 200 OK</ns0:status></ns0:propstat></ns0:response>"
    )


def _computer_href(path: str) -> str:
    """A path as the computer's file server names it: under ``/users/``, spaces quoted."""
    base = "/users" + path[len("/Users") :] if path.startswith("/Users") else path
    return base.replace(" ", "%20")


def _multistatus(responses: list[str]) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8" ?><ns0:multistatus xmlns:ns0="DAV:">'
        + "".join(responses)
        + "</ns0:multistatus>"
    ).encode()


def propfind_body(folder: str, children: list[tuple[str, bool, int]]) -> bytes:
    """A multistatus the way the computer's file server writes one: hrefs under ``/users/``, the folder first."""
    quoted = _computer_href(folder)
    return _multistatus(
        [_propfind_response(quoted, True, 0)]
        + [
            _propfind_response(
                f"{quoted.rstrip('/')}/{name.replace(' ', '%20')}{'/' if is_folder else ''}", is_folder, size
            )
            for name, is_folder, size in children
        ]
    )


class FakeComputer:
    """The user's computer as the gateway reaches it: the permissions it granted, the folders it holds, and every
    request it was sent. It grants per device when a permission names it, and then serves its files under its id
    alone; otherwise with no id alone, as the gateway refuses a path no grant matches. Its Imbue Studio reports
    ``syncs`` when given them, and is one that predates reporting them when not. Asleep, it answers nothing, as the
    gateway then says it cannot reach it."""

    def __init__(
        self,
        permissions: list[str],
        folders: dict[str, list[tuple[str, bool, int]]],
        is_awake: bool = True,
        is_writable: bool = True,
        syncs: list[dict[str, Any]] | None = None,
    ):
        self.permissions = permissions
        self.folders = folders
        self.files: dict[str, bytes] = {}
        self.is_awake = is_awake
        self.is_writable = is_writable
        self.syncs = syncs
        self.requests: list[httpx.Request] = []

    def asked(self, path: str) -> list[httpx.Request]:
        """The requests sent to it whose path ends in ``path``."""
        return [request for request in self.requests if request.url.path.endswith(path)]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/devices":
            return httpx.Response(200, json={"devices": [{"device_id": DEVICE, "hostname": "Kims-Mac.local"}]})
        if not self.is_awake:
            return httpx.Response(502, text="device unreachable")
        if path == "/permissions/self":
            return httpx.Response(200, json={"rules": [{"latchkey-self": list(self.permissions)}]})
        if path.startswith("/minds-api-proxy/api/v1/agents/") and path.endswith("/folder-syncs"):
            if self.syncs is None:
                return httpx.Response(404)
            return httpx.Response(200, json={"device_id": DEVICE, "syncs": self.syncs})
        prefix = "/minds-api-proxy/api/v1/files"
        if not path.startswith(prefix):
            return httpx.Response(404)
        rest = path[len(prefix) :]
        is_by_id = rest.startswith(f"/{DEVICE}/")
        if is_by_id != any(f"-{DEVICE}:" in permission for permission in self.permissions):
            return httpx.Response(403, text="request not permitted by the user")
        on_computer = httpx.URL(rest[len(f"/{DEVICE}") :] if is_by_id else rest).path
        folder = on_computer.rstrip("/") or "/"
        if request.method == "PROPFIND":
            if folder in self.folders:
                children = self.folders[folder] if request.headers.get("Depth") == "1" else []
                return httpx.Response(207, content=propfind_body(folder + "/", children))
            if on_computer in self.files:
                file_response = _propfind_response(_computer_href(on_computer), False, len(self.files[on_computer]))
                return httpx.Response(207, content=_multistatus([file_response]))
            return httpx.Response(404)
        if request.method == "GET" and on_computer in self.files:
            name = on_computer.rsplit("/", 1)[-1]
            content = self.files[on_computer]
            headers = [
                (b"Content-Type", b"image/png"),
                (b"Content-Disposition", f'inline; filename="{name}"'.encode()),
            ]
            ranged = _RANGE.fullmatch(request.headers.get("Range", ""))
            if ranged is None:
                return httpx.Response(200, content=content, headers=headers)
            # One range, answered as WsgiDAV, the computer's file server, answers it.
            first = int(ranged.group(1))
            last = min(int(ranged.group(2)), len(content) - 1)
            return httpx.Response(
                206,
                content=content[first : last + 1],
                headers=[*headers, (b"Content-Range", f"bytes {first}-{last}/{len(content)}".encode())],
            )
        if request.method == "PUT" and not self.is_writable:
            return httpx.Response(403, text="forbidden")
        if request.method == "PUT":
            self.files[on_computer] = request.read()
            return httpx.Response(201)
        return httpx.Response(404, text="Not Found")

    def streamed(self, request: httpx.Request) -> httpx.Response:
        """The answer as the network gives it: a body still to be read, which the server relays as it arrives."""
        answer = self.handle(request)
        body = answer.read()
        return httpx.Response(answer.status_code, headers=answer.headers, stream=httpx.ByteStream(body))

    def gateway(self) -> Gateway:
        return Gateway(
            "http://gateway.test", "secret", None, httpx.Client(transport=httpx.MockTransport(self.streamed))
        )


def json_of(response: TestResponse) -> dict[str, Any]:
    return json.loads(response.get_data())


class RefusingLocalFiles(LocalFiles):
    """The workspace's files, where the folders a test names refuse as a folder without write permission does, and
    the paths it names refuse to be read, as they would to anyone but root. Real modes cannot show that where the
    tests run as root (CI), since root passes any mode.

    Both sets are read at each request, so a test can add to them after the app is built; a path is a folder's
    (``/reports/``) or a file's (``/notes.txt``), as the server is asked for it. A refused read fails with
    ``read_error_number`` (a permission refusal unless a test names another, such as an I/O error).
    """

    def __init__(
        self,
        root: Path,
        unwritable_folders: set[str],
        unreadable_paths: set[str],
        read_error_number: int = errno.EACCES,
    ) -> None:
        super().__init__(root)
        self._unwritable_folders = unwritable_folders
        self._unreadable_paths = unreadable_paths
        self._read_error_number = read_error_number

    def _refused(self, path: str, error_number: int = errno.EACCES) -> OSError:
        return OSError(error_number, os.strerror(error_number), str(self._on_disk(path)))

    def _is_in_unwritable_folder(self, path: str) -> bool:
        return not self.is_folder_writable(self._on_disk(path.rstrip("/")).parent)

    def is_folder_writable(self, folder: Path) -> bool:
        if any(folder == self._on_disk(unwritable.rstrip("/")) for unwritable in self._unwritable_folders):
            return False
        return super().is_folder_writable(folder)

    def _check_readable(self, path: str) -> None:
        if path in self._unreadable_paths:
            raise self._refused(path, self._read_error_number)

    def describe(self, path: str) -> PageData:
        self._check_readable(path)
        return super().describe(path)

    def read(self, path: str, headers: Headers) -> Response | None:
        self._check_readable(path)
        return super().read(path, headers)

    def write(self, path: str, body: Iterator[bytes], length: int | None) -> None:
        if self._is_in_unwritable_folder(path):
            raise self._refused(path)
        super().write(path, body, length)

    def make_folder(self, path: str) -> None:
        if self._is_in_unwritable_folder(path):
            raise self._refused(path)
        super().make_folder(path)

    def delete(self, path: str) -> None:
        if self._is_in_unwritable_folder(path):
            raise self._refused(path)
        super().delete(path)

    def move(self, path: str, destination: str) -> None:
        if self._is_in_unwritable_folder(path) or self._is_in_unwritable_folder(destination):
            raise self._refused(destination)
        super().move(path, destination)
