"""The errors of the user changes library."""


class UserChangesError(Exception):
    """Base of every error this library raises."""


class GitCommandError(UserChangesError):
    """A git command failed."""


class UnknownAppError(UserChangesError):
    """A note named an app or skill the workspace does not have."""


class HumanNoteError(UserChangesError):
    """An agent tried to overwrite a note a person edited."""


class RequesterLookupError(UserChangesError):
    """The name given for who asked matches nobody, or more than one person, in the chat."""


class NoteWriteRaceError(UserChangesError):
    """The notes ref kept moving under the writer after every retry."""
