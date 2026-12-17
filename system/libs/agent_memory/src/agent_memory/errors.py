from collections.abc import Sequence


class AgentMemoryError(Exception):
    """Base of every error the agent_memory library raises."""


class NoteNotFoundError(AgentMemoryError, KeyError):
    """No note has that id: it was never there, or it is gone."""

    def __init__(self, note_id: str) -> None:
        self.note_id = note_id
        super().__init__(note_id)

    def __str__(self) -> str:
        return f"There is no memory called {self.note_id!r}."


class NoteChangedError(AgentMemoryError, ValueError):
    """The note was changed elsewhere since the editor loaded it."""


class NoteUnreadableError(AgentMemoryError, ValueError):
    """The note's file is not valid UTF-8, so saving it would destroy bytes it holds."""


class IndexBusyError(AgentMemoryError, RuntimeError):
    """The index kept changing under a rewrite (agents write it without the lock); what was written before it stands."""


class InvalidNoteError(AgentMemoryError, ValueError):
    """The submitted note cannot be saved as it is; the message is the sentence the editor shows."""


class ChangeNotFoundError(AgentMemoryError, KeyError):
    """No change record has that id."""

    def __init__(self, change_id: str) -> None:
        self.change_id = change_id
        super().__init__(change_id)

    def __str__(self) -> str:
        return f"There is no memory change called {self.change_id!r}."


class ChangedSinceError(AgentMemoryError, ValueError):
    """A file the change touched was changed again since; undoing it would lose that."""

    def __init__(self, names: Sequence[str]) -> None:
        self.names = tuple(names)
        super().__init__(", ".join(names))

    def __str__(self) -> str:
        return f"Changed again since: {', '.join(self.names)}. Undoing now would also lose those later edits."


class UndoNotOfferedError(AgentMemoryError, ValueError):
    """The change cannot be undone: it added a note (Remove covers that), or its text was removed."""


class MemoryReadOnlyError(AgentMemoryError, PermissionError):
    """A change asked of a read-only memory folder (a preview's)."""
