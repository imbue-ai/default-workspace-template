class RoutinesError(Exception):
    """Base exception for the routines library."""


class InvalidRoutineIdError(RoutinesError, ValueError):
    """A string that is not a routine id."""


class InvalidDurationError(RoutinesError, ValueError):
    """A string that is not a duration, or a calendar cadence used where a fixed length is needed."""


class InvalidTimeOfDayError(RoutinesError, ValueError):
    """A string that is not a time of day."""


class DefinitionValidationError(RoutinesError, ValueError):
    """A definition file that does not say what a routine is."""


class BrokenDefinitionError(DefinitionValidationError):
    """A change to a routine whose definition file does not load, which has to be fixed before anything else."""

    def __init__(self, routine_id: str, reason: str | None) -> None:
        self.routine_id = routine_id
        super().__init__(f"{routine_id} is broken ({reason}); fix its file first.")


class RoutineNotFoundError(RoutinesError, KeyError):
    """No definition by that id."""

    def __init__(self, routine_id: str) -> None:
        self.routine_id = routine_id
        super().__init__(f"There is no routine called {routine_id!r}.")

    def __str__(self) -> str:
        return f"There is no routine called {self.routine_id!r}."


class NoRunToReportOnError(RoutinesError, RuntimeError):
    """A failure reported from outside any routine run and any routine's chat."""


class RoutineExistsError(RoutinesError, ValueError):
    """A definition by that id already exists."""


class AppOwnedRoutineError(RoutinesError, RuntimeError):
    """A change that would rewrite or delete a definition file inside an app's directory."""

    def __init__(self, routine_id: str, app_package: str) -> None:
        self.routine_id = routine_id
        self.app_package = app_package
        super().__init__(
            f"{routine_id} belongs to the app in system/apps/{app_package}/, so only its schedule and its on/off "
            "switch can be changed here. Anything else, removing it included, is a change to that app: edit or "
            f"delete system/apps/{app_package}/routines/{routine_id}.toml as part of changing the app."
        )


class DuplicateRoutineError(RoutinesError, RuntimeError):
    """More than one definition file has the routine's id, so no one of them can be changed in its name."""


class RunInFlightError(RoutinesError, RuntimeError):
    """A run of the routine is already going."""


class RoutinesPausedError(RoutinesError, RuntimeError):
    """Routines are paused while the workspace's update applies, so no run may start."""


class UpdateNotInFlightError(RoutinesError, RuntimeError):
    """A pause for the workspace's update was asked for while no update run is under way."""


class DefinitionCommitError(RoutinesError, RuntimeError):
    """A definition was written but could not be committed."""


class StateRemovalError(RoutinesError, RuntimeError):
    """A routine's state directory could not be deleted whole."""


class ChatAppError(RoutinesError, RuntimeError):
    """The chat app could not be reached, or refused."""


class ChatAppNoAnswerError(ChatAppError):
    """The chat app gave no answer: it could not be reached, the connection dropped, or it could not take the call
    yet."""


class ChatAppNoRouteError(ChatAppNoAnswerError):
    """The chat app answered 404 for a route of the recurring chats: one older than the route, which an update is
    replacing, or one that will never have it."""


class RunNotFoundError(RoutinesError, KeyError):
    """No run by that id."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        super().__init__(f"There is no run called {run_id!r}.")

    def __str__(self) -> str:
        return f"There is no run called {self.run_id!r}."
