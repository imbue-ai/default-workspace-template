class ShellError(Exception):
    """Base error for everything in the shell subpackage."""


class InvalidShellValueError(ShellError, ValueError):
    """A shell identifier or value does not satisfy its rule."""


class ShellStateError(ShellError, OSError):
    """A shell state file cannot be read or written."""


class ClientNotFoundError(ShellError, LookupError):
    """No client record has the given id."""


class NoTargetClientError(ShellError, ValueError):
    """An op could not be settled on exactly one client (answered 412)."""


class LayoutOpError(ShellError, ValueError):
    """An op's arguments cannot be applied to the arrangement."""


class NoRequesterWindowError(LayoutOpError):
    """``self`` or ``pinned`` names a window of the requester's, and the op carries no requester that has one."""


class UnknownAppError(ShellError, LookupError):
    """No registered app has the given name."""


class NoMessageHandlerError(ShellError, LookupError):
    """No registered app handles the relayed message's type (answered 404)."""


class AppLifecycleRefusedError(ShellError, ValueError):
    """The app cannot be stopped or started through the workspace."""


class SupervisorProgramActionError(ShellError, RuntimeError):
    """Supervisord refused, or could not be reached for, a stop or start."""


class DesktopNotFoundError(ShellError, LookupError):
    """No desktop has the given id (or name)."""

    def __init__(self, desktop: str) -> None:
        self.desktop = desktop
        super().__init__(f"Desktop '{desktop}' not found")


class DesktopConflictError(ShellError, ValueError):
    """A new desktop's id collides with an existing desktop."""


class LastDesktopError(ShellError, ValueError):
    """The last remaining desktop cannot be deleted (answered 409)."""


class DesktopValueError(ShellError, ValueError):
    """A desktop's name, colour, glyph, shortcut, wallpaper, or a window's app or path is not usable."""


class LaunchFailureError(ShellError):
    """A launch that opened nothing. The message is for the log and "See details". ``user_facing_message`` is a
    sentence the app itself wrote for people about it, passed on as written, and ``is_routine`` the app's own word that
    the refusal is ordinary operation its sentence fully explains (nothing is broken, so no help is owed); both are
    None when the app gave none (the frontends word it then)."""

    def __init__(self, message: str, user_facing_message: str | None = None, is_routine: bool | None = None) -> None:
        self.user_facing_message = user_facing_message
        self.is_routine = is_routine
        super().__init__(message)


class LaunchRefusedError(LaunchFailureError, ValueError):
    """The app refused a POST launch (a 4xx with its own detail), or the launch's params are not what the path
    declares (answered 400)."""


class LaunchUnavailableError(LaunchFailureError, RuntimeError):
    """A POST launch could not be completed: the app could not be reached, timed out, or answered something other
    than a page path (answered 502). The shell's frontend asks a launch again by how three of these read (an app
    that refused the connection, could not be woken, or answered 503): ``APP_NOT_READY_DETAILS`` in
    ``frontend/src/model/api.ts``."""


class WindowNotFoundError(ShellError, LookupError):
    """No window on the desktop has the given id."""

    def __init__(self, window: str) -> None:
        self.window = window
        super().__init__(f"Window '{window}' not found")


class WindowPoppedOutError(ShellError, ValueError):
    """An op would change where a window the target client has popped out into its own window sits, and the op did
    not carry ``force`` (answered 423): the pop-out is the user's arrangement."""

    def __init__(self, op: str, window: str) -> None:
        self.op = op
        self.window = window
        super().__init__(
            f"Window {window} is popped out into its own window, so {op!r} would bring it back onto the desktop; "
            "pass force to do so anyway"
        )


class PinnedWindowError(ShellError, ValueError):
    """A pinned window cannot be closed (answered 409); minimizing is how it leaves the screen."""


class StalePlacementsSaveError(ShellError, ValueError):
    """A browser's placements save is based on an older layout than the one stored (answered 409)."""


class WallpaperNotFoundError(ShellError, LookupError):
    """No bundled or file wallpaper has the given kind and name."""


class GridSearchExhaustedError(ShellError, AssertionError):
    """The unbounded nearest-free-cell search ran out of rings without finding a free cell, which cannot happen."""


class CharacterStillError(ShellError, AssertionError):
    """The character's bundled still does not hold the one body fill the shell repaints, which a shipped asset must."""


class UpdateNoticeRecordError(ShellError, ValueError):
    """The kept rollback point's file does not hold a record."""


class UpdateNoticeRefusedError(ShellError, ValueError):
    """The update notice is not in a state the verb applies to: nothing kept, a rollback already running, or one done."""


class UpdateNoticeCommandError(ShellError, RuntimeError):
    """The update-self script behind a notice verb could not be run, or failed."""


class PortParkingError(ShellError, OSError):
    """A stopped app's port could not be parked."""


class PortInUseError(PortParkingError):
    """Something already listens on the port the shell meant to park (the app itself, most likely)."""


class SuggestionSettingsUnavailableError(ShellError, RuntimeError):
    """The app that holds the workspace's suggestion switches could not be asked: it is not running, timed out, or
    answered something other than its settings (answered 503)."""


class SuggestionSettingsUnsupportedError(ShellError, LookupError):
    """No registered app holds suggestion switches the shell can read and change, or the one that does is from
    before it could (answered 501)."""


class CloudConnectionsUnavailableError(ShellError, RuntimeError):
    """The app that holds the workspace's cloud connections setting could not be asked: it is not running, timed
    out, or answered something other than the setting (answered 503)."""


class CloudConnectionsUnsupportedError(ShellError, LookupError):
    """No registered app holds a cloud connections setting the shell can read and change, or the one that does is
    from before it could (answered 501)."""


class ChatAppUnavailableError(ShellError, RuntimeError):
    """No registered app takes a message for a chat, or the one that does could not be handed it: it is not
    running, timed out, or answered something that is no answer to a message (answered 503)."""
