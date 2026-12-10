"""What the Files server answers about a path, whether the path is in the workspace or on one of the user's computers:
the page data a folder or a file's page carries (and ``?json`` returns), and the verbs a source of files offers."""

from collections.abc import Iterator
from typing import Literal
from typing import Protocol
from typing import Self

from flask import Response
from werkzeug.datastructures import Headers

from files_app.os_refusals import FailureKind
from files_app.os_refusals import OsRefusal
from imbue.imbue_common.frozen_model import FrozenModel


class FilesError(Exception):
    """A request the source could not carry out, with the status and plain words to answer it with, the kind of
    refusal it was when the frontend reads that kind, the text behind the words (what a computer's file server
    answered) when there is more to say than they do, and whether it is ordinary operation the words fully explain."""

    def __init__(
        self,
        status: int,
        message: str,
        kind: FailureKind | None = None,
        detail: str | None = None,
        is_routine: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.kind = kind
        self.detail = detail
        self.is_routine = is_routine

    @classmethod
    def from_refusal(cls, refusal: OsRefusal, detail: str | None = None) -> Self:
        """``refusal`` as the error to answer with, its sentence for people and ``detail`` behind it."""
        return cls(refusal.status, refusal.sentence, refusal.kind, detail=detail, is_routine=refusal.is_routine)


class EntryRecord(FrozenModel):
    """One entry of a folder. A folder's ``size`` is how many entries it holds; ``mtime`` is in milliseconds."""

    name: str
    is_folder: bool
    is_symlink: bool
    size: int
    mtime: int


class FolderData(FrozenModel):
    kind: Literal["folder"] = "folder"
    entries: tuple[EntryRecord, ...]
    # The folder's stamp (see ``FolderStamps``) as it was just before it was read, so a page that asks for it again
    # knows whether what it shows is still current; None where there is none to take, as on a computer.
    stamp: str | None = None


class FileData(FrozenModel):
    kind: Literal["file"] = "file"
    # Whether the file is small and reads as text, so its page offers to edit it.
    is_text: bool
    # Its size in bytes, which its page shows; None for what is not a file that can be read (a link to nothing).
    size: int | None


PageData = FolderData | FileData


class FolderStamps(FrozenModel):
    """Where each asked-for folder stands, keyed by the path asked: a stamp that moves when anything in it is added,
    removed or renamed, or None for a path that is not a folder."""

    stamps: dict[str, str | None]


class FileSource(Protocol):
    """A tree of files the server reaches by path (``/``-rooted, a folder's with its trailing slash or without)."""

    def describe(self, path: str) -> PageData: ...

    def read(self, path: str, headers: Headers) -> Response | None:
        """The file's bytes, or None for a folder, whose page is served instead."""
        ...

    def write(self, path: str, body: Iterator[bytes], length: int | None) -> None: ...

    def make_folder(self, path: str) -> None: ...

    def delete(self, path: str) -> None: ...

    def move(self, path: str, destination: str) -> None: ...

    def zip(self, path: str) -> Response: ...
